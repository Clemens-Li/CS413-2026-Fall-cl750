"""SQLite backup, restore, and integrity commands."""

from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path


def backup(live: str, destination: str) -> None:
    destination_path = Path(destination)
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(live)
    target = sqlite3.connect(destination_path)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def restore(backup_file: str, live: str) -> None:
    source = sqlite3.connect(backup_file)
    target = sqlite3.connect(live)
    try:
        source.backup(target)
    finally:
        target.close()
        source.close()


def integrity(database: str) -> list[str]:
    connection = sqlite3.connect(database)
    try:
        return [row[0] for row in connection.execute("PRAGMA integrity_check").fetchall()]
    finally:
        connection.close()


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
        restore(arguments.database, arguments.destination)
        print(f"Restored {arguments.database} to {arguments.destination}")
    else:
        print("\n".join(integrity(arguments.database)))


if __name__ == "__main__":
    main()
