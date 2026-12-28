"""Offline dry-run migration. Accept only a consistent SQLite snapshot and empty target."""

import argparse
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import psycopg
from psycopg import sql


def digest(rows):
    # JSON arrays preserve boundaries, NULLs, numeric types and duplicate rows.
    return sorted(
        hashlib.sha256(
            json.dumps(
                [{"bytes": x.hex()} if isinstance(x, bytes) else x for x in row],
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
            ).encode()
        ).digest()
        for row in rows
    )


def migrate(path, target, verify=False):
    if not path.is_file() or any(
        Path(str(path) + suffix).exists() for suffix in ("-wal", "-shm", "-journal")
    ):
        raise ValueError("Supply an offline, self-contained SQLite backup")
    with (
        closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro&immutable=1", uri=True)
        ) as source,
        target.transaction(),
    ):
        source.execute("begin")
        if (
            source.execute("pragma integrity_check").fetchall() != [("ok",)]
            or source.execute("pragma foreign_key_check").fetchall()
            or source.execute("pragma user_version").fetchone() != (2,)
            or source.execute("select mode from processor_identity").fetchall()
            != [("dry-run",)]
        ):
            raise ValueError("Source integrity, version or mode mismatch")
        target.execute("set transaction isolation level repeatable read")
        if not verify:
            if target.execute(
                "select 1 from information_schema.tables where table_schema=current_schema() limit 1"
            ).fetchone():
                raise ValueError("Target schema must be empty")
            target.execute(Path(__file__).with_name("postgres.sql").read_text())
        if target.execute("select version from tally_schema").fetchall() != [(1,)]:
            raise ValueError("Target version mismatch")
        tables = {
            r[0]
            for r in source.execute(
                "select name from sqlite_schema where type='table' and name not like 'sqlite_%'"
            )
        }
        columns = {}
        identities = {}
        for (
            table,
            name,
            identity,
        ) in target.execute("""select table_name,column_name,is_identity from information_schema.columns
            where table_schema=current_schema() and table_name!='tally_schema' order by table_name,ordinal_position"""):
            columns.setdefault(table, []).append(name)
            if identity == "YES":
                identities[table] = name
        if tables - {"link_epoch"} != set(columns) - {"link_epoch"}:
            raise ValueError("Table inventory mismatch")
        counts = {}
        parents = ["mail", "item", "pattern", "statement_alias"]
        for table in parents + sorted(set(columns) - set(parents)):
            names = columns[table]
            fields = sql.SQL(",").join(map(sql.Identifier, names))
            relation = sql.Identifier(table)
            rows = []
            if table in tables:
                src = {r[1] for r in source.execute(f'pragma table_info("{table}")')}
                if src != set(names) - {"rowid"}:
                    raise ValueError(f"Column mismatch in {table}")
                rows = source.execute(
                    sql.SQL("select {} from {}")
                    .format(fields, relation)
                    .as_string(target)
                ).fetchall()
            if not verify and rows:
                with target.cursor().copy(
                    sql.SQL("copy {} ({}) from stdin").format(relation, fields)
                ) as copy:
                    for row in rows:
                        copy.write_row(row)
                if table in identities:
                    key = identities[table]
                    high = max(row[names.index(key)] for row in rows)
                    target.execute(
                        "select setval(pg_get_serial_sequence(%s,%s),%s,true)",
                        (table, key, max(1, high)),
                    )
            copied = target.execute(
                sql.SQL("select {} from {}").format(fields, relation)
            ).fetchall()
            if digest(copied) != digest(rows):
                raise ValueError(f"Row verification failed for {table}")
            counts[table] = len(rows)
        return {"tables": len(counts), "rows": sum(counts.values()), "verified": True}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    try:
        with psycopg.connect(os.environ["TALLY_MIGRATION_URL"], autocommit=True) as db:
            result = migrate(args.snapshot, db, args.verify)
        print(json.dumps(result))
    except Exception as error:
        print(json.dumps({"event": "migration_failed", "error": type(error).__name__}))
        raise SystemExit(1) from None
