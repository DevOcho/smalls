"""Docker-backed database servers for the `smalls start` integration tests.

Every test here is skipped, not failed, when Docker is not usable, when the
server image is not already pulled, or when the Python driver is not installed.
Images are never pulled by the tests: run `docker pull <image>` to enable them.
The images can be changed with SMALLS_IT_POSTGRES_IMAGE / SMALLS_IT_MYSQL_IMAGE.
"""

import importlib
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

SMALLS = shutil.which("smalls", path=str(Path(sys.executable).parent))

ENGINES = {
    "postgres": {
        "image": os.environ.get("SMALLS_IT_POSTGRES_IMAGE", "postgres:16-alpine"),
        "driver": "psycopg2",
        "port": 5432,
        "env": {"POSTGRES_PASSWORD": "secret", "POSTGRES_DB": "app"},
        "user": "postgres",
        "peewee_class": "PostgresqlDatabase",
        "list_databases": "SELECT datname FROM pg_database",
    },
    "mysql": {
        "image": os.environ.get("SMALLS_IT_MYSQL_IMAGE", "mysql:8.4"),
        "driver": "pymysql",
        "port": 3306,
        "env": {"MYSQL_ROOT_PASSWORD": "secret", "MYSQL_DATABASE": "app"},
        "user": "root",
        "peewee_class": "MySQLDatabase",
        "list_databases": "SHOW DATABASES",
    },
}


def _docker(*args, check=True):
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=check
    )


def _docker_usable():
    if shutil.which("docker") is None:
        return False
    try:
        return _docker("info", check=False).returncode == 0
    except OSError:
        return False


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Server:
    """One database server container on a fixed localhost port."""

    def __init__(self, engine):
        self.engine = engine
        self.spec = ENGINES[engine]
        self.port = _free_port()
        self.driver = importlib.import_module(self.spec["driver"])
        env_args = [
            arg for k, v in self.spec["env"].items() for arg in ("-e", f"{k}={v}")
        ]
        self.container = _docker(
            "run",
            "-d",
            "--pull=never",
            *env_args,
            "-p",
            f"127.0.0.1:{self.port}:{self.spec['port']}",
            self.spec["image"],
        ).stdout.strip()

    def connect(self, database="app"):
        """A driver connection, for the test's own checks."""
        if self.engine == "postgres":
            connection = self.driver.connect(
                host="127.0.0.1",
                port=self.port,
                user=self.spec["user"],
                password="secret",
                dbname=database,
            )
            connection.autocommit = True
            return connection
        return self.driver.connect(
            host="127.0.0.1",
            port=self.port,
            user=self.spec["user"],
            password="secret",
            database=database,
            autocommit=True,
        )

    def wait_ready(self, timeout=180):
        """Block until the `app` database accepts a query."""
        deadline = time.monotonic() + timeout
        while True:
            try:
                connection = self.connect()
                connection.cursor().execute("SELECT 1")
                connection.close()
                return
            except Exception:  # pylint: disable=broad-exception-caught
                if time.monotonic() > deadline:
                    raise
                time.sleep(1)

    def query(self, sql, database="app"):
        """Rows of one statement run straight through the driver, if it has any."""
        connection = self.connect(database)
        try:
            cursor = connection.cursor()
            cursor.execute(sql)
            return list(cursor.fetchall()) if cursor.description else []
        finally:
            connection.close()

    def databases(self):
        """Names of every database on the server."""
        maintenance = "postgres" if self.engine == "postgres" else "app"
        return {row[0] for row in self.query(self.spec["list_databases"], maintenance)}

    def stop(self):
        """Stop the server, keeping its data."""
        _docker("stop", self.container)

    def start(self):
        """Start the stopped server again on the same port."""
        _docker("start", self.container)

    def remove(self):
        """Delete the container and its data."""
        _docker("rm", "-f", "-v", self.container, check=False)

    def pause(self):
        """Freeze the server: it still accepts TCP but never answers."""
        _docker("pause", self.container)

    def unpause(self):
        """Let a paused server answer again."""
        _docker("unpause", self.container, check=False)

    def model_source(self, database="app", password="secret", extra=""):
        """A model.py pointing smalls at this server; `extra` adds arguments."""
        cls = self.spec["peewee_class"]
        return (
            f"from peewee import {cls}\n\n"
            f"db = {cls}({database!r}, host='127.0.0.1', port={self.port}, "
            f"user={self.spec['user']!r}, password={password!r}{extra})\n"
        )


@pytest.fixture(name="server", params=sorted(ENGINES), scope="module")
def fixture_server(request):
    """A running server for each engine, skipped when it cannot be had."""
    spec = ENGINES[request.param]
    if SMALLS is None:
        pytest.skip("smalls is not installed in this environment")
    pytest.importorskip(spec["driver"])
    if not _docker_usable():
        pytest.skip("Docker is not available")
    if _docker("image", "inspect", spec["image"], check=False).returncode != 0:
        pytest.skip(f"{spec['image']} is not pulled (docker pull {spec['image']})")
    server = Server(request.param)
    try:
        server.wait_ready()
        yield server
    finally:
        server.remove()


@pytest.fixture(name="run_smalls")
def fixture_run_smalls():
    """Run the installed `smalls` with a clean environment plus `env`."""

    def run(folder, *args, env=None, background=False, timeout=180):
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("SMALLS_")}
        clean_env.pop("PYTHONPATH", None)
        clean_env["PYTHONIOENCODING"] = "utf-8"
        clean_env.update(env or {})
        if background:
            return subprocess.Popen(  # pylint: disable=consider-using-with
                [SMALLS, *args],
                cwd=folder,
                env=clean_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding="utf-8",
            )
        return subprocess.run(
            [SMALLS, *args],
            cwd=folder,
            env=clean_env,
            capture_output=True,
            encoding="utf-8",
            check=False,
            timeout=timeout,
        )

    return run
