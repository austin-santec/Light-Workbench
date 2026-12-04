import hashlib
import json
import tempfile
import unittest
import zipfile
from contextlib import ExitStack
from datetime import date
from pathlib import Path

from infrastructure.support_bundle import export_support_bundle, select_support_logs
from infrastructure.support_log_writer import SupportLogWriter
from application.support_logging import SupportLoggingService


class SupportBundleTests(unittest.TestCase):
    def test_flushed_active_handle_exports_all_preceding_events_with_matching_hashes(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as resources:
            root = Path(directory)
            writer = SupportLogWriter(root / "logs", root / "fallback")
            service = SupportLoggingService(writer)
            resources.callback(service.shutdown)
            for index in range(5):
                service.record("measurement", "measurement.sample", status=index)
            self.assertTrue(service.flush())
            result = export_support_bundle(
                root / "support.zip", log_root=writer.active_root,
                start_date=date.today(), end_date=date.today(),
                application_name="Light Workbench", application_version="test",
                dependency_report="fake dependencies", configuration_summary={},
            )
            with zipfile.ZipFile(result.path) as archive:
                names = [name for name in archive.namelist() if name.endswith(".jsonl")]
                self.assertEqual(len(names), 1)
                payload = archive.read(names[0])
                rows = [json.loads(line) for line in payload.splitlines()]
                self.assertEqual([row["status"] for row in rows], list(range(5)))
                manifest = json.loads(archive.read("manifest.json"))
                entry = next(item for item in manifest["files"] if item["path"] == names[0])
                self.assertEqual(entry["sha256"], hashlib.sha256(payload).hexdigest())
            self.assertIsNotNone(writer._stream)

    def test_date_selection_and_bundle_manifest_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            logs = root / "logs"
            logs.mkdir()
            included = logs / "light-workbench-2026-10-02.jsonl"
            included.write_text('{"event":"included"}\n', encoding="utf-8")
            excluded = logs / "light-workbench-2026-09-30.jsonl"
            excluded.write_text('{"event":"excluded"}\n', encoding="utf-8")
            (logs / "run.json").write_text("production data", encoding="utf-8")
            (logs / "COC.xlsx").write_bytes(b"workbook")

            selected = select_support_logs(
                logs,
                date(2026, 10, 1),
                date(2026, 10, 2),
            )
            self.assertEqual(selected, [included])

            result = export_support_bundle(
                root / "bundle.zip",
                log_root=logs,
                start_date=date(2026, 10, 1),
                end_date=date(2026, 10, 2),
                application_name="Light Workbench",
                application_version="1.13.1",
                dependency_report="dependency report",
                configuration_summary={
                    "dark_mode": True,
                    "run_root": str(Path.home() / "Documents" / "ILM-Reads"),
                },
            )
            with zipfile.ZipFile(result.path) as archive:
                names = set(archive.namelist())
                self.assertIn("logs/" + included.name, names)
                self.assertNotIn("logs/" + excluded.name, names)
                self.assertNotIn("run.json", names)
                self.assertNotIn("COC.xlsx", names)
                self.assertIn("dependency-report.txt", names)
                self.assertIn("sanitized-configuration.json", names)
                self.assertIn("README.txt", names)
                configuration = json.loads(
                    archive.read("sanitized-configuration.json")
                )
                self.assertTrue(
                    configuration["run_root"].startswith("%USERPROFILE%")
                )
                manifest = json.loads(archive.read("manifest.json"))
                for entry in manifest["files"]:
                    self.assertEqual(
                        entry["sha256"],
                        hashlib.sha256(archive.read(entry["path"])).hexdigest(),
                    )

    def test_existing_destination_gets_collision_safe_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            logs = root / "logs"
            logs.mkdir()
            destination = root / "support.zip"
            destination.write_bytes(b"existing")
            result = export_support_bundle(
                destination,
                log_root=logs,
                start_date=date(2026, 10, 2),
                end_date=date(2026, 10, 2),
                application_name="Light Workbench",
                application_version="1.13.1",
                dependency_report="ok",
                configuration_summary={},
            )
            self.assertEqual(result.path.name, "support-2.zip")
            self.assertEqual(destination.read_bytes(), b"existing")


if __name__ == "__main__":
    unittest.main()
