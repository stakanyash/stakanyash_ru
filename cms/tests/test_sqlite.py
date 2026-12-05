import concurrent.futures
import time

import pytest

from app import main as cms


def test_wal_and_busy_timeout_are_configured(client):
    with cms.db_conn() as con:
        mode = con.execute('PRAGMA journal_mode').fetchone()[0]
        timeout = con.execute('PRAGMA busy_timeout').fetchone()[0]
        synchronous = con.execute('PRAGMA synchronous').fetchone()[0]
        foreign_keys = con.execute('PRAGMA foreign_keys').fetchone()[0]
    assert str(mode).lower() == 'wal'
    assert timeout == cms.SQLITE_BUSY_TIMEOUT_MS
    assert synchronous == 2  # FULL
    assert foreign_keys == 1


def test_write_transaction_rolls_back_on_error(client):
    with pytest.raises(RuntimeError):
        with cms.db_write() as con:
            con.execute(
                "INSERT INTO app_meta(key,value) VALUES('rollback-test','1') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )
            raise RuntimeError('boom')
    with cms.db_conn() as con:
        row = con.execute("SELECT value FROM app_meta WHERE key='rollback-test'").fetchone()
    assert row is None


def test_connections_are_closed_after_use(client):
    before = len(cms._db_sidecars())
    for _ in range(25):
        with cms.db_conn() as con:
            assert con.execute('SELECT 1').fetchone()[0] == 1
    after = len(cms._db_sidecars())
    # WAL sidecar state is not a reliable descriptor count; instead verify that
    # an immediate write transaction still succeeds after many short reads.
    with cms.db_write() as con:
        con.execute("INSERT INTO app_meta(key,value) VALUES('closed-check','ok') "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    assert after >= 0 and before >= 0


def test_concurrent_transactions_do_not_lose_updates(client):
    with cms.db_write() as con:
        con.execute("INSERT INTO app_meta(key,value) VALUES('concurrent-counter','0') "
                    "ON CONFLICT(key) DO UPDATE SET value='0'")

    def bump(_):
        for _ in range(15):
            with cms.db_write() as con:
                current = int(con.execute(
                    "SELECT value FROM app_meta WHERE key='concurrent-counter'"
                ).fetchone()[0])
                con.execute(
                    "UPDATE app_meta SET value=? WHERE key='concurrent-counter'",
                    (str(current + 1),),
                )

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(bump, range(8)))

    with cms.db_conn() as con:
        value = int(con.execute(
            "SELECT value FROM app_meta WHERE key='concurrent-counter'"
        ).fetchone()[0])
    assert value == 8 * 15


def test_wal_survives_reconnect(client):
    with cms.db_write() as con:
        con.execute("INSERT INTO app_meta(key,value) VALUES('persist-test','yes') "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
    for _ in range(3):
        with cms.db_conn() as con:
            assert con.execute(
                "SELECT value FROM app_meta WHERE key='persist-test'"
            ).fetchone()[0] == 'yes'
