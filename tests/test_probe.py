"""In-process tests for how `smalls start` reads a failed connection.

No database server is involved: the Postgres and MySQL objects are real peewee
classes whose connection step is replaced, so these run anywhere.
"""

# pylint: disable=protected-access,too-few-public-methods

import pytest
from peewee import (
    Database,
    DatabaseProxy,
    InterfaceError,
    MySQLDatabase,
    OperationalError,
    PostgresqlDatabase,
    SqliteDatabase,
)

import smalls


class FakeCursor:
    """Just enough of a DB-API cursor for `SELECT 1 FROM pg_database`."""

    def __init__(self, server):
        self.server = server
        self.row = None

    def execute(self, sql, params=None):
        """Record whether the queried database name exists on the server."""
        self.server.queries.append((sql, params))
        self.row = (1,) if params and params[0] in self.server.databases else None

    def fetchone(self):
        """The single row, or None."""
        return self.row

    def close(self):
        """Nothing to release."""


class FakeConnection:
    """A DB-API connection that only knows how to hand out cursors."""

    def __init__(self, server):
        self.server = server
        self.closed = False

    def cursor(self):
        """A new cursor on the fake server."""
        return FakeCursor(self.server)

    def close(self):
        """Mark the connection closed so tests can check it was released."""
        self.closed = True


class FakeServer:
    """The state a fake Postgres server exposes to the probe."""

    def __init__(self, databases=("postgres",), up=True):
        self.databases = set(databases)
        self.up = up
        self.queries = []
        self.connections = []


def fake_postgres(server):
    """A PostgresqlDatabase subclass whose connections go to `server`."""

    class FakePostgres(PostgresqlDatabase):
        """Real peewee Postgres class; only the driver connect is faked."""

        def _connect(self):
            if not server.up:
                raise OperationalError(
                    "could not connect to server: Connection refused"
                )
            connection = FakeConnection(server)
            server.connections.append((self.database, connection))
            return connection

        def _set_server_version(self, conn):
            self.server_version = 160000

    return FakePostgres


def pg_error(message):
    """What peewee raises from a failed psycopg2 connect."""
    return OperationalError(message)


# Engine detection ============================================================


@pytest.mark.parametrize(
    "database, engine",
    [
        (PostgresqlDatabase("app"), "postgres"),
        (MySQLDatabase("app"), "mysql"),
        (SqliteDatabase("app.db"), "sqlite"),
        (Database("app"), "other"),
    ],
)
def test_engine_is_detected_by_peewee_class(database, engine):
    """Each peewee base class maps to its engine; anything else is 'other'."""
    assert smalls._engine(database) == engine


def test_engine_sees_through_subclasses_and_proxies():
    """Subclasses keep their engine and a DatabaseProxy is unwrapped first."""
    subclass = fake_postgres(FakeServer())("app")
    proxy = DatabaseProxy()
    proxy.initialize(MySQLDatabase("app"))

    assert smalls._engine(subclass) == "postgres"
    assert smalls._engine(proxy) == "mysql"
    assert smalls._unwrap(proxy) is proxy.obj


# Postgres ====================================================================


def test_postgres_missing_database_is_confirmed_through_the_maintenance_db():
    """The app db is absent from pg_database: missing, and the probe is closed."""
    server = FakeServer(databases={"postgres"})
    database = fake_postgres(server)("app", host="db.internal", user="app")

    verdict = smalls._classify_failure(
        database, pg_error('FATAL:  database "app" does not exist')
    )

    assert verdict == "missing"
    assert [name for name, _ in server.connections] == ["postgres"]
    assert all(connection.closed for _, connection in server.connections)
    assert server.queries[0][1] == ("app",)


def test_postgres_existing_database_keeps_retrying():
    """The app db is listed in pg_database: some other problem, so retry."""
    server = FakeServer(databases={"postgres", "app"})
    database = fake_postgres(server)("app")

    verdict = smalls._classify_failure(
        database, pg_error("FATAL:  sorry, too many clients already")
    )

    assert verdict == "retry"
    assert all(connection.closed for _, connection in server.connections)


def test_postgres_server_down_keeps_retrying():
    """When the maintenance db cannot be reached either, nothing is concluded."""
    server = FakeServer(up=False)
    database = fake_postgres(server)("app")

    verdict = smalls._classify_failure(
        database, pg_error("could not connect to server: Connection refused")
    )

    assert verdict == "retry"


@pytest.mark.parametrize(
    "message",
    [
        'FATAL:  password authentication failed for user "app"',
        'FATAL:  role "app" does not exist',
    ],
)
def test_postgres_bad_credentials_fail_fast(message):
    """Credentials never fix themselves: fail fast without probing."""
    server = FakeServer(databases={"postgres", "app"})
    database = fake_postgres(server)("app")

    assert smalls._classify_failure(database, pg_error(message)) == "auth"
    assert not server.connections


# MySQL =======================================================================


class DriverError(Exception):
    """Stands in for pymysql.err.OperationalError: args are (code, message)."""


@pytest.mark.parametrize(
    "code, verdict",
    [
        (1049, "missing"),
        (1045, "auth"),
        (1044, "auth"),
        (2003, "retry"),
        (1040, "retry"),
    ],
)
def test_mysql_error_codes(code, verdict):
    """1049 unknown database, 1045 access denied, anything else retries."""
    database = MySQLDatabase("app")
    driver_error = DriverError(code, "message from the server")
    # peewee re-raises driver errors as its own class with the driver error first.
    wrapped = OperationalError(driver_error, *driver_error.args)
    bare = OperationalError(code, "message from the server")

    assert smalls._classify_failure(database, wrapped) == verdict
    assert smalls._classify_failure(database, bare) == verdict


def test_mysql_error_without_a_code_retries():
    """An error that carries no numeric code cannot be classified: retry."""
    database = MySQLDatabase("app")
    assert smalls._classify_failure(database, InterfaceError("gone away")) == "retry"


# SQLite and other engines ====================================================


def test_sqlite_missing_file_is_missing(tmp_path):
    """A SQLite file that does not exist is a missing database."""
    assert smalls._sqlite_missing(SqliteDatabase(str(tmp_path / "nope.db")))
    (tmp_path / "there.db").write_bytes(b"")
    assert not smalls._sqlite_missing(SqliteDatabase(str(tmp_path / "there.db")))
    assert not smalls._sqlite_missing(SqliteDatabase(":memory:"))


def test_sqlite_file_uri_checks_the_path_part(tmp_path, monkeypatch):
    """With uri=True the file behind a `file:` URI is checked, query stripped."""
    monkeypatch.chdir(tmp_path)
    (tmp_path / "there.db").write_bytes(b"")

    def uri_db(name):
        return SqliteDatabase(name, uri=True)

    assert smalls._sqlite_missing(uri_db("file:nope.db?mode=rwc"))
    assert smalls._sqlite_missing(uri_db(f"file://{tmp_path}/nope.db"))
    assert not smalls._sqlite_missing(uri_db("file:there.db?cache=shared"))
    assert not smalls._sqlite_missing(uri_db(f"file://{tmp_path}/there.db"))
    assert not smalls._sqlite_missing(uri_db("file:mem?mode=memory"))
    # Not a URI host smalls can resolve: it cannot tell, so it does not say missing.
    assert not smalls._sqlite_missing(uri_db("file://otherhost/data.db"))
    # Without uri=True sqlite takes "file:..." as a plain file name.
    assert smalls._sqlite_missing(SqliteDatabase("file:there.db"))
    (tmp_path / "file:there.db").write_bytes(b"")
    assert not smalls._sqlite_missing(SqliteDatabase("file:there.db"))


def test_other_engines_always_retry():
    """An engine smalls has no probe for is retried until the timeout."""
    error = OperationalError("Login failed for user 'sa'")
    assert smalls._classify_failure(Database("app"), error) == "retry"


# The wait loop ===============================================================


def test_wait_exits_fast_on_a_missing_database(monkeypatch):
    """A confirmed missing database exits 1 without waiting for the timeout."""
    monkeypatch.setattr(smalls.time, "sleep", pytest.fail)
    server = FakeServer(databases={"postgres"})

    class MissingApp(fake_postgres(server)):
        """Connecting to `app` fails the way Postgres reports a missing db."""

        def _connect(self):
            if self.database == "app":
                raise OperationalError('FATAL:  database "app" does not exist')
            return super()._connect()

    with pytest.raises(SystemExit) as exit_info:
        smalls._wait_for_database(MissingApp("app"), timeout=300)
    assert exit_info.value.code == 1


def test_wait_retries_then_connects(monkeypatch):
    """Transient failures are retried with a growing delay until connect works."""
    sleeps = []
    monkeypatch.setattr(smalls.time, "sleep", sleeps.append)
    server = FakeServer(databases={"postgres", "app"}, up=False)

    class ComesUp(fake_postgres(server)):
        """Down for the first three attempts."""

        attempts = 0

        def _connect(self):
            if self.database == "app":
                ComesUp.attempts += 1
                server.up = ComesUp.attempts > 3
            return super()._connect()

    database = ComesUp("app")
    smalls._wait_for_database(database, timeout=300)

    assert not database.is_closed()
    assert sleeps == [1, 2, 4]
    database.close()


def test_each_attempt_is_bounded_by_the_remaining_time(monkeypatch):
    """connect_timeout goes to every attempt and probe, never stays on the db."""
    monkeypatch.setattr(smalls.time, "sleep", lambda seconds: None)
    server = FakeServer(databases={"postgres", "app"}, up=False)
    seen = []

    class Recording(fake_postgres(server)):
        """Records the connect parameters of every connection attempt."""

        def _connect(self):
            seen.append((self.database, dict(self.connect_params)))
            return super()._connect()

    database = Recording("app", host="db.internal")
    with pytest.raises(SystemExit):
        smalls._wait_for_database(database, timeout=1)

    assert seen, "no connection was attempted"
    for name, params in seen:
        assert params["host"] == "db.internal", name
        assert params["connect_timeout"] == 1, (name, params)
    assert {name for name, _ in seen} == {"app", "postgres"}
    assert database.connect_params == {"host": "db.internal"}


def test_a_shorter_connect_timeout_of_the_user_is_kept():
    """A connect_timeout already configured below the remaining time wins."""
    database = PostgresqlDatabase("app", connect_timeout=2)
    assert smalls._bounded_params(database, 60)["connect_timeout"] == 2
    assert smalls._bounded_params(database, 1.2)["connect_timeout"] == 1
    assert smalls._bounded_params(SqliteDatabase("x.db"), 5) == {}


def test_wait_gives_up_at_the_timeout(monkeypatch):
    """With the timeout spent, the last failure is reported and smalls exits 1."""
    monkeypatch.setattr(smalls.time, "sleep", lambda seconds: None)
    server = FakeServer(up=False)

    with pytest.raises(SystemExit) as exit_info:
        smalls._wait_for_database(fake_postgres(server)("app"), timeout=0)
    assert exit_info.value.code == 1
