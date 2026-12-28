"""PostgreSQL store. SQL is shared with the legacy SQLite reader where possible."""

from contextlib import closing
from pathlib import Path

from psycopg_pool import ConnectionPool

from .store import Store


class Row(tuple):
    def __new__(cls, values, names):
        row = super().__new__(cls, values)
        row.names = names
        return row

    def __getitem__(self, key):
        return super().__getitem__(
            self.names.index(key) if isinstance(key, str) else key
        )

    def keys(self):
        return self.names


def row_factory(cursor):
    names = tuple(d.name for d in (cursor.description or ()))
    return lambda values: Row(values, names)


def bind(statement):
    # Static SQL uses positional parameters outside single-quoted literals.
    return "'".join(
        part if i % 2 else part.replace("?", "%s")
        for i, part in enumerate(statement.replace("%", "%%").split("'"))
    )


class Connection:
    def __init__(self, pool):
        self.pool = pool
        self.raw = pool.getconn()

    def execute(self, statement, args=()):
        if statement.lower() == "begin immediate":
            # Serialize multi-step decisions before reading their current state.
            return self.raw.execute("select pg_advisory_xact_lock(742153)")
        return self.raw.execute(
            bind(statement), tuple(int(x) if type(x) is bool else x for x in args)
        )

    def executemany(self, statement, items):
        with self.raw.cursor() as cursor:
            cursor.executemany(bind(statement), items)

    def __enter__(self):
        return self

    def __exit__(self, typ, value, tb):
        if typ is None:
            self.raw.commit()
        else:
            self.raw.rollback()

    def close(self):
        try:
            self.raw.rollback()
        finally:
            self.pool.putconn(self.raw)


class Postgres(Store):
    def __init__(self, dsn, mode):
        from .config import Limits

        self.mode = mode
        self.limits = Limits()
        self.pool = ConnectionPool(
            dsn,
            open=True,
            min_size=1,
            max_size=16,
            timeout=6,
            kwargs=dict(
                row_factory=row_factory, connect_timeout=5, application_name="tally"
            ),
            check=ConnectionPool.check_connection,
        )
        try:
            with closing(self.connect()) as db:
                if db.execute(
                    "select mode from processor_identity where singleton=1"
                ).fetchone() != (mode,):
                    raise ValueError("Wrong processor mode")
                if db.execute("select version from tally_schema").fetchall() != [(1,)]:
                    raise ValueError("Unknown schema")
        except Exception:
            self.close()
            raise

    def check_storage(self):
        return bool(
            self.run(
                "select 1 from processor_identity where singleton=1 and mode=? and not pg_is_in_recovery()",
                (self.mode,),
            )
        )

    def init_web(self, schema):
        self.run("select 1 from tally_session limit 0")

    def connect(self):
        return Connection(self.pool)

    def close(self):
        self.pool.close()


def open_store(env, mode):
    if env.get("DB_ENGINE", "sqlite") == "postgres":
        if not env.get("TALLY_DATABASE_URL"):
            raise ValueError("PostgreSQL configuration missing")
        return Postgres(env["TALLY_DATABASE_URL"], mode)
    if env.get("DB_ENGINE", "sqlite") != "sqlite" or env.get("TALLY_DATABASE_URL"):
        raise ValueError("Explicit database engine required")
    return Store(Path(env.get("DATA_DIR", "/data")) / (mode + ".sqlite"), mode)
