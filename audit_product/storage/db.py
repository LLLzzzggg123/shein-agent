"""SQLite connection, transactions and versioned schema installation."""

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep


APPLICATION_ID = 0x4F325052
MIGRATIONS = ("001_initial.sql", "002_exports.sql", "003_workbench.sql", "004_batch_execution.sql")
LOCK_TIMEOUT = 5


@contextmanager
def open_database(path):
    """Open one autocommit connection per caller and close it on exit."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, isolation_level=None, timeout=LOCK_TIMEOUT)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        yield connection
    finally:
        connection.close()


@contextmanager
def write_transaction(connection):
    """Serialize short writes without a deferred read-to-write upgrade."""
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.commit()
    except BaseException:
        connection.rollback()
        raise


def _apply_sql(connection, script):
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""
    if statement.strip():
        raise ValueError("Incomplete SQL migration")


def _enable_wal(connection):
    # Changing journal mode can return SQLITE_BUSY immediately during concurrent startup.
    deadline = monotonic() + LOCK_TIMEOUT
    while True:
        try:
            mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
            if mode != "wal":
                mode = connection.execute("PRAGMA journal_mode = WAL").fetchone()[0]
            if mode != "wal":
                raise RuntimeError("Could not enable SQLite WAL mode")
            return
        except sqlite3.OperationalError as error:
            code = error.sqlite_errorcode & 0xFF
            if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or monotonic() >= deadline:
                raise
            sleep(0.02)


def initialize_schema(connection):
    """Apply all pending migrations and enable persistent WAL mode."""
    directory = Path(__file__).parent
    # Read files before entering the write transaction.
    scripts = [(directory / name).read_text(encoding="utf-8") for name in MIGRATIONS]
    with write_transaction(connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        application = connection.execute("PRAGMA application_id").fetchone()[0]
        if version > len(scripts):
            raise ValueError(f"Unsupported product schema version {version}")
        if application != APPLICATION_ID:
            if application or version or connection.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
                raise ValueError("Database belongs to another application")
            connection.execute(f"PRAGMA application_id = {APPLICATION_ID}")
        for next_version in range(version + 1, len(scripts) + 1):
            _apply_sql(connection, scripts[next_version - 1])
            connection.execute(f"PRAGMA user_version = {next_version}")
    # SQLite applies a journal mode change outside a transaction.
    _enable_wal(connection)
    return len(scripts)
