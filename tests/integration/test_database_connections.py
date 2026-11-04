"""The connections of a database stay bounded, whatever threads ask for them.

Qt calls Python from its own pool threads (jobs, image requests). A connection opened there
once leaked for every call, because a ``threading.local`` does not outlive the call.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QRunnable, QThreadPool

from mtee.persistence.database import Database

_CALLS = 200


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    created = Database(tmp_path / "connections.sqlite3")
    created.connection()  # the application migrates first: WAL is set before the workers start
    yield created
    created.close()


class _Query(QRunnable):
    def __init__(self, database: Database, done: threading.Semaphore) -> None:
        super().__init__()
        self._database = database
        self._done = done

    def run(self) -> None:
        try:
            first = self._database.connection()
            assert first is self._database.connection()
            first.execute("SELECT 1").fetchone()
        finally:
            self._done.release()


def test_qt_pool_calls_do_not_open_a_connection_each(database: Database) -> None:
    pool = QThreadPool()
    pool.setMaxThreadCount(4)
    done = threading.Semaphore(0)
    for _ in range(_CALLS):
        pool.start(_Query(database, done))
    for _ in range(_CALLS):
        assert done.acquire(timeout=30)
    assert pool.waitForDone(10_000)
    assert len(database._connections) <= 16


def test_a_thread_keeps_its_connection_between_calls(database: Database) -> None:
    seen: list[sqlite3.Connection] = []

    def work() -> None:
        seen.append(database.connection())
        seen.append(database.connection())

    thread = threading.Thread(target=work)
    thread.start()
    thread.join()
    assert seen[0] is seen[1]
    assert database.connection() is database.connection()
    assert database.connection() is not seen[0]


def test_many_short_lived_threads_stay_bounded(database: Database) -> None:
    for _ in range(60):
        thread = threading.Thread(target=database.connection)
        thread.start()
        thread.join()
    assert len(database._connections) <= 16


def test_a_connection_in_a_transaction_is_not_dropped(database: Database) -> None:
    with database.transaction() as connection:
        for _ in range(40):
            thread = threading.Thread(target=database.connection)
            thread.start()
            thread.join()
        assert database.connection() is connection
        assert connection.in_transaction


def test_close_closes_every_connection(database: Database) -> None:
    held = [database.connection()]
    thread = threading.Thread(target=lambda: held.append(database.connection()))
    thread.start()
    thread.join()
    database.close()
    assert not database._connections
    for connection in held:
        with pytest.raises(sqlite3.ProgrammingError):
            connection.execute("SELECT 1")
