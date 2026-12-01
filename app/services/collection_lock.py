"""Межпроцессная блокировка полного сбора для одной базы."""

from contextlib import contextmanager
from pathlib import Path

from filelock import FileLock, Timeout
from sqlalchemy import text
from sqlalchemy.orm import Session

LOCK_ID = 806702164


class CollectionInProgressError(RuntimeError):
    """Другой процесс уже выполняет сбор."""


@contextmanager
def database_collection_lock(db: Session):
    engine = db.get_bind()
    if engine.dialect.name == "postgresql":
        with engine.connect() as connection:
            acquired = connection.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": LOCK_ID})
            connection.commit()
            if not acquired:
                raise CollectionInProgressError("сбор уже выполняется")
            try:
                yield
            finally:
                try:
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_ID})
                    connection.commit()
                except Exception:
                    # Закрываем физическое соединение, чтобы оно не вернулось в пул с блокировкой.
                    connection.invalidate()
                    raise
    elif engine.dialect.name == "sqlite" and engine.url.database not in (None, "", ":memory:"):
        database_path = Path(engine.url.database).resolve()
        path = database_path.with_name(database_path.name + ".collection.lock")
        lock = FileLock(path)
        try:
            lock.acquire(timeout=0)
        except Timeout as exc:
            raise CollectionInProgressError("сбор уже выполняется") from exc
        try:
            yield
        finally:
            lock.release()
    else:
        yield
