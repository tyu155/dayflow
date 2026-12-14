"""Copy a local Dayflow SQLite database into an empty PostgreSQL database.

Run from the backend directory:
  python migrate_sqlite_to_postgres.py "postgresql+psycopg://..."

The SQLite file is read-only and is never modified. The destination must be empty.
"""
from __future__ import annotations

import sys
from sqlalchemy import MetaData, create_engine, select, func, text
from app.models import Base

SOURCE_URL = "sqlite:///./dayflow.db"
TABLE_ORDER = ("tasks", "schedule_blocks", "time_entries")


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit('Usage: python migrate_sqlite_to_postgres.py "postgresql+psycopg://..."')
    target_url = sys.argv[1]
    if not target_url.startswith("postgresql+psycopg://"):
        raise SystemExit("Target URL must start with postgresql+psycopg://")

    source = create_engine(SOURCE_URL)
    target = create_engine(target_url, pool_pre_ping=True)
    source_meta = MetaData()
    source_meta.reflect(bind=source)
    Base.metadata.create_all(bind=target)

    missing = [name for name in TABLE_ORDER if name not in source_meta.tables]
    if missing:
        raise SystemExit(f"SQLite database is missing tables: {', '.join(missing)}")

    with target.begin() as conn:
        for name in TABLE_ORDER:
            count = conn.execute(select(func.count()).select_from(Base.metadata.tables[name])).scalar_one()
            if count:
                raise SystemExit(f"Destination table {name} is not empty. Refusing to overwrite data.")

        with source.connect() as src:
            task_table = source_meta.tables["tasks"]
            task_rows = [dict(row) for row in src.execute(select(task_table)).mappings()]

            # Insert parents before children so PostgreSQL foreign keys remain valid.
            by_id = {row["id"]: row for row in task_rows}
            def depth(row: dict) -> int:
                value, seen, level = row.get("parent_id"), set(), 0
                while value is not None:
                    if value in seen or value not in by_id:
                        raise ValueError(f"Invalid parent chain for task {row['id']}")
                    seen.add(value)
                    level += 1
                    value = by_id[value].get("parent_id")
                return level
            task_rows.sort(key=depth)

            for name in TABLE_ORDER:
                target_table = Base.metadata.tables[name]
                source_table = source_meta.tables[name]
                if name == "tasks":
                    rows = task_rows
                else:
                    rows = [dict(row) for row in src.execute(select(source_table)).mappings()]
                allowed = set(target_table.columns.keys())
                cleaned = [{key: value for key, value in row.items() if key in allowed} for row in rows]
                if cleaned:
                    conn.execute(target_table.insert(), cleaned)
                print(f"Copied {len(cleaned)} rows: {name}")

        for name in TABLE_ORDER:
            conn.execute(text(
                "SELECT setval(pg_get_serial_sequence(:table_name, 'id'), "
                "GREATEST(COALESCE((SELECT MAX(id) FROM " + name + "), 1), 1), "
                "EXISTS(SELECT 1 FROM " + name + "))"
            ), {"table_name": name})

    source.dispose()
    target.dispose()
    print("Migration complete. The original SQLite database was not changed.")


if __name__ == "__main__":
    main()
