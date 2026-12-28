"""Opt in with a disposable PostgreSQL database. Never point at production."""

import os
from uuid import uuid4

import psycopg
import pytest
from test_processor import TX, build

from budget.pg_migrate import migrate
from budget.postgres import Postgres
from budget.tally import SCHEMA


@pytest.fixture
def pg():
    dsn = os.getenv("TALLY_TEST_DSN")
    if not dsn:
        pytest.skip("TALLY_TEST_DSN not configured")
    schema = "test_" + uuid4().hex
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute("create schema " + schema)
        try:
            db.execute("set search_path=" + schema)
            yield (
                db,
                psycopg.conninfo.make_conninfo(dsn, options="-c search_path=" + schema),
            )
        finally:
            db.execute("drop schema " + schema + " cascade")


def test_roundtrip(pg, tmp_path):
    db, dsn = pg
    s = build(tmp_path, False, [dict(TX, requires_review=True)])
    s.store.init_web(SCHEMA)
    s.store.run("create table link_epoch(legacy integer)")
    s.store.run("insert into link_epoch values(1)")
    s.store.run("insert into trace(stamp,entry) values(?,?)", (1.375, "café\n\\test"))
    s.store.run("insert into trace(stamp,entry) values(?,?)", (1.375, "café\n\\test"))
    s.store.run(
        "insert into statement_file values(?,?,?)", ("account", bytes(range(32)), 1.5)
    )
    stats = migrate(s.store.path, db)
    assert stats["tables"] == 55 and stats == migrate(s.store.path, db, True)
    with pytest.raises(ValueError, match="empty"):
        migrate(s.store.path, db)
    with pytest.raises(ValueError, match="mode"):
        Postgres(dsn, "live")
    p = Postgres(dsn, "dry-run")
    try:
        assert p.check_storage() and p.pending(1)
        assert p.run("select * from notice") == s.store.run("select * from notice")
        assert (
            p.run("insert into audit(item,event) values(1,'test') returning id")[0][
                "id"
            ]
            > s.store.run("select max(id) n from audit")[0]["n"]
        )
        with pytest.raises(ValueError, match="audit"):
            migrate(s.store.path, db, True)
    finally:
        p.close()


def test_reject_incomplete_schema(pg, tmp_path):
    db, _ = pg
    s = build(tmp_path)
    s.store.init_web(SCHEMA)
    s.store.run("create table unexpected(x text)")
    with pytest.raises(ValueError, match="inventory"):
        migrate(s.store.path, db)
    assert not db.execute(
        "select table_name from information_schema.tables where table_schema=current_schema()"
    ).fetchall()
