"""Elect a single batch worker per SQLite database and recover abandoned claims."""

import fcntl
import logging
from threading import Event, Thread
from uuid import uuid4

from audit_product.storage import ProductStore, open_database


LOGGER = logging.getLogger(__name__)


class BatchExecutor:
    def __init__(self, service):
        self.service = service
        self.stop = Event()
        self.worker_id = uuid4().hex
        self.thread = Thread(target=self._loop, daemon=True, name="o2-batch-worker")

    def start(self):
        self.thread.start()
        return self

    def _loop(self):
        while not self.stop.is_set():
            try:
                self.drain()
            except Exception:
                LOGGER.exception("Batch worker will retry polling")
            self.stop.wait(0.25)

    def drain(self):
        # The kernel releases this lock even on SIGKILL. All batch claims are
        # acquired while holding it, so existing running claims are abandoned.
        service = self.service
        lock_path = service.db.with_suffix(service.db.suffix + ".batch-worker.lock")
        with lock_path.open("a+b") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            with open_database(service.db) as connection:
                store = ProductStore(connection)
                for pending_batch in store.execution_batches(pending=True):
                    batch_id = pending_batch["batch_id"]
                    for worker in store.running_workers(batch_id):
                        store.recover_batch(batch_id, dead_worker_id=worker["worker_id"])
                    batch = store.get_batch(batch_id)
                    if batch["execution_mode"] == "live" and service.runs.mode != "live":
                        continue
                    self._execute_batch(store, batch)

    def _execute_batch(self, store, batch):
        service = self.service
        error, members = None, {}
        try:
            members = service.read_members(batch, verify=True)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            error = exc
        for attempt in store.pending_attempts(batch["batch_id"]):
            if self.stop.is_set():
                break
            attempt_id = attempt["attempt_id"]
            token = store.claim_attempt(attempt_id, self.worker_id)
            if token is not None:
                service.execute(batch, attempt, token, members, input_error=error)
