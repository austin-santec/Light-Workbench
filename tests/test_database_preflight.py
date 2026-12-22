import unittest
from unittest.mock import MagicMock, patch

from application.database_diagnostics import DatabaseDiagnosticsService
from config.database_config import DatabaseSettings
from infrastructure.database.connection import DatabaseConnectionFactory, DatabaseErrorCategory
from infrastructure.database.migrations import AppliedMigration, discover_migrations
from infrastructure.database.preflight import check_database_connectivity, check_database_preflight


class _Cursor:
    def __init__(self, connection):
        self.connection = connection
        self.rows = []

    def execute(self, sql, *_parameters):
        normalized = " ".join(sql.split()).upper()
        if "SELECT OBJECT_ID" in normalized:
            self.rows = [(1 if self.connection.table_exists else None,)]
        elif normalized.startswith("SELECT MIGRATION_ID"):
            self.rows = [
                (item.migration_id, item.name, item.checksum)
                for item in self.connection.applied
            ]
        return self

    def fetchone(self):
        return self.rows[0]

    def fetchall(self):
        return list(self.rows)

    def close(self):
        pass


class _Connection:
    def __init__(self, applied=(), table_exists=True):
        self.applied = tuple(applied)
        self.table_exists = table_exists
        self.closed = False
        self.timeout = None

    def cursor(self):
        return _Cursor(self)

    def close(self):
        self.closed = True


class _Factory:
    def __init__(self, connection):
        self.settings = DatabaseSettings()
        self._connection = connection

    def connection(self):
        connection = self._connection

        class Context:
            def __enter__(self):
                return connection

            def __exit__(self, *_args):
                connection.close()

        return Context()


class _Logger:
    def __init__(self):
        self.records = []

    def record(self, *args, **kwargs):
        self.records.append((args, kwargs))


class DatabasePreflightTests(unittest.TestCase):
    def test_current_schema_is_ready_and_connection_is_closed(self):
        migrations = discover_migrations()
        connection = _Connection(
            [
                AppliedMigration(item.migration_id, item.name, item.checksum)
                for item in migrations
            ]
        )
        result = check_database_preflight(_Factory(connection))
        self.assertTrue(result.ready)
        self.assertEqual(result.current_schema_version, 11)
        self.assertTrue(connection.closed)

    def test_missing_schema_is_reported_as_outdated_without_mutation(self):
        connection = _Connection(table_exists=False)
        result = check_database_preflight(_Factory(connection))
        self.assertFalse(result.ready)
        self.assertEqual(result.category, DatabaseErrorCategory.SCHEMA_OUTDATED)
        self.assertEqual(result.current_schema_version, 0)

    def test_checksum_change_is_invalid_schema(self):
        migration = discover_migrations()[0]
        connection = _Connection(
            [AppliedMigration(migration.migration_id, migration.name, "0" * 64)]
        )
        result = check_database_preflight(_Factory(connection))
        self.assertEqual(result.category, DatabaseErrorCategory.SCHEMA_INVALID)

    def test_diagnostic_log_contains_no_credentials_or_connection_string(self):
        migrations = discover_migrations()
        connection = _Connection(
            [
                AppliedMigration(item.migration_id, item.name, item.checksum)
                for item in migrations
            ]
        )
        logger = _Logger()

        class FactoryType:
            def __init__(self, _settings):
                self.settings = _settings

            def connection(self):
                return _Factory(connection).connection()

        result = DatabaseDiagnosticsService(logger, FactoryType).check(
            DatabaseSettings(enabled=True)
        )
        self.assertTrue(result.ready)
        fields = logger.records[0][1]
        self.assertNotIn("password", fields)
        self.assertNotIn("connection_string", fields)
        self.assertEqual(fields["status"], "ready")

    def test_quiet_health_preflight_does_not_emit_standard_preflight_event(self):
        migrations = discover_migrations()
        connection = _Connection(
            [
                AppliedMigration(item.migration_id, item.name, item.checksum)
                for item in migrations
            ]
        )
        logger = _Logger()

        class FactoryType:
            def __init__(self, _settings):
                self.settings = _settings

            def connection(self):
                return _Factory(connection).connection()

        result = DatabaseDiagnosticsService(logger, FactoryType).check(
            DatabaseSettings(enabled=True),
            record_event=False,
        )

        self.assertTrue(result.ready)
        self.assertEqual(logger.records, [])


class DatabaseConnectivityTests(unittest.TestCase):
    def _factory(self, *, database_name="LWBTestDB", error=None):
        connection = MagicMock()
        cursor = connection.cursor.return_value
        cursor.fetchone.return_value = (database_name,)
        if error is not None:
            cursor.execute.side_effect = error
        settings = DatabaseSettings(connection_timeout_seconds=3, command_timeout_seconds=7)
        connector = MagicMock(return_value=connection)
        factory = DatabaseConnectionFactory(settings, connector=connector)
        return factory, connection, cursor, connector

    def test_one_read_only_query_no_migration_access_and_all_resources_closed(self):
        factory, connection, cursor, connector = self._factory()
        with patch(
            "infrastructure.database.preflight.discover_migrations",
            side_effect=AssertionError("Periodic checks must not read migration files"),
        ), patch(
            "infrastructure.database.preflight.MigrationRunner",
            side_effect=AssertionError("Periodic checks must not read migration history"),
        ):
            result = check_database_connectivity(factory)
        self.assertTrue(result.connected)
        self.assertFalse(hasattr(result, "current_schema_version"))
        cursor.execute.assert_called_once_with("SELECT DB_NAME()")
        cursor.close.assert_called_once_with()
        connection.close.assert_called_once_with()
        connection.commit.assert_not_called()
        self.assertEqual(connection.timeout, 7)
        self.assertEqual(connector.call_args.kwargs["timeout"], 3)
        self.assertFalse(connector.call_args.kwargs["autocommit"])

    def test_wrong_database_or_missing_identity_is_not_connected(self):
        for row in [("OtherDatabase",), None, (None,)]:
            with self.subTest(row=row):
                factory, connection, cursor, _connector = self._factory()
                cursor.fetchone.return_value = row
                result = check_database_connectivity(factory)
                self.assertFalse(result.connected)
                self.assertEqual(result.category, DatabaseErrorCategory.CONFIGURATION)
                cursor.close.assert_called_once_with()
                connection.close.assert_called_once_with()

    def test_query_failures_classified_without_leaking_details_and_resources_closed(self):
        for detail, category in [
            ("HYT00 timeout PWD=secret", DatabaseErrorCategory.TIMEOUT),
            ("28000 Login failed PWD=secret", DatabaseErrorCategory.AUTHENTICATION),
            ("08S01 connection lost PWD=secret", DatabaseErrorCategory.SERVER_UNAVAILABLE),
            ("229 permission denied PWD=secret", DatabaseErrorCategory.PERMISSION_DENIED),
        ]:
            with self.subTest(category=category):
                factory, connection, cursor, _connector = self._factory(error=RuntimeError(detail))
                result = check_database_connectivity(factory)
                self.assertFalse(result.connected)
                self.assertEqual(result.category, category)
                self.assertNotIn("secret", repr(result))
                cursor.close.assert_called_once_with()
                connection.close.assert_called_once_with()

    def test_connection_failure_is_classified_without_opening_cursor(self):
        factory, connection, _cursor, connector = self._factory()
        connector.side_effect = RuntimeError("28000 Login failed PWD=secret")
        result = check_database_connectivity(factory)
        self.assertFalse(result.connected)
        self.assertEqual(result.category, DatabaseErrorCategory.AUTHENTICATION)
        self.assertNotIn("secret", repr(result))
        connection.cursor.assert_not_called()

    def test_cleanup_failure_is_not_reported_as_success(self):
        factory, connection, cursor, _connector = self._factory()
        cursor.close.side_effect = RuntimeError("08S01 close failed")
        result = check_database_connectivity(factory)
        self.assertFalse(result.connected)
        connection.close.assert_called_once_with()

    def test_connectivity_diagnostics_do_not_emit_full_preflight_event(self):
        factory, _connection, _cursor, _connector = self._factory()
        logger = _Logger()
        result = DatabaseDiagnosticsService(logger, factory=factory).check_connectivity(factory.settings)
        self.assertTrue(result.connected)
        self.assertEqual(logger.records, [])


if __name__ == "__main__":
    unittest.main()
