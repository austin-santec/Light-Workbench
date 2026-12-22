import os
import tempfile
import unittest
import uuid
from dataclasses import replace
from pathlib import Path

from config.app_info import APP_VERSION
from infrastructure.database.connection import build_windows_connection_string
from infrastructure.database.migrations import (
    DEFAULT_MIGRATIONS_PATH,
    AppliedMigration,
    Migration,
    MigrationChecksumError,
    MigrationHistoryError,
    MigrationRunner,
    UnsupportedSchemaVersionError,
    discover_migrations,
    split_sql_batches,
)


class _FakeCursor:
    def __init__(self, connection):
        self.connection = connection
        self.rows = []

    def execute(self, sql, *parameters):
        normalized = " ".join(sql.split()).upper()
        if "SELECT OBJECT_ID" in normalized:
            self.rows = [(1 if self.connection.tracking_table_exists else None,)]
        elif normalized.startswith("SELECT MIGRATION_ID"):
            self.rows = [
                (item.migration_id, item.name, item.checksum)
                for item in sorted(
                    self.connection.applied.values(),
                    key=lambda migration: migration.migration_id,
                )
            ]
        elif normalized.startswith("INSERT INTO DBO.SCHEMA_MIGRATIONS"):
            migration_id, name, checksum, _application_version = parameters
            self.connection.applied[migration_id] = AppliedMigration(
                migration_id=migration_id,
                name=name,
                checksum=checksum,
            )
        else:
            if self.connection.fail_on and self.connection.fail_on in sql:
                raise RuntimeError("simulated SQL failure")
            self.connection.executed_batches.append(sql)
            if "CREATE TABLE dbo.SCHEMA_MIGRATIONS" in sql:
                self.connection.tracking_table_exists = True
        return self

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return list(self.rows)

    def close(self):
        return None


class _FakeConnection:
    def __init__(self, applied=(), fail_on=None):
        self.applied = {item.migration_id: item for item in applied}
        self.tracking_table_exists = bool(self.applied)
        self.fail_on = fail_on
        self.executed_batches = []
        self.commit_count = 0
        self.rollback_count = 0

    def cursor(self):
        return _FakeCursor(self)

    def commit(self):
        self.commit_count += 1

    def rollback(self):
        self.rollback_count += 1


def _migration(script="CREATE TABLE dbo.SCHEMA_MIGRATIONS (id INT);", checksum="a" * 64):
    return Migration(
        migration_id=1,
        name="initial_schema",
        script=script,
        checksum=checksum,
        path=Path("0001_initial_schema.sql"),
    )


class MigrationDiscoveryTests(unittest.TestCase):
    def test_bundled_migrations_are_discovered(self):
        migrations = discover_migrations()

        self.assertEqual([item.migration_id for item in migrations], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11])
        self.assertEqual(migrations[0].name, "initial_schema")
        self.assertEqual(migrations[1].name, "nonnegative_measurement_losses")
        self.assertEqual(migrations[7].name, "switch_cli_firmware")
        self.assertEqual(migrations[-1].name, "per_switch_confirmed_extras")
        self.assertIn("UX_IL_RUN_SESSIONS_open", migrations[6].script)
        self.assertIn("vw_RunTimingSummary", migrations[6].script)
        self.assertIn("last_reported_scpi_channel_count", migrations[5].script)
        self.assertIn("measurement_role", migrations[5].script)
        self.assertIn("vw_ConfirmedExtraPorts", migrations[5].script)
        self.assertIn("cli_firmware_json NVARCHAR(MAX) NULL", migrations[7].script)
        self.assertIn("ISJSON(cli_firmware_json) = 1", migrations[7].script)
        prior_script = migrations[4].script
        self.assertIn("FOR JSON PATH, WITHOUT_ARRAY_WRAPPER", prior_script)
        self.assertIn("DROP COLUMN analysis_exclusion_reason", prior_script)
        self.assertIn("CK_IL_RUNS_void_info_json", prior_script)
        self.assertIn("ISJSON(void_info_json) = 1", prior_script)
        self.assertIn("verification_required", prior_script)
        self.assertIn("review_required", prior_script)
        self.assertTrue(all(len(item.checksum) == 64 for item in migrations))

    def test_migration_ids_must_be_contiguous(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "0002_second.sql").write_text("SELECT 1;", encoding="utf-8")

            with self.assertRaisesRegex(MigrationHistoryError, "contiguous"):
                discover_migrations(path)

    def test_go_lines_split_batches_without_splitting_words(self):
        batches = split_sql_batches(
            "SELECT 'GO stays here';\nGO\nSELECT 2;\ngo -- separator\nSELECT 3;"
        )

        self.assertEqual(
            batches,
            ("SELECT 'GO stays here';", "SELECT 2;", "SELECT 3;"),
        )


class MigrationRunnerTests(unittest.TestCase):
    def test_apply_records_migration_and_second_run_is_no_op(self):
        connection = _FakeConnection()
        runner = MigrationRunner(connection, [_migration()], "1.2.3")

        first = runner.apply()
        second = runner.apply()

        self.assertEqual(first.applied_ids, (1,))
        self.assertEqual(second.applied_ids, ())
        self.assertEqual(connection.commit_count, 1)
        self.assertIn(1, connection.applied)

    def test_modified_applied_migration_is_rejected(self):
        migration = _migration()
        connection = _FakeConnection(
            [AppliedMigration(1, migration.name, migration.checksum)]
        )
        changed = replace(migration, checksum="b" * 64)

        with self.assertRaises(MigrationChecksumError):
            MigrationRunner(connection, [changed], "1.2.3").pending_migrations()

    def test_newer_database_schema_is_rejected(self):
        connection = _FakeConnection(
            [AppliedMigration(2, "future_schema", "f" * 64)]
        )

        with self.assertRaises(UnsupportedSchemaVersionError):
            MigrationRunner(connection, [_migration()], "1.2.3").pending_migrations()

    def test_failed_migration_rolls_back(self):
        connection = _FakeConnection(fail_on="BROKEN")
        runner = MigrationRunner(
            connection,
            [_migration("CREATE TABLE dbo.SCHEMA_MIGRATIONS (id INT);\nGO\nBROKEN")],
            "1.2.3",
        )

        with self.assertRaisesRegex(RuntimeError, "Failed to apply"):
            runner.apply()

        self.assertEqual(connection.commit_count, 0)
        self.assertEqual(connection.rollback_count, 1)


class DatabaseMigrationConfigurationTests(unittest.TestCase):
    def test_connection_string_uses_windows_authentication_and_encryption(self):
        value = build_windows_connection_string(
            r"localhost\SQLEXPRESS",
            "LWBTestDB_Integration",
            "ODBC Driver 18 for SQL Server",
            True,
        )

        self.assertIn("Trusted_Connection=yes", value)
        self.assertIn("Encrypt=yes", value)
        self.assertIn("TrustServerCertificate=yes", value)
        self.assertNotIn("UID=", value)
        self.assertNotIn("PWD=", value)

    def test_connection_values_cannot_inject_odbc_properties(self):
        with self.assertRaises(ValueError):
            build_windows_connection_string(
                "server;UID=unexpected",
                "database",
                "ODBC Driver 18 for SQL Server",
                False,
            )


@unittest.skipUnless(
    os.environ.get("LWB_TEST_SQL_CONNECTION_STRING"),
    "Set LWB_TEST_SQL_CONNECTION_STRING to run SQL Server integration tests",
)
class SqlServerMigrationIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import pyodbc

        cls.pyodbc = pyodbc
        cls.connection = pyodbc.connect(
            os.environ["LWB_TEST_SQL_CONNECTION_STRING"], timeout=10
        )
        cls.migrations = discover_migrations(DEFAULT_MIGRATIONS_PATH)
        MigrationRunner(cls.connection, cls.migrations, APP_VERSION).apply()

    @classmethod
    def tearDownClass(cls):
        cls.connection.close()

    def tearDown(self):
        self.connection.rollback()

    def _create_assignment(self, suffix):
        cursor = self.connection.cursor()
        unit_id = cursor.execute(
            """
            INSERT INTO dbo.UNITS (main_board_serial)
            OUTPUT INSERTED.unit_id
            VALUES (?)
            """,
            f"integration-unit-{suffix}",
        ).fetchval()
        switch_id = cursor.execute(
            """
            INSERT INTO dbo.SWITCHES (
                switch_serial,
                switch_model,
                last_reported_scpi_channel_count
            )
            OUTPUT INSERTED.switch_id
            VALUES (?, ?, ?)
            """,
            f"integration-switch-{suffix}",
            "OSX-150",
            48,
        ).fetchval()
        assignment_id = cursor.execute(
            """
            INSERT INTO dbo.UNIT_SWITCH_ASSIGNMENTS (
                unit_id,
                switch_id,
                installed_at_utc,
                installed_by,
                initial_channel_map_json
            )
            OUTPUT INSERTED.assignment_id
            VALUES (?, ?, SYSUTCDATETIME(), ?, ?)
            """,
            unit_id,
            switch_id,
            "integration-test",
            '{"1": 1, "2": 2}',
        ).fetchval()
        cursor.close()
        return unit_id, switch_id, assignment_id

    def _create_run(self, assignment_id, client_run_uuid):
        cursor = self.connection.cursor()
        run_id = cursor.execute(
            """
            INSERT INTO dbo.IL_RUNS (
                assignment_id,
                run_number,
                client_run_uuid,
                run_started_at_utc,
                tested_by,
                wavelength_mode,
                operating_band,
                application_version,
                measurement_hardware_json,
                limit_snapshot_json
            )
            OUTPUT INSERTED.run_id
            VALUES (?, 1, ?, SYSUTCDATETIME(), ?, 'SM', 'O band', ?, '{}', '{}')
            """,
            assignment_id,
            client_run_uuid,
            "integration-test",
            APP_VERSION,
        ).fetchval()
        cursor.close()
        return run_id

    def test_expected_tables_views_and_roles_exist(self):
        cursor = self.connection.cursor()
        tables = {
            row[0]
            for row in cursor.execute(
                "SELECT name FROM sys.tables WHERE is_ms_shipped = 0"
            ).fetchall()
        }
        views = {
            row[0]
            for row in cursor.execute(
                "SELECT name FROM sys.views WHERE is_ms_shipped = 0"
            ).fetchall()
        }
        roles = {
            row[0]
            for row in cursor.execute(
                "SELECT name FROM sys.database_principals WHERE type = 'R'"
            ).fetchall()
        }
        cursor.close()

        self.assertEqual(
            tables,
            {
                "SCHEMA_MIGRATIONS",
                "UNITS",
                "SWITCHES",
                "UNIT_SWITCH_ASSIGNMENTS",
                "IL_RUNS",
                "IL_RUN_SESSIONS",
                "IL_RUN_SWITCHES",
                "ASSIGNMENT_ATTESTATIONS",
                "IL_MEASUREMENTS",
                "CHANNEL_REPLACEMENTS",
                "DESIGNATED_SPARES",
                "REPLACEMENT_ANALYSES",
                "REPLACEMENT_ANALYSIS_RECOMMENDATIONS",
            },
        )
        self.assertEqual(
            views,
            {
                "vw_CurrentILMeasurements",
                "vw_CurrentChannelMap",
                "vw_ReplacementRecommendationUsage",
                "vw_ConfirmedExtraPorts",
                "vw_RunTimingSummary",
            },
        )
        self.assertIn("lwb_app_writer", roles)
        self.assertIn("lwb_report_reader", roles)

    def test_reapplying_migrations_is_idempotent(self):
        result = MigrationRunner(
            self.connection, self.migrations, APP_VERSION
        ).apply()

        self.assertEqual(result.applied_ids, ())
        self.assertEqual(result.current_version, 11)

    def _insert_switch(self, cursor, serial):
        return cursor.execute(
            """
            INSERT INTO dbo.SWITCHES (switch_serial)
            OUTPUT INSERTED.switch_id VALUES (?)
            """,
            serial,
        ).fetchval()

    def _insert_role_assignment(self, cursor, unit_id, switch_id, role, **fields):
        return cursor.execute(
            """
            INSERT INTO dbo.UNIT_SWITCH_ASSIGNMENTS (
                unit_id, switch_id, installed_at_utc, installed_by,
                initial_channel_map_json, switch_role, cli_board_number,
                channel_start, channel_end, selector_output, extra_port_count
            )
            OUTPUT INSERTED.assignment_id
            VALUES (?, ?, SYSUTCDATETIME(), 'integration-test', '{}', ?, ?, ?, ?, ?, ?)
            """,
            unit_id,
            switch_id,
            role,
            fields.get("board"),
            fields.get("start"),
            fields.get("end"),
            fields.get("output"),
            fields.get("extra"),
        ).fetchval()

    def test_multi_switch_layout_constraints(self):
        cursor = self.connection.cursor()
        unit_id = cursor.execute(
            "INSERT INTO dbo.UNITS (main_board_serial) OUTPUT INSERTED.unit_id VALUES (?)",
            f"integration-multi-{uuid.uuid4()}",
        ).fetchval()
        prefix = str(uuid.uuid4())[:8]
        main = self._insert_switch(cursor, f"{prefix}-main")
        first = self._insert_switch(cursor, f"{prefix}-a")
        second = self._insert_switch(cursor, f"{prefix}-b")
        third = self._insert_switch(cursor, f"{prefix}-c")
        main_id = self._insert_role_assignment(
            cursor, unit_id, main, "main_selector", board=0
        )
        first_id = self._insert_role_assignment(
            cursor, unit_id, first, "channel_serving", board=1, start=1, end=36, output=1
        )
        self._insert_role_assignment(
            cursor, unit_id, second, "channel_serving",
            board=2, start=37, end=72, output=2, extra=3,
        )
        role = cursor.execute(
            "SELECT switch_role FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE assignment_id = ?",
            main_id,
        ).fetchval()
        self.assertEqual(role, "main_selector")

        invalid = (
            ("single", {"board": 3}),  # second primary / single with board
            ("main_selector", {"board": 0}),  # second main selector
            ("channel_serving", {"board": 1, "start": 73, "end": 108, "output": 3}),
            ("channel_serving", {"board": 3, "start": 73, "end": 108, "output": 2}),
            ("channel_serving", {"board": 0, "start": 73, "end": 108, "output": 3}),
            ("channel_serving", {"board": 3, "start": 80, "end": 73, "output": 3}),
            ("channel_serving", {"board": 3, "start": 73, "end": 108}),
        )
        for role_name, fields in invalid:
            cursor.execute("SAVE TRANSACTION before_invalid")
            with self.subTest(role=role_name, fields=fields):
                with self.assertRaises(self.pyodbc.IntegrityError):
                    self._insert_role_assignment(
                        cursor, unit_id, third, role_name, **fields
                    )
            cursor.execute("ROLLBACK TRANSACTION before_invalid")

        run_id = self._create_run(main_id, str(uuid.uuid4()))
        run_switch_id = cursor.execute(
            """
            INSERT INTO dbo.IL_RUN_SWITCHES (
                run_id, assignment_id, switch_role, switch_serial, cli_board_number,
                selector_output, channel_start, channel_end, run_band, band_evidence_json
            )
            OUTPUT INSERTED.run_switch_id
            VALUES (?, ?, 'channel_serving', ?, 1, 1, 1, 36, 'O band', '{}')
            """,
            run_id,
            first_id,
            f"{prefix}-a",
        ).fetchval()
        self.assertGreater(run_switch_id, 0)
        cursor.execute("SAVE TRANSACTION before_bad_snapshot")
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.IL_RUN_SWITCHES (
                    run_id, assignment_id, switch_role, switch_serial,
                    cli_board_number, run_band
                ) VALUES (?, ?, 'main_selector', ?, 0, 'O band')
                """,
                run_id,
                main_id,
                f"{prefix}-main",
            )
        cursor.execute("ROLLBACK TRANSACTION before_bad_snapshot")

        cursor.execute(
            """
            INSERT INTO dbo.ASSIGNMENT_ATTESTATIONS (
                placeholder_assignment_id, attested_assignment_id, channel_start,
                channel_end, attested_by, attested_at_utc, reason
            ) VALUES (?, ?, 1, 36, 'integration-test', SYSUTCDATETIME(), 'unchanged')
            """,
            main_id,
            first_id,
        )
        cursor.execute("SAVE TRANSACTION before_bad_attestation")
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.ASSIGNMENT_ATTESTATIONS (
                    placeholder_assignment_id, attested_assignment_id, channel_start,
                    channel_end, attested_by, attested_at_utc, reason
                ) VALUES (?, ?, 1, 36, 'integration-test', SYSUTCDATETIME(), '  ')
                """,
                first_id,
                main_id,
            )
        cursor.execute("ROLLBACK TRANSACTION before_bad_attestation")
        cursor.close()

    def test_existing_assignments_default_to_single_role(self):
        cursor = self.connection.cursor()
        _unit_id, _switch_id, assignment_id = self._create_assignment("default-role")
        role = cursor.execute(
            "SELECT switch_role FROM dbo.UNIT_SWITCH_ASSIGNMENTS WHERE assignment_id = ?",
            assignment_id,
        ).fetchval()
        cursor.close()
        self.assertEqual(role, "single")

    def test_switch_cli_firmware_is_nullable_valid_json_without_affecting_scpi(self):
        import json
        from uuid import uuid4
        from domain.switch_firmware import parse_switch_firmware

        _, switch_id, _ = self._create_assignment(uuid4().hex)
        cursor = self.connection.cursor()
        self.assertIsNone(cursor.execute(
            "SELECT cli_firmware_json FROM dbo.SWITCHES WHERE switch_id = ?", switch_id
        ).fetchval())
        snapshot = parse_switch_firmware("Version: 00.00.00\nFW type: mems_rsc_base").as_dict()
        cursor.execute(
            "UPDATE dbo.SWITCHES SET firmware_version = ?, cli_firmware_json = ? WHERE switch_id = ?",
            "03.00.186", json.dumps(snapshot), switch_id,
        )
        row = cursor.execute(
            "SELECT firmware_version, JSON_VALUE(cli_firmware_json, '$.version') FROM dbo.SWITCHES WHERE switch_id = ?",
            switch_id,
        ).fetchone()
        self.assertEqual(tuple(row), ("03.00.186", "00.00.00"))
        with self.assertRaises(self.pyodbc.Error):
            cursor.execute("UPDATE dbo.SWITCHES SET cli_firmware_json = ? WHERE switch_id = ?", "invalid", switch_id)
        cursor.close()

    def test_session_summary_excludes_stop_gap(self):
        from uuid import uuid4
        _, _, assignment_id = self._create_assignment(uuid4().hex)
        run_id = self._create_run(assignment_id, str(uuid4()))
        cursor = self.connection.cursor()
        for start_minute, end_minute, duration in ((0, 12, 720000), (60, 68, 480000)):
            cursor.execute(
                "INSERT INTO dbo.IL_RUN_SESSIONS (run_id, client_session_uuid, "
                "started_at_utc, ended_at_utc, active_duration_ms, last_checkpoint_at_utc, "
                "end_reason, timing_quality) SELECT run_id, ?, "
                "DATEADD(minute, ?, run_started_at_utc), DATEADD(minute, ?, run_started_at_utc), "
                "?, DATEADD(minute, ?, run_started_at_utc), 'stopped', 'confirmed' "
                "FROM dbo.IL_RUNS WHERE run_id = ?",
                str(uuid4()), start_minute, end_minute, duration, end_minute, run_id,
            )
        cursor.execute(
            "UPDATE dbo.IL_RUNS SET completion_status = 'complete', "
            "run_ended_at_utc = DATEADD(minute, 68, run_started_at_utc) WHERE run_id = ?", run_id,
        )
        row = cursor.execute(
            "SELECT timing_session_count, active_test_ms, elapsed_ms, stopped_ms, "
            "timing_quality FROM dbo.vw_RunTimingSummary WHERE run_id = ?", run_id,
        ).fetchone()
        self.assertEqual(tuple(row), (2, 1200000, 4080000, 2880000, "confirmed"))
        cursor.close()

    def test_only_one_open_session_per_run_is_allowed(self):
        from uuid import uuid4
        _, _, assignment_id = self._create_assignment(uuid4().hex)
        run_id = self._create_run(assignment_id, str(uuid4()))
        cursor = self.connection.cursor()
        insert = (
            "INSERT INTO dbo.IL_RUN_SESSIONS (run_id, client_session_uuid, "
            "started_at_utc, active_duration_ms, last_checkpoint_at_utc, timing_quality) "
            "SELECT run_id, ?, run_started_at_utc, 0, run_started_at_utc, 'confirmed' "
            "FROM dbo.IL_RUNS WHERE run_id = ?"
        )
        cursor.execute(insert, str(uuid4()), run_id)
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(insert, str(uuid4()), run_id)
        cursor.close()

    def test_invalid_json_and_nonpositive_counts_are_rejected(self):
        cursor = self.connection.cursor()
        with self.assertRaises(Exception):
            cursor.execute(
                """
                INSERT INTO dbo.UNITS (
                    main_board_serial,
                    front_panel_channel_count
                ) VALUES (?, ?)
                """,
                "integration-invalid-count",
                0,
            )
        self.connection.rollback()

        unit_id = cursor.execute(
            """
            INSERT INTO dbo.UNITS (main_board_serial)
            OUTPUT INSERTED.unit_id
            VALUES (?)
            """,
            "integration-invalid-json-unit",
        ).fetchval()
        switch_id = cursor.execute(
            """
            INSERT INTO dbo.SWITCHES (
                switch_serial,
                switch_model,
                last_reported_scpi_channel_count
            )
            OUTPUT INSERTED.switch_id
            VALUES (?, ?, ?)
            """,
            "integration-invalid-json-switch",
            "OSX-150",
            48,
        ).fetchval()
        with self.assertRaises(Exception):
            cursor.execute(
                """
                INSERT INTO dbo.UNIT_SWITCH_ASSIGNMENTS (
                    unit_id,
                    switch_id,
                    installed_at_utc,
                    installed_by,
                    initial_channel_map_json
                ) VALUES (?, ?, SYSUTCDATETIME(), ?, ?)
                """,
                unit_id,
                switch_id,
                "integration-test",
                "not json",
            )
        self.connection.rollback()
        cursor.close()

    def test_invalid_status_and_duplicate_run_uuid_are_rejected(self):
        import uuid

        _unit_id, _switch_id, assignment_id = self._create_assignment("run-rules")
        cursor = self.connection.cursor()
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.IL_RUNS (
                    assignment_id,
                    run_number,
                    client_run_uuid,
                    run_started_at_utc,
                    tested_by,
                    wavelength_mode,
                    operating_band,
                    application_version,
                    completion_status,
                    measurement_hardware_json,
                    limit_snapshot_json
                ) VALUES (?, 1, ?, SYSUTCDATETIME(), ?, 'SM', 'O band', ?, ?, '{}', '{}')
                """,
                assignment_id,
                str(uuid.uuid4()),
                "integration-test",
                APP_VERSION,
                "not-a-status",
            )
        self.connection.rollback()

        _unit_id, _switch_id, assignment_id = self._create_assignment(
            "duplicate-run-uuid"
        )
        duplicate_uuid = str(uuid.uuid4())
        self._create_run(assignment_id, duplicate_uuid)
        with self.assertRaises(self.pyodbc.IntegrityError):
            self._create_run(assignment_id, duplicate_uuid)
        cursor.close()

    def test_only_one_active_assignment_per_unit_and_switch_is_allowed(self):
        cursor = self.connection.cursor()
        unit_id, switch_id, _assignment_id = self._create_assignment(
            "active-assignment"
        )
        second_switch_id = cursor.execute(
            """
            INSERT INTO dbo.SWITCHES (
                switch_serial,
                switch_model,
                last_reported_scpi_channel_count
            )
            OUTPUT INSERTED.switch_id
            VALUES (?, 'OSX-150', 48)
            """,
            "integration-second-switch",
        ).fetchval()
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.UNIT_SWITCH_ASSIGNMENTS (
                    unit_id,
                    switch_id,
                    installed_at_utc,
                    installed_by,
                    initial_channel_map_json
                ) VALUES (?, ?, SYSUTCDATETIME(), ?, '{}')
                """,
                unit_id,
                second_switch_id,
                "integration-test",
            )
        self.connection.rollback()

        second_unit_id = cursor.execute(
            """
            INSERT INTO dbo.UNITS (main_board_serial)
            OUTPUT INSERTED.unit_id
            VALUES (?)
            """,
            "integration-second-unit",
        ).fetchval()
        unit_id, switch_id, _assignment_id = self._create_assignment(
            "active-switch"
        )
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.UNIT_SWITCH_ASSIGNMENTS (
                    unit_id,
                    switch_id,
                    installed_at_utc,
                    installed_by,
                    initial_channel_map_json
                ) VALUES (?, ?, SYSUTCDATETIME(), ?, '{}')
                """,
                second_unit_id,
                switch_id,
                "integration-test",
            )
        cursor.close()

    def test_measurement_requires_complete_pair_and_unique_retry_identity(self):
        import uuid

        _unit_id, _switch_id, assignment_id = self._create_assignment(
            "measurement-rules"
        )
        run_id = self._create_run(assignment_id, str(uuid.uuid4()))
        cursor = self.connection.cursor()
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.IL_MEASUREMENTS (
                    measurement_uuid,
                    run_id,
                    logical_channel,
                    attempt_number,
                    wavelength_1_nm,
                    wavelength_1_il_db,
                    reference_snapshot_json,
                    written_at_utc,
                    written_by
                ) VALUES (?, ?, 1, 1, 1310, 0.5000, '{}', SYSUTCDATETIME(), ?)
                """,
                str(uuid.uuid4()),
                run_id,
                "integration-test",
            )
        self.connection.rollback()

        _unit_id, _switch_id, assignment_id = self._create_assignment(
            "measurement-uuid"
        )
        run_id = self._create_run(assignment_id, str(uuid.uuid4()))
        measurement_uuid = str(uuid.uuid4())
        insert_sql = """
            INSERT INTO dbo.IL_MEASUREMENTS (
                measurement_uuid,
                run_id,
                logical_channel,
                attempt_number,
                wavelength_1_nm,
                wavelength_1_il_db,
                wavelength_2_nm,
                wavelength_2_il_db,
                reference_snapshot_json,
                written_at_utc,
                written_by,
                physical_port
            ) VALUES (?, ?, ?, 1, 1310, 0.5000, 1550, 0.6000, '{}',
                      SYSUTCDATETIME(), ?, ?)
        """
        cursor.execute(
            insert_sql, measurement_uuid, run_id, 1, "integration-test", 1
        )
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                insert_sql, measurement_uuid, run_id, 2, "integration-test", 2
            )
        cursor.close()

    def test_negative_measurement_losses_are_rejected(self):
        import uuid

        _unit_id, _switch_id, assignment_id = self._create_assignment(
            "negative-measurement"
        )
        run_id = self._create_run(assignment_id, str(uuid.uuid4()))
        cursor = self.connection.cursor()
        with self.assertRaises(self.pyodbc.IntegrityError):
            cursor.execute(
                """
                INSERT INTO dbo.IL_MEASUREMENTS (
                    measurement_uuid,
                    run_id,
                    logical_channel,
                    attempt_number,
                    wavelength_1_nm,
                    wavelength_1_il_db,
                    wavelength_2_nm,
                    wavelength_2_il_db,
                    reference_snapshot_json,
                    written_at_utc,
                    written_by
                ) VALUES (?, ?, 1, 1, 1310, -0.1000, 1550, 0.5000, '{}',
                          SYSUTCDATETIME(), ?)
                """,
                str(uuid.uuid4()),
                run_id,
                "integration-test",
            )
        cursor.close()

    def test_current_views_select_latest_attempt_and_replacement(self):
        import uuid

        _unit_id, _switch_id, assignment_id = self._create_assignment("views")
        run_id = self._create_run(assignment_id, str(uuid.uuid4()))
        cursor = self.connection.cursor()
        for attempt_number, loss in ((1, 0.9), (2, 0.7)):
            cursor.execute(
                """
                INSERT INTO dbo.IL_MEASUREMENTS (
                    measurement_uuid,
                    run_id,
                    logical_channel,
                    physical_port,
                    attempt_number,
                    wavelength_1_nm,
                    wavelength_1_il_db,
                    wavelength_2_nm,
                    wavelength_2_il_db,
                    reference_snapshot_json,
                    written_at_utc,
                    written_by
                ) VALUES (?, ?, 1, 1, ?, 1310, ?, 1550, ?, '{}',
                          SYSUTCDATETIME(), ?)
                """,
                str(uuid.uuid4()),
                run_id,
                attempt_number,
                loss,
                loss,
                "integration-test",
            )
        cursor.execute(
            """
            INSERT INTO dbo.CHANNEL_REPLACEMENTS (
                assignment_id,
                logical_channel,
                previous_physical_port,
                replacement_physical_port,
                reason,
                replaced_by,
                replaced_at_utc
            ) VALUES (?, 1, 1, 41, ?, ?, SYSUTCDATETIME())
            """,
            assignment_id,
            "integration test",
            "integration-test",
        )

        attempt_number, current_loss = cursor.execute(
            """
            SELECT attempt_number, wavelength_1_il_db
            FROM dbo.vw_CurrentILMeasurements
            WHERE run_id = ? AND logical_channel = 1
            """,
            run_id,
        ).fetchone()
        effective_port, is_replaced = cursor.execute(
            """
            SELECT effective_physical_port, is_replaced
            FROM dbo.vw_CurrentChannelMap
            WHERE assignment_id = ? AND logical_channel = 1
            """,
            assignment_id,
        ).fetchone()
        cursor.close()

        self.assertEqual(attempt_number, 2)
        self.assertEqual(float(current_loss), 0.7)
        self.assertEqual(effective_port, 41)
        self.assertTrue(is_replaced)


if __name__ == "__main__":
    unittest.main()
