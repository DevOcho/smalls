# smalls

Smalls is a small command line tool that runs numbered database migrations
for [Peewee](https://docs.peewee-orm.com/) projects: create, migrate, rollback,
status, init and seed, plus a `start` command for container startup.  It is a
thin process around Peewee's
[playhouse.migrate](https://docs.peewee-orm.com/en/latest/peewee/playhouse.html#migrate).

| I want to... | Go to |
|--------------|-------|
| Use smalls in my project | [Quick start](#quick-start) |
| See every setting and environment variable | [Configuration](#configuration) |
| Learn what each command does | [Commands](#commands) |
| Migrate from a container or Kubernetes init container | [Running at container startup](#running-at-container-startup) |
| Change smalls itself | [Working on smalls](#working-on-smalls) |

## Quick start

1. Add smalls to your project's `requirements.txt` and install it:

   ```text
   smalls @ git+https://github.com/DevOcho/smalls@v0.3.0
   ```

   ```bash
   pip install -r requirements.txt
   ```

   `@main` tracks the latest unreleased code.  For a one-off install, run
   `pip install "smalls @ git+https://github.com/DevOcho/smalls@v0.3.0"`.

   This installs click, rich and peewee.  The driver for your database (for
   example `psycopg2` for PostgreSQL or `pymysql` for MySQL) stays your own
   project's dependency.  A `requirements.txt` that uses `--hash` lines cannot
   install a git requirement (pip rejects VCS requirements in hash-checking
   mode), so those projects need a PyPI release.

2. Create a `config.ini` in the root folder of your project:

   ```ini
   [smalls]
   model=module.model
   object=db
   ```

   `model` is the import path of the module that holds your Peewee database
   object, and `object` is the name of that object.  Smalls does the equivalent
   of `from module.model import db`.

3. Create the migrations folder and your first migration:

   ```bash
   mkdir migrations
   smalls create "adding the password_reset_count field to users"
   ```

4. Edit the new file in `migrations/`, then run it:

   ```bash
   smalls migrate
   ```

Always run `smalls` from the root folder of your project.  It reads
`config.ini` and `migrations/` and imports your model relative to the current
folder, which it puts first on the import path.

### What your project needs

- A `config.ini` with `[smalls] model=...` (or the `SMALLS_MODEL` environment
  variable).
- A `migrations/` folder.
- Run `smalls` from the project root.

### Using a copied `smalls.py`

Copying `smalls.py` into your project is still supported.
`./smalls.py <command>` behaves the same, and then needs
`pip install peewee click rich`.  If you switch to the installed package, delete
the copy.

## Requirements

| Requirement | Version |
|-------------|---------|
| Python | 3.10 or newer |
| peewee | 3.17 or newer (3.x and 4.x) |
| click | 8.1 or newer (8.x) |
| rich | 13.0 or newer |
| Database driver | Whatever your Peewee database needs |

`requirements.txt` in this repository pins the versions smalls is developed
against; it is not needed to use smalls.

## Configuration

Every setting can come from an environment variable or from the `[smalls]`
section of `config.ini`.  The order is always:

1. Environment variable, if it is set and not empty
2. `config.ini`
3. The default

### Settings

| Environment variable | `config.ini` key | Default | Used by | What it is |
|----------------------|------------------|---------|---------|------------|
| `SMALLS_MODEL` | `model` | none, **required** | every command | Import path of the module with your database object |
| `SMALLS_OBJECT` | `object` | `db` | every command | Name of the Peewee database object in that module |
| `SMALLS_VERSION` | `smalls_version` | `0.0.0` | `magic`, `start`, and stamped on every migration | Version of the code being deployed, such as `1.9.4` |
| `SMALLS_INIT_SCRIPT` | `init_script` | `initdb.py` | `init`, `start --first-install` | Script that initializes the database |
| `SMALLS_SEED_SCRIPT` | `seed_script` | `seed.py` | `seed` | Script that loads seed data |
| `SMALLS_WAIT_TIMEOUT` | `wait_timeout` | `300` | `start` | Seconds `start` keeps retrying a database it cannot reach before it exits 1 |
| `SMALLS_POST_SCRIPTS` | `post_scripts` | none | `start` | Scripts to run after migrating, comma separated, in order.  Each must exit 0 |

### Environment-only variables

| Environment variable | Default | Used by | What it is |
|----------------------|---------|---------|------------|
| `SMALLS_CONFIG` | `config.ini` | every command | Path to the config file |
| `SMALLS_ALLOW_AUTO_ROLLBACK` | off | `magic`, `start` | Lets `magic` and `start` roll the schema back.  On with `1`, `true`, `yes` or `on` |
| `SMALLS_EXPECT_EXISTING` | off | every command except `start --first-install` | The database must already be set up: a missing `migration_history` table, or an empty one in `magic` and `migrate`, is an error instead of a fresh start.  `start --first-install` is the one explicit exception.  On with `1`, `true`, `yes` or `on` |

Only `model` is required.  If it is missing, every command stops with an error.
`--help` still works.

### Examples

A full `config.ini`:

```ini
[smalls]
model=app.database
object=db
smalls_version=1.9.4
init_script=scripts/initdb.py
seed_script=scripts/seed.py
```

Use a different config file for production:

```bash
SMALLS_CONFIG="/path/to/production.config.ini" smalls migrate
```

Run without any `config.ini`, for example in CI:

```bash
SMALLS_MODEL="app.database" SMALLS_OBJECT="db" smalls status
```

Let the deployed image version drive the migrations:

```bash
SMALLS_VERSION="1.9.4" smalls magic
```

## Commands

Run `smalls --help` to list them, and `smalls <command> --help` for
the details of one.

| Command | What it does |
|---------|--------------|
| `create "description"` | Creates the next numbered migration file |
| `migrate` | Runs every migration that has not been applied yet |
| `migrate -n 0002` | Runs only that migration |
| `status` | Shows the current migration and the ones still to run |
| `rollback 0001` | Rolls back every migration after that number |
| `magic` | Migrates or rolls back based on `SMALLS_VERSION` |
| `start` | Waits for the database, then does what `magic` does.  Refuses a missing or empty database |
| `start --first-install` | Sets up an empty database: runs your init script, then every migration |
| `init` | Runs your init script |
| `seed` | Runs your seed script |

### Create a new migration

```bash
smalls create "adding the password_reset_count field to users"
```

This creates a file in the migrations folder with a sequential, zero padded number.

```
=======================================
| Smalls - Peewee Database Manager 👍 |
=======================================

Running at: 2024-12-30 09:40:17.359825
Creating a new file
 -- Created: migrations/0001_adding_the_password_reset_count_field_to_users.py
```

The new file imports your database object, builds a `migrator` for it (smalls
picks the right one for PostgreSQL, MySQL or SQLite) and includes the Peewee
migrate examples in a comment at the top.  You fill in two functions:

```python3
from peewee import IntegerField


def migrate():
    """Migration code goes here"""
    pw_migrate(
        migrator.add_column("users", "reset_count", IntegerField(default=0)),
    )


def rollback():
    """Rollback code goes here"""
    pw_migrate(
        migrator.drop_column("users", "reset_count"),
    )
```

Note: we've excluded the boiler-plate includes that `smalls` adds automatically.

Keeping the change and its rollback in the same file also lets you manage data
in a production database in the same script.

### Run the migrations

```bash
smalls migrate
```

```
=======================================
| Smalls - Peewee Database Manager 👍 |
=======================================

Running at: 2024-12-30 16:15:35.944041
Running Migration: migrations/0001_adding_the_password_reset_count_field_to_users.py Successful

  Migrations are complete 🎉
```

Smalls continues from the highest numbered migration it has applied and runs
the next numbers in order.

To run a single migration, pass its 4 digit number:

```bash
smalls migrate -n 0002
```

### Rollback

Give `smalls rollback` the 4 digit number you want to roll back **to**.  It asks for
confirmation first, and answering no stops it.

```bash
smalls rollback 0123
```

The migration with the number you give is NOT rolled back.  To undo it you need
to go one lower.  To roll back everything, use `0000`:

```bash
smalls rollback 0000
```

You can think of it like this:

```text
0000 Initial database
0001 Your update
0002 Some future update
```

Rolling back to 0001 rolls back "to" your change but does not run its
`rollback()`.

### Magic

`magic` is meant for deploys.  It compares `SMALLS_VERSION` with the version
stamped on the last migration that ran, and decides what to do:

| `SMALLS_VERSION` compared to the database | What `magic` does |
|-------------------------------------------|-------------------|
| No migrations applied yet | Runs all migrations |
| Higher | Runs the pending migrations |
| Same | Runs any migration files that have not been applied yet |
| Lower | Stops with an error, unless `SMALLS_ALLOW_AUTO_ROLLBACK` is on |

Versions are compared as numbers, so `1.10.0` is higher than `1.9.0`.

With `SMALLS_ALLOW_AUTO_ROLLBACK` on and a lower version, `magic` rolls back to
the last migration stamped with that version.  It refuses if no migration
carries that version, or if `SMALLS_VERSION` was not set at all.

```bash
SMALLS_VERSION="1.8.0" SMALLS_ALLOW_AUTO_ROLLBACK="true" smalls magic
```

### Start

`start` is meant to run every time your application starts, for example in a
Kubernetes init container.  It is `magic` with the checks a deploy needs:

1. It connects to the database, retrying with a growing delay for up to
   `SMALLS_WAIT_TIMEOUT` seconds.  It exits 1 at once when it can tell that
   retrying will not help: the database does not exist, or the credentials are
   rejected.  For PostgreSQL and MySQL each connection attempt is itself cut off
   at the time left (`connect_timeout`), so a server that accepts connections
   but never answers cannot hold `start` past the timeout.  Other engines have
   no such setting here: the timeout is checked between attempts, so one
   hanging attempt can outlast it.  Once connected, queries and migrations run
   without a time limit, as in every other command.
2. It looks at the migration history and decides what to do:

   | Database | `smalls start` | `smalls start --first-install` |
   |----------|----------------|--------------------------------|
   | Cannot connect | Retries until `SMALLS_WAIT_TIMEOUT`, then exits 1 | Same |
   | Does not exist | Exits 1.  Create it through infrastructure | Exits 1 |
   | Has migration history | Same as `magic` | Same as `start` |
   | No history and nothing else | Exits 1: run the first-install job | Runs the init script, then every migration |
   | No history but holds data | Exits 1 | Exits 1: the data has no history |

   "Holds data" means any object other than `migration_history`:

   | Database | What counts |
   |----------|-------------|
   | PostgreSQL | Tables, views, materialized views, sequences and foreign tables in any schema except the system ones (`pg_catalog`, `information_schema`, `pg_toast*`, `pg_temp_*`).  Objects that belong to an extension do not count |
   | MySQL | Tables and views in the connected database |
   | SQLite | Tables, views, indexes and triggers, except SQLite's own `sqlite_*` objects |

   On PostgreSQL the history table is looked up through the connection's
   `search_path`, the same way the migrations see it, so a project that keeps
   its tables in a schema other than `public` works.

3. It runs each script in `SMALLS_POST_SCRIPTS`, in order.  A script that fails
   or does not exist stops `start` with that script's exit code (1 if missing).

How it tells that the database does not exist:

| Database | How |
|----------|-----|
| PostgreSQL | After a failed connection, it asks the `postgres` maintenance database whether yours is listed in `pg_database`.  Wrong password or unknown role exits at once |
| MySQL | Error 1049 (unknown database).  Errors 1045 and 1044 (access denied) exit at once |
| SQLite | The file does not exist.  Checked before connecting, because connecting would create it.  With `uri=True`, the path inside a `file:` URI is checked; an in-memory database or a URI naming another host is just opened |
| Anything else | It cannot tell, so it retries until the timeout |

`--first-install` is a command line flag only, with no environment variable, so
a shared config map or secret cannot turn it on.  In `--first-install` the init
script must exist.  `--first-install` works even with `SMALLS_EXPECT_EXISTING`
on: asking for a first install is the explicit exception to that setting.

### Initialize and seed a database

At DevOcho we use `initdb.py` and `seed.py` for database initialization and data
seeding.  Since every project is so different, smalls assumes those scripts know
what to do and just runs them with the same Python interpreter.

```bash
smalls init
smalls seed
```

If the script does not exist, smalls says so and does nothing.  If the script
fails, smalls exits with the same exit code.

## Running at container startup

Split the work three ways, so that no routine startup can create, empty or
replace a database:

| Who | Does what | How |
|-----|-----------|-----|
| Infrastructure (Terraform, your cloud console, a DBA) | Creates the database and its users | Outside smalls.  smalls never runs `CREATE` or `DROP` on a database or schema |
| A one-off first-install job | Builds the base schema in the new, empty database | `smalls start --first-install`, run by hand once |
| Every application start (init container) | Waits for the database and applies new migrations | `smalls start` |

An init container could look like this:

```yaml
initContainers:
  - name: migrate
    image: my-app:1.9.4
    command: ["smalls", "start"]
    env:
      - name: SMALLS_VERSION
        value: "1.9.4"
      - name: SMALLS_WAIT_TIMEOUT
        value: "300"
```

If the init container ever finds an empty database, for example because it
points at the wrong one, it exits 1 and the pod does not start.  Nothing is
created.

If you still call `magic` at startup, set `SMALLS_EXPECT_EXISTING=true` to get
the same refusal of an empty history.

## Safety rules

These hold in every environment:

- **A failed migration or rollback stops the run** with a non-zero exit code and
  is not recorded as applied.  Fix it and run again.
- **Duplicate numbers stop the run.**  Two files with the same 4 digit number
  usually come from merging two branches.  Renumber the one that has not been
  applied yet.
- **Gaps stop the run.**  If `0004` and `0006` exist but `0005` does not,
  smalls refuses to continue.
- **Skipped files are reported.**  If a file numbered below the last applied
  migration never ran, smalls lists it when it finishes.  Run it with
  `migrate -n`.
- **`magic` never rolls back on its own** unless `SMALLS_ALLOW_AUTO_ROLLBACK` is on.
  The same applies to `start`.
- **smalls never runs `CREATE` or `DROP` on a database or schema.**  For
  `start`, a missing database is an error, including a missing SQLite file.
  The other commands do not check: connecting to a SQLite file that does not
  exist creates it, as it always has, so use `start` where that matters.
- **`start` never sets up an empty database** unless `--first-install` is given,
  and `--first-install` never touches a database that already holds any table,
  view or sequence.
- **`SMALLS_EXPECT_EXISTING` makes an empty history an error** in `magic` and
  `migrate`, and stops every command from creating the `migration_history`
  table, except `start --first-install`, which is the explicit request to set
  up a new database.

## The migration history table

Smalls connects to your database when a command runs (`--help` does not).  On
the first run it creates a `migration_history` table to track what
it has applied.  `start` only creates it with `--first-install`.  With
`SMALLS_EXPECT_EXISTING` on, only `start --first-install` creates it.

```python3
class MigrationHistory(Model):
    """Database Migration History"""

    id = AutoField(primary_key=True)
    name = CharField(unique=True)
    migrated_at = DateTimeField(null=False, default=datetime.now)
    version = CharField(null=False, max_length=32)
```

### Upgrading from an older smalls

- `version` used to be an integer column.  Smalls does not alter an existing
  table, so change that column to a 32 character string yourself before running
  this version.
- `SMALLS_ENV` is no longer used.  Failed migrations are fatal everywhere.
- `magic` no longer rolls back by default.  Set `SMALLS_ALLOW_AUTO_ROLLBACK` if
  your deploys relied on that.
- New migration files use `SchemaMigrator.from_database()` instead of a fixed
  MySQL migrator.  Existing migration files keep working as they are.
- Smalls is now installed as a package.  Remove the copied `smalls.py` and call
  `smalls` instead of `./smalls.py`.
- 0.3.0 adds `start`.  If your containers run `magic` or `init` at startup,
  switch them to `smalls start` and move the first install to a one-off job
  (see [Running at container startup](#running-at-container-startup)).

## Working on smalls

All of the code is in `smalls.py`, shipped as a single-module package with a
`smalls` console script (`[project.scripts]` in `pyproject.toml`).

### Set up

You need [Poetry](https://python-poetry.org/) 2.x.

```bash
poetry install
poetry run pre-commit install
```

`poetry install` also installs smalls itself in editable mode, plus
`pre-commit`, `pylint`, `pytest` and the `psycopg2-binary` and `pymysql`
drivers used by the integration tests.

### Check your changes

```bash
poetry run pre-commit run --all-files
```

This runs black, isort, flake8 (max line length 110) and pylint, the same hooks
that run on every commit.

```bash
poetry run pytest
```

The tests run the installed `smalls` script against a throwaway SQLite project.
`tests/test_probe.py` checks, in process, how `start` reads PostgreSQL and MySQL
connection errors.  `tests/integration/` runs `start` against real PostgreSQL
and MySQL servers in Docker.  Those are skipped when Docker, the driver, or the
image is missing; the tests never pull images, so pull them first:

```bash
docker pull postgres:16-alpine
docker pull mysql:8.4
```

### Where things are in `smalls.py`

| Section | What is there |
|---------|---------------|
| Top of the file | Settings (`_get_setting`), the `MigrationHistory` model, `_load_database()` (imports your database object) and `connect_database()` (binds the model, called first by every command except `start`) |
| `@cli.command()` functions | One per command: `migrate`, `create`, `rollback`, `status`, `init`, `seed`, `magic`, `start` |
| `# Utilities` | The work behind the commands: `lets_migrate`, `run_migration`, `run_rollback`, `run_magic`, `magic_rollback`, directory validation, and `_wait_for_database` with the per-engine checks `start` uses |
| `create_migration_file` | The template written by `create` |
| `tests/test_cli.py` | Smoke tests that run the installed `smalls` script |

### Changing dependencies

`pyproject.toml` is the source of truth.  Runtime dependencies live in
`[project] dependencies`.  `poetry.lock` and `requirements.txt` are generated
from it, so do not edit them by hand.  After editing, run:

```bash
poetry lock
poetry export -f requirements.txt --output requirements.txt
```

`poetry export` needs the
[export plugin](https://github.com/python-poetry/poetry-plugin-export).

### Releasing

Bump `version` in `pyproject.toml` and tag the commit `vX.Y.Z`.  Optionally run
`poetry build` and `poetry publish`.

### Things to keep true

- Find "the last migration" with `latest_migration()`, never with an unordered
  query.
- Exit with a non-zero code on every failure, so deploy pipelines notice.
- Do not hardcode project paths or database types.  Add a setting instead, and
  document it in the [Configuration](#configuration) tables.
- Do nothing at import time that needs a config or a database; put it in
  `connect_database()`.
- Never run `CREATE` or `DROP` on a database or schema.  Checks on a database
  that cannot be reached only report; they never trigger an action.
