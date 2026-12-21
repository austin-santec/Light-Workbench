import unittest
from unittest.mock import MagicMock

from config.database_config import DatabaseSettings
from infrastructure.database.connection import (
    DatabaseConnectionError,
    DatabaseConnectionFactory,
    DatabaseErrorCategory,
    build_sql_password_connection_string,
    build_connection_string,
    build_windows_connection_string,
    classify_database_exception,
)
from infrastructure.database.load_metrics import DatabaseLoadMetrics, activate_metrics


class _Cursor:
    def __init__(self):
        self.timeout = None
        self.closed = False

    def close(self):
        self.closed = True


class _Connection:
    def __init__(self):
        self.cursor_value = _Cursor()
        self.commits = 0
        self.rollbacks = 0
        self.closed = False

    def cursor(self):
        return self.cursor_value

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class _SessionConnection:
    def __init__(self):
        self.cursors = []
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.timeout = None

    def cursor(self):
        cursor = _Cursor()
        self.cursors.append(cursor)
        return cursor

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        self.closed = True


class DatabaseConnectionTests(unittest.TestCase):
    def test_coc_read_scope_restores_isolation_and_never_commits(self):
        for fail in (False, True):
            with self.subTest(fail=fail):
                connection = MagicMock()
                factory = DatabaseConnectionFactory(DatabaseSettings(), connector=lambda *args, **kwargs: connection)
                try:
                    with factory.coc_read_session():
                        with factory.transaction():
                            if fail:
                                raise ValueError("read failed")
                except ValueError:
                    self.assertTrue(fail)
                commands = [call.args[0] for call in connection.cursor.return_value.execute.call_args_list]
                self.assertEqual(commands, ["SET TRANSACTION ISOLATION LEVEL SERIALIZABLE", "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"])
                connection.commit.assert_not_called()
                connection.close.assert_called_once_with()
                self.assertGreaterEqual(connection.rollback.call_count, 1)

    def test_connection_string_uses_windows_auth_without_credentials(self):
        value = build_windows_connection_string(
            r"localhost\SQLEXPRESS",
            "LWBTestDB",
            "ODBC Driver 18 for SQL Server",
            True,
        )
        self.assertIn("Trusted_Connection=yes", value)
        self.assertNotIn("UID=", value.upper())
        self.assertNotIn("PWD=", value.upper())

    def test_connection_string_uses_sql_password_without_windows_auth(self):
        value = build_sql_password_connection_string(
            "tcp:AT-YOGA,49172",
            "LWBTestDB",
            "ODBC Driver 18 for SQL Server",
            "lwb_app",
            "TestOnly-Password-123!",
            True,
        )
        self.assertIn("UID={lwb_app}", value)
        self.assertIn("PWD={TestOnly-Password-123!}", value)
        self.assertNotIn("TRUSTED_CONNECTION", value.upper())

    def test_sql_password_connection_string_escapes_odbc_metacharacters(self):
        value = build_sql_password_connection_string(
            "tcp:server,49172",
            "LWBTestDB",
            "ODBC Driver 18 for SQL Server",
            "user;name",
            "pa};ss=word",
            True,
        )
        self.assertIn("UID={user;name}", value)
        self.assertIn("PWD={pa}};ss=word}", value)

    def test_runtime_builder_dispatches_to_sql_password_mode(self):
        settings = DatabaseSettings(
            server="tcp:AT-YOGA,49172",
            authentication="sql_password",
            username="lwb_app",
            password="TestOnly-Password-123!",
        )
        value = build_connection_string(settings)
        self.assertIn("UID={lwb_app}", value)
        self.assertNotIn("Trusted_Connection", value)

    def test_authentication_error_detail_redacts_passwords(self):
        result = classify_database_exception(
            Exception("28000", "Login failed PWD=TestOnly-Password-123!;"),
            ("TestOnly-Password-123!",),
        )
        self.assertEqual(result.category, DatabaseErrorCategory.AUTHENTICATION)
        self.assertNotIn("TestOnly-Password-123!", result.technical_detail)
        self.assertIn("PWD=<redacted>", result.technical_detail)

    def test_factory_bounds_connection_and_closes_it(self):
        created = _Connection()
        calls = []

        def connector(connection_string, **kwargs):
            calls.append((connection_string, kwargs))
            return created

        settings = DatabaseSettings(connection_timeout_seconds=7)
        factory = DatabaseConnectionFactory(settings, connector)
        with factory.connection() as connection:
            self.assertIs(connection, created)
        self.assertTrue(created.closed)
        self.assertEqual(calls[0][1]["timeout"], 7)
        self.assertFalse(calls[0][1]["autocommit"])

    def test_transaction_commits_and_sets_command_timeout(self):
        created = _Connection()
        factory = DatabaseConnectionFactory(
            DatabaseSettings(command_timeout_seconds=22),
            lambda *_args, **_kwargs: created,
        )
        with factory.transaction() as cursor:
            self.assertIs(cursor, created.cursor_value)
        self.assertEqual(created.commits, 1)
        self.assertEqual(created.rollbacks, 0)
        self.assertEqual(created.cursor_value.timeout, 22)
        self.assertTrue(created.cursor_value.closed)
        self.assertTrue(created.closed)

    def test_transaction_rolls_back_on_failure(self):
        created = _Connection()
        factory = DatabaseConnectionFactory(
            DatabaseSettings(), lambda *_args, **_kwargs: created
        )
        with self.assertRaisesRegex(RuntimeError, "failure"):
            with factory.transaction():
                raise RuntimeError("failure")
        self.assertEqual(created.commits, 0)
        self.assertEqual(created.rollbacks, 1)
        self.assertTrue(created.closed)

    def test_read_session_reuses_one_connection_and_one_transaction(self):
        created = _SessionConnection()
        connector_calls = []

        def connector(*args, **kwargs):
            connector_calls.append((args, kwargs))
            return created

        factory = DatabaseConnectionFactory(DatabaseSettings(), connector)
        metrics = DatabaseLoadMetrics("test")
        with activate_metrics(metrics):
            with factory.read_session() as outer_connection:
                with factory.connection() as nested_connection:
                    self.assertIs(nested_connection, outer_connection)
                with factory.transaction() as first_cursor:
                    self.assertIs(first_cursor, created.cursors[0])
                with factory.read_session() as nested_session:
                    self.assertIs(nested_session, outer_connection)
                    with factory.transaction() as second_cursor:
                        self.assertIs(second_cursor, created.cursors[1])

        self.assertEqual(len(connector_calls), 1)
        self.assertEqual(metrics.counts["database_connection_count"], 1)
        self.assertEqual(metrics.counts["database_transaction_count"], 1)
        self.assertIn("connection_open", metrics.stage_timings_ms)
        self.assertIn("read_session_cleanup", metrics.stage_timings_ms)
        self.assertEqual(created.commits, 0)
        self.assertEqual(created.rollbacks, 1)
        self.assertTrue(created.closed)
        self.assertTrue(all(cursor.closed for cursor in created.cursors))

    def test_failed_read_session_rolls_back_closes_and_does_not_leak(self):
        connections = [_SessionConnection(), _SessionConnection()]
        connector_calls = []

        def connector(*args, **kwargs):
            connection = connections[len(connector_calls)]
            connector_calls.append((args, kwargs))
            return connection

        factory = DatabaseConnectionFactory(DatabaseSettings(), connector)
        with self.assertRaisesRegex(RuntimeError, "read failure"):
            with factory.read_session():
                with factory.transaction():
                    raise RuntimeError("read failure")

        with factory.read_session():
            with factory.transaction():
                pass

        self.assertEqual(len(connector_calls), 2)
        self.assertEqual(connections[0].commits, 0)
        self.assertEqual(connections[0].rollbacks, 1)
        self.assertTrue(connections[0].closed)
        self.assertEqual(connections[1].rollbacks, 1)
        self.assertTrue(connections[1].closed)

    def test_common_odbc_errors_are_classified(self):
        cases = (
            (
                ("08001", "Encryption not supported on the client"),
                DatabaseErrorCategory.CONFIGURATION,
            ),
            (("IM002", "driver missing"), DatabaseErrorCategory.DRIVER_MISSING),
            (("HYT00", "timeout"), DatabaseErrorCategory.TIMEOUT),
            (("28000", "18456 login failed"), DatabaseErrorCategory.AUTHENTICATION),
            (("42000", "4060 cannot open database"), DatabaseErrorCategory.DATABASE_MISSING),
            (("42000", "permission denied 229"), DatabaseErrorCategory.PERMISSION_DENIED),
            (("08001", "10061 refused"), DatabaseErrorCategory.SERVER_UNAVAILABLE),
        )
        for arguments, expected in cases:
            with self.subTest(expected=expected):
                result = classify_database_exception(Exception(*arguments))
                self.assertIsInstance(result, DatabaseConnectionError)
                self.assertEqual(result.category, expected)


if __name__ == "__main__":
    unittest.main()
