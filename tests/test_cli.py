"""Smoke tests for the installed `smalls` console script.

They run the real entry point in a subprocess, from a throwaway SQLite project,
because what is most likely to break is invisible to the linters: the project
root not being on sys.path, and work happening at import time.
"""

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

# The script installed next to the interpreter running the tests, not whichever
# `smalls` comes first on PATH.
SMALLS = shutil.which("smalls", path=str(Path(sys.executable).parent))

pytestmark = pytest.mark.skipif(
    SMALLS is None, reason="smalls is not installed in this environment"
)


def run_smalls(folder, *args, answer=None, env=None):
    """Run `smalls` from `folder` and return the finished process.

    `env` adds variables on top of a clean environment with no SMALLS_*.
    """
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SMALLS_")}
    clean_env.pop("PYTHONPATH", None)
    clean_env["PYTHONIOENCODING"] = "utf-8"
    clean_env.update(env or {})
    return subprocess.run(
        [SMALLS, *args],
        cwd=folder,
        env=clean_env,
        input=answer,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )


def history(project):
    """The migration_history rows as (name, version) tuples."""
    with closing(sqlite3.connect(project / "test.db")) as connection:
        return connection.execute(
            "SELECT name, version FROM migration_history ORDER BY name"
        ).fetchall()


@pytest.fixture(name="project")
def fixture_project(tmp_path):
    """A minimal project: a SQLite model, a config.ini and a migrations folder."""
    (tmp_path / "model.py").write_text(
        'from peewee import SqliteDatabase\n\ndb = SqliteDatabase("test.db")\n',
        encoding="utf-8",
    )
    (tmp_path / "config.ini").write_text(
        "[smalls]\nmodel=model\nobject=db\nsmalls_version=1.0.0\n", encoding="utf-8"
    )
    (tmp_path / "migrations").mkdir()
    return tmp_path


def test_help_needs_no_config_and_no_database(tmp_path):
    """--help works in an empty folder and leaves it empty."""
    assert run_smalls(tmp_path, "--help").returncode == 0
    result = run_smalls(tmp_path, "migrate", "--help")
    assert result.returncode == 0
    assert "Run migrations" in result.stdout
    result = run_smalls(tmp_path, "start", "--help")
    assert result.returncode == 0
    assert "--first-install" in result.stdout
    assert not list(tmp_path.iterdir())


def test_missing_model_is_an_error(tmp_path):
    """A command without a configured model exits 1 and says why."""
    result = run_smalls(tmp_path, "status")
    assert result.returncode == 1
    assert "No model configured" in result.stdout


def test_empty_config_values_fall_back_to_env_and_defaults(project):
    """A config.ini with blank keys (as CI templates write it) behaves like missing keys."""
    (project / "config.ini").write_text(
        "[smalls]\nMODEL=\nOBJECT=\nSMALLS_VERSION=\n", encoding="utf-8"
    )
    env = {"SMALLS_MODEL": "model", "SMALLS_VERSION": "1.0.0"}
    assert run_smalls(project, "create", "first", env=env).returncode == 0

    result = run_smalls(project, "migrate", env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == [("0001_first", "1.0.0")]


def test_blank_smalls_version_counts_as_not_configured(project):
    """A blank smalls_version must not read as a downgrade to 0.0.0."""
    assert run_smalls(project, "create", "first").returncode == 0
    assert run_smalls(project, "migrate").returncode == 0
    (project / "config.ini").write_text(
        "[smalls]\nmodel=model\nobject=db\nsmalls_version=\n", encoding="utf-8"
    )

    result = run_smalls(project, "magic")
    assert result.returncode == 1
    assert "is not set" in result.stdout
    assert "SMALLS_ALLOW_AUTO_ROLLBACK" not in result.stdout


def test_create_migrate_status_rollback(project):
    """The model and migrations/ are found from the project root."""
    assert run_smalls(project, "create", "first").returncode == 0
    assert (project / "migrations" / "0001_first.py").is_file()

    result = run_smalls(project, "migrate")
    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == [("0001_first", "1.0.0")]

    result = run_smalls(project, "status")
    assert result.returncode == 0
    assert "0001_first" in result.stdout

    result = run_smalls(project, "rollback", "0000", answer="y\n")
    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == []


# `start`, SMALLS_EXPECT_EXISTING and SMALLS_POST_SCRIPTS =====================


def tables(project):
    """Every table in the project database, migration_history included."""
    with closing(sqlite3.connect(project / "test.db")) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
    return [name for name, in rows]


def create_empty_database(project):
    """What infrastructure hands over: the database exists and holds nothing."""
    with closing(sqlite3.connect(project / "test.db")) as connection:
        connection.execute("VACUUM")  # forces the file to be written
    assert (project / "test.db").is_file()


def write_migration(project, name, sql):
    """A migration that runs one SQL statement against the project database."""
    (project / "migrations" / f"{name}.py").write_text(
        "from model import db\n\n\n"
        f"def migrate():\n    db.execute_sql({sql!r})\n\n\n"
        "def rollback():\n    pass\n",
        encoding="utf-8",
    )


def write_init_script(project, name="initdb.py"):
    """An init script that creates the base schema and leaves a marker file."""
    (project / name).write_text(
        "import sqlite3\n"
        "from contextlib import closing\n"
        "from pathlib import Path\n\n"
        'with closing(sqlite3.connect("test.db")) as connection:\n'
        '    connection.execute("CREATE TABLE widget (id INTEGER PRIMARY KEY)")\n'
        "    connection.commit()\n"
        'Path("init.ran").write_text("yes")\n',
        encoding="utf-8",
    )


def test_start_refuses_an_empty_database_and_creates_nothing(project):
    """No history and no tables: start exits 1 and leaves the database empty."""
    create_empty_database(project)
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, "start")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "first-install" in result.stdout
    assert tables(project) == []


def test_start_refuses_tables_without_history(project):
    """Tables but no history is data smalls cannot place: exit 1, touch nothing."""
    create_empty_database(project)
    with closing(sqlite3.connect(project / "test.db")) as connection:
        connection.execute("CREATE TABLE customer (id INTEGER)")
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, "start")

    assert result.returncode == 1, result.stdout + result.stderr
    assert tables(project) == ["customer"]


def test_start_with_missing_sqlite_file_exits_and_does_not_create_it(project):
    """A missing database is never created: connecting would create the file."""
    result = run_smalls(project, "start")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "does not exist" in result.stdout
    assert not (project / "test.db").exists()

    result = run_smalls(project, "start", "--first-install")
    assert result.returncode == 1, result.stdout + result.stderr
    assert not (project / "test.db").exists()


def test_start_first_install_runs_init_then_every_migration(project):
    """--first-install on an empty database runs init_script, then migrations."""
    create_empty_database(project)
    write_init_script(project)
    write_migration(project, "0001_add_gadget", "CREATE TABLE gadget (id INTEGER)")
    write_migration(project, "0002_add_widget_row", "INSERT INTO widget VALUES (1)")

    result = run_smalls(project, "start", "--first-install")

    assert result.returncode == 0, result.stdout + result.stderr
    assert (project / "init.ran").is_file()
    assert history(project) == [
        ("0001_add_gadget", "1.0.0"),
        ("0002_add_widget_row", "1.0.0"),
    ]
    assert tables(project) == ["gadget", "migration_history", "widget"]


def test_start_first_install_refuses_existing_tables(project):
    """--first-install never runs init_script over data that has no history."""
    create_empty_database(project)
    with closing(sqlite3.connect(project / "test.db")) as connection:
        connection.execute("CREATE TABLE customer (id INTEGER)")
    write_init_script(project)

    result = run_smalls(project, "start", "--first-install")

    assert result.returncode == 1, result.stdout + result.stderr
    assert not (project / "init.ran").exists()
    assert tables(project) == ["customer"]


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE VIEW report AS SELECT 1 AS x",
        "CREATE TABLE migration_history (id INTEGER PRIMARY KEY, "
        "name VARCHAR(255) UNIQUE, migrated_at DATETIME, version VARCHAR(32))",
    ],
)
def test_start_first_install_counts_any_schema_object(project, statement):
    """A view is data too; only migration_history itself does not count."""
    create_empty_database(project)
    with closing(sqlite3.connect(project / "test.db")) as connection:
        connection.execute(statement)
    write_init_script(project)

    result = run_smalls(project, "start", "--first-install")

    if "VIEW" in statement:
        assert result.returncode == 1, result.stdout + result.stderr
        assert not (project / "init.ran").exists()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert (project / "init.ran").exists()


def test_start_first_install_ignores_expect_existing(project):
    """--first-install is the one explicit exception to SMALLS_EXPECT_EXISTING."""
    create_empty_database(project)
    write_init_script(project)
    write_migration(project, "0001_add_gadget", "CREATE TABLE gadget (id INTEGER)")

    result = run_smalls(
        project, "start", "--first-install", env={"SMALLS_EXPECT_EXISTING": "true"}
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == [("0001_add_gadget", "1.0.0")]


def test_start_first_install_requires_the_init_script(project):
    """A missing init_script is an error here, not 'nothing to run'."""
    create_empty_database(project)
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, "start", "--first-install")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "initdb.py" in result.stdout
    assert tables(project) == []


def test_start_with_history_migrates_forward(project):
    """With history present, start runs the pending migrations like magic."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    write_migration(project, "0002_gadget", "CREATE TABLE gadget (id INTEGER)")

    result = run_smalls(project, "start", env={"SMALLS_VERSION": "1.1.0"})

    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == [("0001_widget", "1.0.0"), ("0002_gadget", "1.1.0")]


def test_start_first_install_with_history_behaves_like_start(project):
    """--first-install on a database that has history just migrates forward."""
    write_init_script(project)
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    write_migration(project, "0002_gadget", "CREATE TABLE gadget (id INTEGER)")

    result = run_smalls(project, "start", "--first-install")

    assert result.returncode == 0, result.stdout + result.stderr
    assert not (project / "init.ran").exists()
    assert [name for name, _ in history(project)] == ["0001_widget", "0002_gadget"]


def test_start_does_not_roll_back_without_permission(project):
    """The rollback stays behind SMALLS_ALLOW_AUTO_ROLLBACK, as in magic."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert (
        run_smalls(project, "migrate", env={"SMALLS_VERSION": "2.0.0"}).returncode == 0
    )

    result = run_smalls(project, "start", env={"SMALLS_VERSION": "1.0.0"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "SMALLS_ALLOW_AUTO_ROLLBACK" in result.stdout
    assert history(project) == [("0001_widget", "2.0.0")]


def test_start_retries_until_the_database_answers(project):
    """Connection errors are retried; the run continues once the server is up."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    write_migration(project, "0002_gadget", "CREATE TABLE gadget (id INTEGER)")
    (project / "model.py").write_text(
        "from peewee import OperationalError, SqliteDatabase\n\n\n"
        "class Flaky(SqliteDatabase):\n"
        "    failures = 2\n\n"
        "    def _connect(self):\n"
        "        if Flaky.failures:\n"
        "            Flaky.failures -= 1\n"
        '            raise OperationalError("server is starting up")\n'
        "        return super()._connect()\n\n\n"
        'db = Flaky("test.db")\n',
        encoding="utf-8",
    )

    result = run_smalls(project, "start", env={"SMALLS_WAIT_TIMEOUT": "60"})

    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("server is starting up") == 2
    assert [name for name, _ in history(project)] == ["0001_widget", "0002_gadget"]


def test_start_gives_up_after_the_wait_timeout(project):
    """An engine smalls cannot probe is retried until the timeout, then exit 1."""
    (project / "model.py").write_text(
        "from peewee import Database, OperationalError\n\n\n"
        "class Unreachable(Database):\n"
        "    def _connect(self):\n"
        '        raise OperationalError("connection refused")\n\n\n'
        'db = Unreachable("app")\n',
        encoding="utf-8",
    )

    result = run_smalls(project, "start", env={"SMALLS_WAIT_TIMEOUT": "1"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "connection refused" in result.stdout
    assert "SMALLS_WAIT_TIMEOUT" in result.stdout


def test_start_rejects_an_invalid_wait_timeout(project):
    """A timeout that is not a whole number of seconds is a config error."""
    create_empty_database(project)
    result = run_smalls(project, "start", env={"SMALLS_WAIT_TIMEOUT": "soon"})
    assert result.returncode == 1, result.stdout + result.stderr
    assert "SMALLS_WAIT_TIMEOUT" in result.stdout


def test_start_runs_post_scripts_in_order(project):
    """SMALLS_POST_SCRIPTS run after the migrations, in the order given."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    for name in ("first.py", "second.py"):
        (project / name).write_text(
            f'with open("post.log", "a") as log:\n    log.write("{name}\\n")\n',
            encoding="utf-8",
        )

    result = run_smalls(
        project, "start", env={"SMALLS_POST_SCRIPTS": "first.py, second.py"}
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert (project / "post.log").read_text() == "first.py\nsecond.py\n"


def test_start_fails_when_a_post_script_fails(project):
    """A failing post script fails start with its exit code; later ones never run."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    (project / "broken.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    (project / "after.py").write_text('open("after.ran", "w").close()\n')

    result = run_smalls(
        project, "start", env={"SMALLS_POST_SCRIPTS": "broken.py,after.py"}
    )

    assert result.returncode == 3, result.stdout + result.stderr
    assert not (project / "after.ran").exists()


def test_start_fails_when_a_post_script_is_missing(project):
    """A post script that does not exist cannot exit 0, so start fails."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0

    result = run_smalls(project, "start", env={"SMALLS_POST_SCRIPTS": "nope.py"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "nope.py" in result.stdout


@pytest.mark.parametrize("command", ["magic", "migrate"])
def test_expect_existing_refuses_a_database_without_history_table(project, command):
    """SMALLS_EXPECT_EXISTING: no migration_history table is an error, not a setup."""
    create_empty_database(project)
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, command, env={"SMALLS_EXPECT_EXISTING": "true"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert "SMALLS_EXPECT_EXISTING" in result.stdout
    assert tables(project) == []


@pytest.mark.parametrize("command", ["magic", "migrate"])
def test_expect_existing_refuses_an_empty_history(project, command):
    """SMALLS_EXPECT_EXISTING: an empty migration_history is refused too."""
    create_empty_database(project)
    with closing(sqlite3.connect(project / "test.db")) as connection:
        connection.execute(
            "CREATE TABLE migration_history (id INTEGER PRIMARY KEY, "
            "name VARCHAR(255) UNIQUE, migrated_at DATETIME, version VARCHAR(32))"
        )
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, command, env={"SMALLS_EXPECT_EXISTING": "true"})

    assert result.returncode == 1, result.stdout + result.stderr
    assert history(project) == []
    assert tables(project) == ["migration_history"]


def test_expect_existing_still_migrates_a_database_with_history(project):
    """SMALLS_EXPECT_EXISTING only blocks empty history, not ordinary deploys."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")
    assert run_smalls(project, "migrate").returncode == 0
    write_migration(project, "0002_gadget", "CREATE TABLE gadget (id INTEGER)")

    result = run_smalls(
        project,
        "magic",
        env={"SMALLS_EXPECT_EXISTING": "true", "SMALLS_VERSION": "1.1.0"},
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert [name for name, _ in history(project)] == ["0001_widget", "0002_gadget"]


@pytest.mark.parametrize("command", ["magic", "migrate"])
def test_without_expect_existing_empty_history_still_migrates(project, command):
    """Regression: without the flag, magic and migrate set up a fresh database."""
    write_migration(project, "0001_widget", "CREATE TABLE widget (id INTEGER)")

    result = run_smalls(project, command)

    assert result.returncode == 0, result.stdout + result.stderr
    assert history(project) == [("0001_widget", "1.0.0")]
    assert "migration_history" in tables(project)
