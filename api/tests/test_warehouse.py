"""The warehouse is built once per process, also on a cold API with requests at the same time (L's bug,
plan v4 demo risk): before, 2 threads could both build a DuckDBWarehouse, and the second one failed on
`SET lock_configuration` -> GET /api/auction/state gave 500."""
import threading
import time

from app.data import warehouse as wh
from tests.warehouse_fixture import needs_warehouse

THREADS = 8


def _all_at_once(fn, n=THREADS):
    gate = threading.Barrier(n)
    got, errors = [], []

    def run():
        gate.wait()
        try:
            got.append(fn())
        except Exception as error:  # noqa: BLE001 - the test reports any error
            errors.append(error)

    threads = [threading.Thread(target=run) for _ in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    return got, errors


def test_once_builds_one_object_for_8_threads_at_the_same_time():
    calls = []

    def slow_build():
        calls.append(1)
        time.sleep(0.05)  # a cold DuckDB open takes time; all 8 threads arrive in it
        return object()

    get = wh._once(slow_build)
    got, errors = _all_at_once(get)
    assert errors == [] and len(calls) == 1
    assert len(got) == THREADS and len({id(g) for g in got}) == 1
    assert get.cache_info().currsize == 1
    get.cache_clear()
    assert get.cache_info().currsize == 0 and get() is not got[0] and len(calls) == 2


@needs_warehouse
def test_cold_ask_and_page_warehouse_from_8_threads_give_one_object_and_no_error():
    wh.page_warehouse.cache_clear()
    wh.ask_warehouse.cache_clear()
    got, errors = _all_at_once(lambda: (wh.page_warehouse(), wh.ask_warehouse()))
    assert errors == []
    objects = {id(o) for pair in got for o in pair}
    assert len(objects) == 1  # DuckDB: one read-only file serves pages and Ask
    assert wh.ask_warehouse().query("SELECT 7 / 2 AS x").scalar() == 3  # integer_division is on


@needs_warehouse
def test_a_second_duckdb_open_in_the_same_process_does_not_raise_and_stays_locked():
    first = wh.ask_warehouse()
    second = wh.DuckDBWarehouse(wh.duckdb_path())  # same file -> DuckDB gives the same, already locked instance
    try:
        assert second.query("SELECT 7 / 2 AS x").scalar() == 3
        assert second.query("SELECT current_setting('lock_configuration') AS x").scalar() is True
        assert first.query("SELECT 1 AS x").scalar() == 1
    finally:
        second.close()
    assert first.query("SELECT 1 AS x").scalar() == 1  # closing the second connection leaves the first open
