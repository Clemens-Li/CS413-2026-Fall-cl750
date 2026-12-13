"""SQLite backup, restore, and integrity commands."""

from __future__ import annotations

from contextlib import closing
import argparse
import sqlite3
from pathlib import Path


class RestoreError(RuntimeError):
    """The input is unsuitable for library recovery."""


def open_source(path: str) -> sqlite3.Connection:
    connection = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


def validate(connection: sqlite3.Connection) -> None:
    if connection.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RestoreError("SQLite integrity check failed.")
    if connection.execute("PRAGMA foreign_key_check").fetchone():
        raise RestoreError("Database contains invalid foreign keys.")
    for table in ("accounts", "sessions", "programs", "collections", "cases",
                  "pagination_snapshots", "pagination_cursors"):
        if not connection.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
            raise RestoreError(f"Missing library table {table}.")


def copy_library(source_path: str, destination: str) -> None:
    source_file, output_file = Path(source_path), Path(destination)
    if source_file.resolve() == output_file.resolve() or (
        source_file.exists() and output_file.exists() and source_file.samefile(output_file)
    ):
        raise RestoreError("Choose distinct source and destination files.")
    with closing(open_source(source_path)) as source, closing(sqlite3.connect(":memory:")) as snapshot:
        snapshot.execute("PRAGMA foreign_keys=ON")
        source.backup(snapshot)
        validate(snapshot)
        snapshot.execute("PRAGMA secure_delete=ON")
        with snapshot:
            snapshot.execute("DELETE FROM sessions")
            snapshot.execute("DELETE FROM pagination_snapshots")
        snapshot.execute("VACUUM")
        validate(snapshot)
        output_file.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(output_file)) as target:
            target.execute("PRAGMA foreign_keys=ON")
            snapshot.backup(target)
            validate(target)


def backup(live: str, destination: str) -> None:
    copy_library(live, destination)


def restore(backup_file: str, live: str) -> None:
    copy_library(backup_file, live)


def integrity(database: str) -> list[str]:
    try:
        with closing(open_source(database)) as connection:
            validate(connection)
        return ["ok"]
    except (sqlite3.Error, RestoreError) as exc:
        return [str(exc)]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["backup", "restore", "integrity"])
    parser.add_argument("database")
    parser.add_argument("destination", nargs="?")
    arguments = parser.parse_args()
    if arguments.command == "backup":
        if not arguments.destination:
            parser.error("backup requires DATABASE DESTINATION")
        backup(arguments.database, arguments.destination)
        print(f"Backed up {arguments.database} to {arguments.destination}")
    elif arguments.command == "restore":
        if not arguments.destination:
            parser.error("restore requires BACKUP_FILE LIVE_DATABASE")
        try:
            restore(arguments.database, arguments.destination)
        except RestoreError as exc:
            parser.exit(1, f"{exc}\n")
        print(f"Restored {arguments.database} to {arguments.destination}")
    else:
        report = integrity(arguments.database)
        print("\n".join(report))
        if report != ["ok"]:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
