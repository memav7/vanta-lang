"""Bounded process-wide CPU scheduler for AST guest batches.

Workers receive a cooperative cancellation Event. Guest code cannot submit
nested batches. Admission rejects rather than indefinitely queueing jobs.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock

MAX_BATCH = 32
MAX_OUTSTANDING = 128
MAX_WORKERS = 4
_pool = ThreadPoolExecutor(max_workers=MAX_WORKERS, thread_name_prefix="vanta-guest")
_lock = Lock()
_outstanding = 0


class AdmissionError(Exception):
    """The scheduler cannot admit this batch atomically."""


def _reserve(n):
    global _outstanding
    with _lock:
        if n > MAX_OUTSTANDING - _outstanding:
            raise AdmissionError("async scheduler capacity exceeded")
        _outstanding += n


def _release(n=1):
    global _outstanding
    with _lock:
        _outstanding -= n


class Batch:
    def __init__(self, items, worker):
        self.cancelled = Event()
        self.futures = []
        self.joined = False
        n = len(items)
        if n > MAX_BATCH:
            raise AdmissionError("async batch exceeds 32 jobs")
        _reserve(n)

        def call(item):
            if self.cancelled.is_set():
                raise AdmissionError("async task cancelled")
            try:
                return worker(item, self.cancelled)
            except BaseException:
                self.cancelled.set()
                raise

        try:
            for item in items:
                future = _pool.submit(call, item)
                self.futures.append(future)
                future.add_done_callback(lambda _: _release())
        except BaseException:
            _release(n - len(self.futures))
            self.cancel()
            raise

    def join(self):
        try:
            result = tuple(f.result() for f in self.futures)
            self.joined = True
            return result
        except BaseException:
            self.cancel()
            raise

    def cancel(self):
        if not self.joined:
            self.cancelled.set()
            # Leave admitted jobs in the queue until a worker actually
            # dequeues them. Cancelling a Python Future early would release
            # admission while its executor queue entry still exists.
            for f in self.futures:
                while not f.done():
                    try:
                        f.result()
                    except BaseException:
                        pass
            self.joined = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.cancel()
