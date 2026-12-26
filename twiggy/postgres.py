"""PostgreSQL storage for a single Twiggy service, including pooled Neon URLs."""
from contextlib import contextmanager

from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


def connection_options(url):
    # Parse here so an invalid URL cannot leak into a connection error log.
    try:
        options = conninfo_to_dict(url)
    except Exception:
        raise ValueError("Invalid DATABASE_URL. Use the PostgreSQL connection URI.") from None
    host = options.get("host", "")
    if not host or not options.get("dbname"):
        raise ValueError("DATABASE_URL needs a hostname and database name.")
    if host not in {"127.0.0.1", "localhost", "::1"}:
        if options.get("sslmode") not in {"require", "verify-ca", "verify-full"}:
            raise ValueError("Remote DATABASE_URL requires TLS. Keep sslmode=require or stronger.")
    return options


def open_pool(url):
    options = connection_options(url)
    options.update(connect_timeout=10, prepare_threshold=None, row_factory=dict_row)
    pool = ConnectionPool(
        kwargs=options, min_size=0, max_size=5, max_idle=90, timeout=20,
        check=ConnectionPool.check_connection, open=False,
    )
    pool.open()
    return pool


class Session:
    """Adapt the project's static qmark SQL templates. Values stay parameterized."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, template, values=()):
        return self.conn.execute(template.replace("?", "%s"), values)


@contextmanager
def transaction(pool, write):
    with pool.connection() as conn:
        with conn.transaction():
            if write:
                # Match BEGIN IMMEDIATE. Take the lock before reading any cart or approval.
                # It releases on commit or rollback, even through a transaction pooler.
                conn.execute("SELECT pg_advisory_xact_lock(842170121)")
            else:
                conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            conn.execute("SET LOCAL search_path = twiggy")
            yield Session(conn)
