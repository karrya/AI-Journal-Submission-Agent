"""Run the database-backed manuscript import/generation worker."""

import os
import signal
import socket
from threading import Event

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import create_mysql_engine
from app.workers.manuscript_worker import ManuscriptWorker


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def main() -> None:
    settings = get_settings()
    engine = create_mysql_engine(settings.database_url)
    stop = Event()

    def request_stop(signum, frame) -> None:
        stop.set()

    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGTERM, request_stop)
    worker_id = os.environ.get("MANUSCRIPT_WORKER_ID", default_worker_id())
    try:
        while not stop.is_set():
            with Session(engine, expire_on_commit=False) as db:
                worked = ManuscriptWorker(db, worker_id=worker_id).claim_next()
            if not worked:
                stop.wait(settings.manuscript_poll_interval)
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
