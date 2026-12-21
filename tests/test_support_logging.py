import gzip
import json
import tempfile
import threading
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from contextlib import ExitStack
from pathlib import Path

from application.support_logging import SupportLoggingService, TraceEventFanout
from domain.support_events import SUPPORT_LOG_SCHEMA_VERSION
from infrastructure.support_log_writer import (
    RAW_RESPONSE_LIMIT,
    SupportLogWriter,
    sanitize_event_payload,
)


class MutableClock:
    def __init__(self, value):
        self.value = value

    def __call__(self):
        return self.value


class CapturingWriter:
    active_root = Path("logs")
    active_path = None
    fallback_active = False
    healthy = True
    last_error = ""
    memory_events = ()
    preferred_root = Path("logs")

    def __init__(self):
        self.events = []
        self.closed = False

    def write(self, payload):
        self.events.append(dict(payload))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class BlockingWriter(CapturingWriter):
    def __init__(self):
        super().__init__()
        self.entered = threading.Event()
        self.release = threading.Event()

    def write(self, payload):
        self.entered.set()
        self.release.wait(2)
        super().write(payload)


class TrackedLogStream:
    def __init__(self, stream):
        self.stream = stream
        self.flush_count = 0
        self.fail_write = False
        self.fail_flush = False

    def fileno(self):
        return self.stream.fileno()

    def write(self, value):
        if self.fail_write:
            raise OSError("write failed")
        return self.stream.write(value)

    def flush(self):
        self.flush_count += 1
        if self.fail_flush:
            raise OSError("flush failed")
        self.stream.flush()

    def close(self):
        self.stream.close()

    @property
    def closed(self):
        return self.stream.closed


class PersistentWriterTests(unittest.TestCase):
    def writer(self, resources, directory, **kwargs):
        writer = SupportLogWriter(Path(directory) / "logs", Path(directory) / "fallback", **kwargs)
        resources.callback(writer.close)
        original_open = Path.open
        self.streams = []

        def open_path(path, mode="r", *args, **options):
            stream = original_open(path, mode, *args, **options)
            if mode == "a" and path.suffix == ".jsonl":
                stream = TrackedLogStream(stream)
                self.streams.append(stream)
            return stream

        resources.enter_context(patch.object(Path, "open", open_path))
        return writer

    def test_same_file_opens_once_and_every_event_is_immediately_readable(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory)
            for index in range(5):
                writer.write({"event": "sample", "raw_power_dbm": -0.1234, "index": index})
                rows = [json.loads(line) for line in writer.active_path.read_text(encoding="utf-8").splitlines()]
                self.assertEqual([row["index"] for row in rows], list(range(index + 1)))
                self.assertEqual(rows[-1]["raw_power_dbm"], -0.1234)
            self.assertEqual(len(self.streams), 1)
            self.assertEqual(self.streams[0].flush_count, 5)
            self.assertFalse(self.streams[0].closed)
            writer.flush()
            self.assertEqual(self.streams[0].flush_count, 6)
            writer.close()
            writer.close()
            self.assertTrue(self.streams[0].closed)

    def test_rotation_and_midnight_close_previous_handles_before_compression(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            clock = MutableClock(datetime(2026, 12, 4, 23, 59, tzinfo=timezone.utc))
            writer = self.writer(resources, directory, now=clock, max_file_bytes=40, compression_after_days=0)
            writer.write({"event": "first", "details": "x" * 50})
            first = writer.active_path
            writer.write({"event": "second", "details": "x" * 50})
            second = writer.active_path
            self.assertNotEqual(first, second)
            self.assertTrue(self.streams[0].closed)
            clock.value += timedelta(days=1)
            writer.write({"event": "third"})
            self.assertTrue(self.streams[1].closed)
            self.assertEqual(len(self.streams), 3)
            self.assertFalse(self.streams[2].closed)
            for path, event in ((first, "first"), (second, "second")):
                with gzip.open(path.with_suffix(".jsonl.gz"), "rt", encoding="utf-8") as stream:
                    self.assertEqual(json.loads(stream.read())["event"], event)

    def test_write_and_flush_failures_close_primary_and_retain_failed_event(self):
        for failure in ("write", "flush"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
                writer = self.writer(resources, directory)
                writer.write({"event": "before"})
                setattr(self.streams[0], "fail_" + failure, True)
                writer.write({"event": "failed"})
                self.assertTrue(self.streams[0].closed)
                self.assertTrue(writer.fallback_active)
                self.assertEqual(writer.memory_events[-1]["event"], "failed")
                writer.write({"event": "after"})
                self.assertEqual(json.loads(writer.active_path.read_text())["event"], "after")
                self.assertEqual(len(self.streams), 2)

    def test_path_failure_closes_existing_handle_before_fallback(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory)
            writer.write({"event": "before"})
            with patch.object(writer, "_path_for_write", side_effect=OSError("disk unavailable")):
                writer.write({"event": "failed"})
            self.assertTrue(self.streams[0].closed)
            self.assertTrue(writer.fallback_active)
            writer.write({"event": "after"})
            self.assertEqual(writer.active_root, Path(directory) / "fallback")

    def test_explicit_flush_failure_closes_handle_and_changes_destination(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory)
            writer.write({"event": "before"})
            self.streams[0].fail_flush = True
            writer.flush()
            self.assertTrue(self.streams[0].closed)
            self.assertTrue(writer.fallback_active)
            self.assertIn("flush failed", writer.last_error)
            writer.write({"event": "after"})
            self.assertEqual(writer.active_root, Path(directory) / "fallback")

    def test_open_failure_during_rotation_closes_previous_handle(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory)
            writer.write({"event": "before"})
            previous = writer.active_path
            original_open = Path.open

            def open_path(path, mode="r", *args, **options):
                if mode == "a" and path.suffix == ".jsonl" and path.parent == previous.parent and path != previous:
                    raise OSError("Cannot open rotated log")
                return original_open(path, mode, *args, **options)

            writer.max_file_bytes = 1
            with patch.object(Path, "open", open_path):
                writer.write({"event": "failed-rotation"})
            self.assertTrue(self.streams[0].closed)
            self.assertEqual(writer.memory_events[-1]["event"], "failed-rotation")
            writer.write({"event": "fallback"})
            self.assertEqual(writer.active_root, Path(directory) / "fallback")

    def test_close_failure_is_reported_without_reopening_or_raising(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory)
            writer.write({"event": "before"})
            stream = self.streams[0]

            def fail_close():
                stream.stream.close()
                raise OSError("close failed")

            with patch.object(stream, "close", side_effect=fail_close):
                writer.close()
            self.assertTrue(stream.closed)
            self.assertIn("close failed", writer.last_error)
            writer.write({"event": "after-close"})
            self.assertEqual(len(self.streams), 1)

    def test_fallback_failure_closes_handle_and_retains_bounded_memory_events(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = self.writer(resources, directory, memory_capacity=2)
            writer.write({"event": "primary"})
            self.streams[0].fail_write = True
            writer.write({"event": "failed-primary"})
            writer.write({"event": "fallback"})
            self.streams[1].fail_write = True
            writer.write({"event": "failed-fallback"})
            writer.write({"event": "memory"})
            self.assertIsNone(writer.active_root)
            self.assertTrue(all(stream.closed for stream in self.streams))
            self.assertEqual([event["event"] for event in writer.memory_events],
                             ["failed-fallback", "memory"])


class SupportLogWriterTests(unittest.TestCase):
    def test_daily_jsonl_appends_multiple_sessions_and_has_valid_lines(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory) / "logs"
            fallback = Path(directory) / "fallback"
            clock = MutableClock(datetime(2026, 10, 2, 12, tzinfo=timezone.utc))
            first = SupportLogWriter(root, fallback, now=clock)
            resources.callback(first.close)
            first.write({"event": "first", "value": 1})
            first.close()
            second = SupportLogWriter(root, fallback, now=clock)
            resources.callback(second.close)
            second.write({"event": "second", "value": 2})

            path = root / "light-workbench-2026-10-02.jsonl"
            payloads = [json.loads(line) for line in path.read_text().splitlines()]
            self.assertEqual([item["event"] for item in payloads], ["first", "second"])

    def test_midnight_and_size_rollover(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            clock = MutableClock(datetime(2026, 10, 2, 23, 59, tzinfo=timezone.utc))
            writer = SupportLogWriter(
                Path(directory) / "logs",
                Path(directory) / "fallback",
                now=clock,
                max_file_bytes=40,
            )
            resources.callback(writer.close)
            writer.write({"event": "a", "details": "x" * 50})
            writer.write({"event": "b", "details": "x" * 50})
            self.assertTrue(writer.active_path.name.endswith("part02.jsonl"))
            clock.value += timedelta(days=1)
            writer.write({"event": "c"})
            self.assertEqual(
                writer.active_path.name,
                "light-workbench-2026-10-03.jsonl",
            )

    def test_retention_compression_total_limit_and_unrelated_file_safety(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory) / "logs"
            root.mkdir()
            unrelated = root / "operator-notes.txt"
            unrelated.write_text("keep")
            expired = root / "light-workbench-2026-08-01.jsonl"
            expired.write_text("old")
            compressible = root / "light-workbench-2026-09-20.jsonl"
            compressible.write_text("compress me")
            recent = root / "light-workbench-2026-10-01.jsonl"
            recent.write_text("x" * 100)
            clock = MutableClock(datetime(2026, 10, 2, 12, tzinfo=timezone.utc))
            writer = SupportLogWriter(
                root,
                Path(directory) / "fallback",
                now=clock,
                max_total_bytes=50,
            )
            resources.callback(writer.close)

            self.assertTrue(expired.exists() or expired.with_suffix(".jsonl.gz").exists())
            self.assertTrue(
                (root / (compressible.name + ".gz")).exists()
                or compressible.exists()
            )
            self.assertTrue(recent.exists())
            self.assertTrue(unrelated.exists())
            self.assertEqual(unrelated.read_text(), "keep")
            self.assertGreater(writer.total_size_bytes, 50)

    def test_retention_keeps_logs_indefinitely(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory) / "logs"
            root.mkdir()
            boundary = root / "light-workbench-2026-09-02.jsonl"
            old = root / "light-workbench-2020-01-01.jsonl"
            boundary.write_text("boundary")
            old.write_text("old")
            SupportLogWriter(
                root,
                Path(directory) / "fallback",
                now=MutableClock(datetime(2026, 10, 2, 12, tzinfo=timezone.utc)),
                compression_after_days=9999,
            )
            self.assertTrue(boundary.exists())
            self.assertTrue(old.exists())

    def test_over_size_limit_is_reported_without_deleting_logs(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory) / "logs"
            root.mkdir()
            old = root / "light-workbench-2026-09-01.jsonl"
            old.write_text("x" * 20, encoding="utf-8")
            writer = SupportLogWriter(
                root,
                Path(directory) / "fallback",
                now=MutableClock(datetime(2026, 10, 2, 12, tzinfo=timezone.utc)),
                max_total_bytes=10,
                compression_after_days=9999,
            )
            resources.callback(writer.close)
            self.assertTrue(writer.over_size_limit)
            self.assertEqual(writer.total_size_bytes, 20)
            self.assertTrue(old.exists())

    def test_inactive_log_older_than_seven_days_is_gzip_compressed(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory) / "logs"
            root.mkdir()
            source = root / "light-workbench-2026-09-24.jsonl"
            source.write_text('{"event":"old"}\n', encoding="utf-8")
            SupportLogWriter(
                root,
                Path(directory) / "fallback",
                now=MutableClock(datetime(2026, 10, 2, 12, tzinfo=timezone.utc)),
            )
            compressed = source.with_suffix(".jsonl.gz")
            self.assertFalse(source.exists())
            self.assertTrue(compressed.exists())
            with gzip.open(compressed, "rt", encoding="utf-8") as stream:
                self.assertEqual(stream.read(), '{"event":"old"}\n')

    def test_active_file_is_never_removed_by_total_size_cleanup(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = SupportLogWriter(
                Path(directory) / "logs",
                Path(directory) / "fallback",
                max_total_bytes=1,
            )
            resources.callback(writer.close)
            writer.write({"event": "active", "details": "large"})
            active = writer.active_path
            writer._run_maintenance()
            self.assertTrue(active.exists())

    def test_unwritable_preferred_root_uses_fallback(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            preferred = Path(directory) / "not-a-directory"
            preferred.write_text("file")
            fallback = Path(directory) / "fallback"
            writer = SupportLogWriter(preferred, fallback)
            resources.callback(writer.close)
            writer.write({"event": "fallback"})
            self.assertTrue(writer.fallback_active)
            self.assertEqual(writer.active_root, fallback)
            self.assertTrue(writer.active_path.is_file())

    def test_both_unavailable_uses_bounded_memory_buffer(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            preferred = Path(directory) / "preferred-file"
            fallback = Path(directory) / "fallback-file"
            preferred.write_text("file")
            fallback.write_text("file")
            writer = SupportLogWriter(
                preferred,
                fallback,
                memory_capacity=2,
            )
            resources.callback(writer.close)
            for index in range(3):
                writer.write({"event": "memory", "status": index})
            self.assertIsNone(writer.active_root)
            self.assertEqual(len(writer.memory_events), 2)
            self.assertTrue(writer.last_error)

    def test_runtime_disk_failure_switches_to_fallback_without_raising(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            fallback = Path(directory) / "fallback"
            writer = SupportLogWriter(Path(directory) / "logs", fallback)
            resources.callback(writer.close)
            with patch.object(writer, "_path_for_write", side_effect=OSError("disk full")):
                writer.write({"event": "failed-primary"})
            self.assertTrue(writer.fallback_active)
            writer.write({"event": "fallback-write"})
            self.assertTrue(writer.active_path.is_file())

    def test_sanitization_redacts_paths_prohibited_fields_and_long_responses(self):
        profile = Path("C:/Users/TestUser")
        payload = sanitize_event_payload(
            {
                "destination": "C:/Users/TestUser/Documents/run.json",
                "password": "secret",
                "pwd": "secret",
                "connection_string": "DRIVER={...};PWD={secret};",
                "clipboard_contents": "private",
                "raw_response": "R" * (RAW_RESPONSE_LIMIT + 20),
            },
            user_profile=profile,
        )
        self.assertEqual(payload["destination"], "%USERPROFILE%/Documents/run.json")
        self.assertNotIn("password", payload)
        self.assertNotIn("pwd", payload)
        self.assertNotIn("connection_string", payload)
        self.assertNotIn("clipboard_contents", payload)
        self.assertEqual(len(payload["raw_response"]), RAW_RESPONSE_LIMIT)

    def test_sanitization_redacts_windows_paths_across_platforms(self):
        profile = Path(r"C:\Users\TestUser")
        payload = sanitize_event_payload(
            {
                "forward_slashes": r"C:/Users/TestUser/Documents/run.json",
                "backslashes": r"C:\Users\TestUser\Documents\run.json",
                "mixed_case": r"c:/users/testuser/Documents/run.json",
                "embedded": r"Failed: C:/Users/TestUser/Documents/run.json",
            },
            user_profile=profile,
        )
        self.assertEqual(
            payload["forward_slashes"], "%USERPROFILE%/Documents/run.json"
        )
        self.assertEqual(
            payload["backslashes"], r"%USERPROFILE%\Documents\run.json"
        )
        self.assertEqual(payload["mixed_case"], "%USERPROFILE%/Documents/run.json")
        self.assertEqual(
            payload["embedded"], "Failed: %USERPROFILE%/Documents/run.json"
        )

    def test_sanitization_does_not_redact_profile_prefix_collisions(self):
        profile = Path("C:/Users/TestUser")
        payload = sanitize_event_payload(
            {
                "matching": "C:/Users/TestUser/run.json",
                "different_user": "C:/Users/TestUser2/run.json",
                "already_redacted": "%USERPROFILE%/run.json",
            },
            user_profile=profile,
        )
        self.assertEqual(payload["matching"], "%USERPROFILE%/run.json")
        self.assertEqual(
            payload["different_user"], "C:/Users/TestUser2/run.json"
        )
        self.assertEqual(
            payload["already_redacted"], "%USERPROFILE%/run.json"
        )

    def test_sanitization_drops_unknown_object_representations(self):
        payload = sanitize_event_payload(
            {"details": object(), "status": "safe"}
        )
        self.assertNotIn("details", payload)
        self.assertEqual(payload["status"], "safe")


class SupportLoggingServiceTests(unittest.TestCase):
    def test_status_scans_once_and_detects_external_deletion(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            writer = SupportLogWriter(
                Path(directory) / "logs", Path(directory) / "fallback",
                max_total_bytes=10, compression_after_days=9999,
            )
            service = SupportLoggingService(writer)
            resources.callback(service.shutdown)
            inactive = writer.active_root / "light-workbench-2020-01-01.jsonl"
            inactive.write_bytes(b"x" * 20)
            with patch.object(writer, "managed_files", wraps=writer.managed_files) as scan:
                status = service.status()
                scan.assert_called_once_with()
                self.assertEqual(status.total_size_bytes, 20)
                self.assertTrue(status.over_size_limit)
                self.assertEqual(status.max_total_bytes, 10)
                inactive.unlink()
                scan.reset_mock()
                status = service.status()
                scan.assert_called_once_with()
                self.assertEqual(status.total_size_bytes, 0)
                self.assertFalse(status.over_size_limit)

    def test_writer_write_flush_and_close_stay_on_logging_thread(self):
        class ThreadWriter(CapturingWriter):
            def __init__(self):
                super().__init__()
                self.calls = []

            def write(self, payload):
                self.calls.append(("write", threading.get_ident()))
                super().write(payload)

            def flush(self):
                self.calls.append(("flush", threading.get_ident()))

            def close(self):
                self.calls.append(("close", threading.get_ident()))
                super().close()

        writer = ThreadWriter()
        service = SupportLoggingService(writer)
        self.addCleanup(service.shutdown)
        service.record("application", "test")
        self.assertTrue(service.flush())
        service.shutdown()
        self.assertTrue(writer.closed)
        self.assertEqual({thread for _, thread in writer.calls}, {service._listener.ident})
        self.assertNotEqual(service._listener.ident, threading.get_ident())
        self.assertEqual(writer.calls[-1][0], "close")

    def test_failed_flush_is_reported_to_export_caller_without_raising(self):
        class FailedFlushWriter(CapturingWriter):
            def flush(self):
                return False

        writer = FailedFlushWriter()
        service = SupportLoggingService(writer)
        self.addCleanup(service.shutdown)
        service.record("application", "before-export")
        self.assertFalse(service.flush())
        self.assertEqual(writer.events[0]["event"], "before-export")

    def test_flush_exception_is_reported_without_killing_listener(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer)
        self.addCleanup(service.shutdown)
        with patch.object(writer, "flush", side_effect=OSError("disk unavailable")):
            self.assertFalse(service.flush())
        self.assertTrue(service.flush())

    def test_bounded_shutdown_defers_close_until_blocked_write_drains(self):
        class HeldWriter(BlockingWriter):
            def write(self, payload):
                self.entered.set()
                self.release.wait()
                CapturingWriter.write(self, payload)

        writer = HeldWriter()
        service = SupportLoggingService(writer, queue_capacity=1)
        self.addCleanup(service.shutdown)
        self.addCleanup(writer.release.set)
        service.record("application", "blocked")
        self.assertTrue(writer.entered.wait(1))
        service.record("application", "queued")
        try:
            service.shutdown(timeout=0.01)
            self.assertFalse(writer.closed)
            self.assertTrue(service._listener.is_alive())
        finally:
            writer.release.set()
            service._listener.join(1)
        self.assertFalse(service._listener.is_alive())
        self.assertTrue(writer.closed)
        self.assertEqual([event["event"] for event in writer.events if event["event"] != "logging.events_dropped"],
                         ["blocked", "queued"])
        self.assertIn("logging.events_dropped", [event["event"] for event in writer.events])

    def test_schema_timestamps_identifiers_and_clean_shutdown_flush(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer, app_instance_id="app-1")
        workflow = service.new_workflow("run")
        operation = service.new_operation_id("measurement")
        service.record(
            "measurement",
            "measurement.completed",
            workflow_id=workflow.workflow_id,
            operation_id=operation,
            measurement_id=operation,
            both_wavelengths_complete=True,
        )
        service.shutdown()

        event = writer.events[0]
        self.assertEqual(event["schema_version"], SUPPORT_LOG_SCHEMA_VERSION)
        self.assertTrue(event["timestamp_utc"].endswith("Z"))
        self.assertEqual(event["app_instance_id"], "app-1")
        self.assertEqual(event["workflow_id"], workflow.workflow_id)
        self.assertEqual(event["operation_id"], operation)
        self.assertTrue(writer.closed)

    def test_coc_attempt_fields_are_allowlisted_and_correlated(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer)
        service.record(
            "export",
            "export.coc_attempt_completed",
            operation_id="coc-test",
            coc_attempt_id="coc-test",
            outcome="failed",
            failure_stage="workbook_export",
            reason_code="coc_export_failed",
            missing_channels="3,4",
            validation_issue_codes="missing_channel",
            private_debug_value="must be dropped",
        )
        self.assertTrue(service.flush())
        service.shutdown()

        event = writer.events[0]
        self.assertEqual(event["operation_id"], "coc-test")
        self.assertEqual(event["coc_attempt_id"], "coc-test")
        self.assertEqual(event["outcome"], "failed")
        self.assertEqual(event["failure_stage"], "workbook_export")
        self.assertNotIn("private_debug_value", event)

    def test_concurrent_producers_are_serialized(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer, queue_capacity=500)
        threads = [
            threading.Thread(
                target=lambda index=index: [
                    service.record("application", "producer.event", status=index)
                    for _ in range(25)
                ]
            )
            for index in range(4)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertTrue(service.flush())
        service.shutdown()
        producer_events = [item for item in writer.events if item["event"] == "producer.event"]
        self.assertEqual(len(producer_events), 100)

    def test_bounded_queue_tracks_overflow_and_emits_synthetic_event(self):
        writer = BlockingWriter()
        service = SupportLoggingService(writer, queue_capacity=2)
        service.record("application", "first")
        self.assertTrue(writer.entered.wait(1))
        for index in range(20):
            service.record("application", "overflow", status=index)
        self.assertGreater(service.status().dropped_event_count, 0)
        writer.release.set()
        service.record("application", "after_overflow", level="warning")
        self.assertTrue(service.flush())
        service.shutdown()
        self.assertIn("logging.events_dropped", [item["event"] for item in writer.events])

    def test_hardware_trace_fanout_isolates_subscriber_failure(self):
        received = []
        fanout = TraceEventFanout()
        bad = lambda _payload: (_ for _ in ()).throw(RuntimeError("bad"))
        fanout.subscribe(bad)
        fanout.subscribe(received.append)
        fanout({"event": "read_power"})
        fanout.unsubscribe(bad)
        fanout({"event": "source_state"})
        self.assertEqual([item["event"] for item in received], ["read_power", "source_state"])

    def test_switch_visa_classification_fields_are_written_to_support_logs(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer)
        service.record_hardware_trace(
            {
                "event": "switch_communication_failed",
                "operation": "routing logical channel 3",
                "command": "CLOSe 3",
                "status": "error",
                "status_code": -1073807360,
                "visa_status": "VI_ERROR_SYSTEM_ERROR",
                "error_category": "system_error",
                "disconnection_certainty": "suspected",
                "error": "VI_ERROR_SYSTEM_ERROR (-1073807360)",
            }
        )
        self.assertTrue(service.flush())
        service.shutdown()

        events = [
            item
            for item in writer.events
            if item["event"] == "hardware.switch_communication_failed"
        ]
        self.assertEqual(len(events), 1)
        event = events[0]
        self.assertEqual(event["status_code"], -1073807360)
        self.assertEqual(event["visa_status"], "VI_ERROR_SYSTEM_ERROR")
        self.assertEqual(event["error_category"], "system_error")
        self.assertEqual(event["disconnection_certainty"], "suspected")

    def test_unhandled_exception_record_contains_sanitized_error_context(self):
        writer = CapturingWriter()
        service = SupportLoggingService(writer)
        try:
            raise ValueError("failure in C:/Users/Test/Documents/run.json")
        except ValueError as error:
            service.record_exception(
                "application.unhandled_exception",
                type(error),
                error,
                error.__traceback__,
            )
        self.assertTrue(service.flush())
        service.shutdown()
        event = writer.events[0]
        self.assertEqual(event["level"], "critical")
        self.assertEqual(event["error_type"], "ValueError")
        self.assertIn("ValueError", event["stack_trace"])


if __name__ == "__main__":
    unittest.main()
