"""Restore persona_folders and personas into AstrBot's data_v4.db while AstrBot is stopped."""
from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path


def main() -> int:
    deploy_dir = Path(__file__).resolve().parent
    root = deploy_dir / "runtime" / "astrbot"
    db = root / "data_v4.db"
    if not db.is_file():
        raise SystemExit("Start AstrBot once to initialize its database, then stop it")

    personas_file = root / "personas.json"
    if not personas_file.is_file():
        personas_file = deploy_dir.parent / "config-templates" / "astrbot" / "personas.json"
    src = json.loads(personas_file.read_text(encoding="utf-8"))

    backup = db.with_name("data_v4.db.before-personas-" + datetime.datetime.now().strftime("%Y%m%d%H%M%S"))
    with sqlite3.connect(db) as c:
        with sqlite3.connect(backup) as b:
            c.backup(b)
        for table in ["persona_folders", "personas"]:
            cols = {r[1] for r in c.execute(f'pragma table_info("{table}")')}
            if not cols:
                raise RuntimeError(f"Missing table: {table}")
            for row in src.get(table, []):
                row = {k: v for k, v in row.items() if k in cols and k != "id"}
                stable = "persona_id" if table == "personas" else "folder_id"
                existing = c.execute(f"SELECT id FROM {table} WHERE {stable}=?", (row[stable],)).fetchone()
                names = list(row)
                if existing:
                    c.execute(
                        f"UPDATE {table} SET " + ",".join(f'"{k}"=?' for k in names) + " WHERE id=?",
                        (*row.values(), existing[0]),
                    )
                else:
                    c.execute(
                        f"INSERT INTO {table} ("
                        + ",".join(f'"{k}"' for k in names)
                        + ") VALUES ("
                        + ",".join("?" for _ in names)
                        + ")",
                        list(row.values()),
                    )
    print("Personas restored; chat history was not imported.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
