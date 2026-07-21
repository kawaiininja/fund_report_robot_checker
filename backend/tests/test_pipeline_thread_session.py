from unittest.mock import MagicMock

from app.core.db_thread import run_with_thread_db


def test_run_with_thread_db_closes_session(monkeypatch):
    sess = MagicMock()
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: sess)

    def fn(db, x):
        assert db is sess
        return x + 1

    assert run_with_thread_db(fn, 1) == 2
    sess.close.assert_called_once()


def test_run_with_thread_db_closes_on_exception(monkeypatch):
    sess = MagicMock()
    monkeypatch.setattr("app.core.database.SessionLocal", lambda: sess)

    def fn(db):
        raise ValueError("boom")

    try:
        run_with_thread_db(fn)
    except ValueError:
        pass
    else:
        raise AssertionError("expected ValueError")
    sess.close.assert_called_once()
