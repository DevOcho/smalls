"""`smalls start` against real Postgres and MySQL servers in Docker.

Skipped automatically without Docker, the server image, or the driver; see
conftest.py.
"""

import time

import pytest


@pytest.fixture(name="project")
def fixture_project(tmp_path, server):
    """A project pointing at the `app` database, with an init script."""
    (tmp_path / "model.py").write_text(server.model_source(), encoding="utf-8")
    (tmp_path / "config.ini").write_text(
        "[smalls]\nmodel=model\nobject=db\nsmalls_version=1.0.0\n", encoding="utf-8"
    )
    (tmp_path / "initdb.py").write_text(
        "from model import db\n\n"
        "db.execute_sql('CREATE TABLE customer (id INTEGER PRIMARY KEY)')\n"
        "db.execute_sql('INSERT INTO customer (id) VALUES (1), (2)')\n",
        encoding="utf-8",
    )
    (tmp_path / "migrations").mkdir()
    yield tmp_path
    # Leave `app` empty for the next test of the same server.
    for table in ("gadget", "customer", "migration_history"):
        server.query(f"DROP TABLE IF EXISTS {table}")


def write_migration(project, name, sql):
    """A migration that runs one SQL statement."""
    (project / "migrations" / f"{name}.py").write_text(
        "from model import db\n\n\n"
        f"def migrate():\n    db.execute_sql({sql!r})\n\n\n"
        "def rollback():\n    pass\n",
        encoding="utf-8",
    )


def test_server_down_then_up_mid_run_keeps_the_data(project, server, run_smalls):
    """start waits for a server that comes back, then migrates; rows survive."""
    write_migration(project, "0001_third_customer", "INSERT INTO customer VALUES (3)")
    result = run_smalls(project, "start", "--first-install")
    assert result.returncode == 0, result.stdout + result.stderr

    write_migration(project, "0002_gadget", "CREATE TABLE gadget (id INTEGER)")
    server.stop()
    process = run_smalls(
        project,
        "start",
        env={"SMALLS_WAIT_TIMEOUT": "180", "SMALLS_VERSION": "1.1.0"},
        background=True,
    )
    time.sleep(5)
    server.start()
    output, _ = process.communicate(timeout=240)

    assert process.returncode == 0, output
    assert "Retrying" in output
    server.wait_ready()
    assert sorted(row[0] for row in server.query("SELECT id FROM customer")) == [
        1,
        2,
        3,
    ]
    assert sorted(
        row[0] for row in server.query("SELECT name FROM migration_history")
    ) == ["0001_third_customer", "0002_gadget"]


@pytest.mark.parametrize("args", [(), ("--first-install",)])
def test_missing_database_exits_fast_and_stays_missing(
    project, server, run_smalls, args
):
    """A database that does not exist is reported, never created."""
    (project / "model.py").write_text(
        server.model_source(database="nope"), encoding="utf-8"
    )

    began = time.monotonic()
    result = run_smalls(project, "start", *args, env={"SMALLS_WAIT_TIMEOUT": "120"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "does not exist" in result.stdout
    assert time.monotonic() - began < 60
    assert "nope" not in server.databases()


def test_bad_credentials_fail_fast(project, server, run_smalls):
    """Wrong credentials exit 1 without waiting for the timeout."""
    (project / "model.py").write_text(
        server.model_source(password="wrong"), encoding="utf-8"
    )

    began = time.monotonic()
    result = run_smalls(project, "start", env={"SMALLS_WAIT_TIMEOUT": "120"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "rejected the credentials" in result.stdout
    assert time.monotonic() - began < 60


def test_empty_database_is_refused_without_first_install(project, server, run_smalls):
    """An empty `app` database is not set up by a plain start."""
    write_migration(project, "0001_gadget", "CREATE TABLE gadget (id INTEGER)")

    result = run_smalls(project, "start")

    assert result.returncode == 1, result.stdout + result.stderr
    assert server.query(
        "SELECT COUNT(*) FROM information_schema.tables "
        "WHERE table_name IN ('gadget', 'customer', 'migration_history')"
    ) == [(0,)]


def test_a_server_that_never_answers_is_bounded_by_the_timeout(
    project, server, run_smalls
):
    """A paused server accepts TCP and never replies; start still gives up."""
    write_migration(project, "0001_third_customer", "INSERT INTO customer VALUES (3)")
    assert run_smalls(project, "start", "--first-install").returncode == 0

    server.pause()
    try:
        began = time.monotonic()
        result = run_smalls(project, "start", env={"SMALLS_WAIT_TIMEOUT": "5"})
        elapsed = time.monotonic() - began
    finally:
        server.unpause()

    assert result.returncode == 1, result.stdout + result.stderr
    assert "SMALLS_WAIT_TIMEOUT" in result.stdout
    assert elapsed < 5 + 15, elapsed


# PostgreSQL schemas ==========================================================


@pytest.fixture(name="app_schema")
def fixture_app_schema(server):
    """A non-public `app` schema in the `app` database, dropped afterwards."""
    if server.engine != "postgres":
        pytest.skip("schemas and search_path are PostgreSQL only")
    server.query("CREATE SCHEMA app")
    yield
    server.query("DROP SCHEMA app CASCADE")


def test_history_in_the_search_path_schema_is_found(
    project, server, run_smalls, app_schema
):
    """History living in the search_path schema is history, for every command."""
    del app_schema
    (project / "model.py").write_text(
        server.model_source(extra=", options='-c search_path=app'"),
        encoding="utf-8",
    )
    write_migration(project, "0001_t1", "CREATE TABLE t1 (id INTEGER)")
    assert run_smalls(project, "magic").returncode == 0
    write_migration(project, "0002_t2", "CREATE TABLE t2 (id INTEGER)")

    result = run_smalls(project, "start", env={"SMALLS_VERSION": "1.1.0"})
    assert result.returncode == 0, result.stdout + result.stderr

    write_migration(project, "0003_t3", "CREATE TABLE t3 (id INTEGER)")
    result = run_smalls(
        project, "start", "--first-install", env={"SMALLS_VERSION": "1.2.0"}
    )
    assert result.returncode == 0, result.stdout + result.stderr

    write_migration(project, "0004_t4", "CREATE TABLE t4 (id INTEGER)")
    result = run_smalls(
        project,
        "magic",
        env={"SMALLS_VERSION": "1.3.0", "SMALLS_EXPECT_EXISTING": "true"},
    )
    assert result.returncode == 0, result.stdout + result.stderr

    names = server.query("SELECT name FROM app.migration_history ORDER BY name")
    assert [row[0] for row in names] == ["0001_t1", "0002_t2", "0003_t3", "0004_t4"]
    # The init script never ran: no customer table anywhere.
    assert server.query(
        "SELECT COUNT(*) FROM pg_tables WHERE tablename = 'customer'"
    ) == [(0,)]
    assert server.query(
        "SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public'"
    ) == [(0,)]


@pytest.mark.parametrize("args", [(), ("--first-install",)])
def test_data_only_in_another_schema_is_not_empty(
    project, server, run_smalls, app_schema, args
):
    """Tables outside public still mean the database holds data."""
    del app_schema
    server.query("CREATE TABLE app.customers (id INTEGER)")
    server.query("INSERT INTO app.customers VALUES (1)")

    result = run_smalls(project, "start", *args)

    assert result.returncode == 1, result.stdout + result.stderr
    assert server.query(
        "SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public'"
    ) == [(0,)]
    assert server.query("SELECT id FROM app.customers") == [(1,)]


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE VIEW app.report AS SELECT 1 AS x",
        "CREATE MATERIALIZED VIEW app.totals AS SELECT 1 AS x",
        "CREATE SEQUENCE app.counter",
    ],
)
def test_views_and_sequences_count_as_data(
    project, server, run_smalls, app_schema, statement
):
    """--first-install refuses a database that holds only non-table objects."""
    del app_schema
    server.query(statement)

    result = run_smalls(project, "start", "--first-install")

    assert result.returncode == 1, result.stdout + result.stderr
    assert server.query(
        "SELECT COUNT(*) FROM pg_tables WHERE schemaname = 'public'"
    ) == [(0,)]
