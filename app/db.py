"""Each request uses one SQLite connection and one consistent snapshot."""
import sqlite3
from contextlib import closing, contextmanager

from . import config


def connect():
    con = sqlite3.connect(config.DB, timeout=10, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def transaction(write=False):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield con


def init_db(reset=False):
    config.DB.parent.mkdir(parents=True, exist_ok=True)
    if reset:
        for suffix in ("", "-wal", "-shm"):
            config.DB.with_name(config.DB.name + suffix).unlink(missing_ok=True)
    with closing(connect()) as con:
        # 防止切换配置后误把本地带固定口令的种子库挂到公网。
        mode_id = 0x4E414901 if config.DEMO else 0x4E414902
        current = con.execute("PRAGMA application_id").fetchone()[0]
        if current != mode_id:
            if current or con.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
                raise RuntimeError("数据库不属于当前运行模式，请为 NAIL_DB 设置独立路径")
            con.execute(f"PRAGMA application_id={mode_id}")
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript((config.ROOT / "schema.sql").read_text(encoding="utf-8"))


def all_rows(sql, params=()):
    with transaction() as con:
        return con.execute(sql, params).fetchall()


def close_write_connection():
    """Compatibility with callers expecting a persistent writer. Connections are scoped."""
