"""Trusted host structured tasks, not guest callbacks or a hard preemption sandbox."""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_EXCEPTION
from dataclasses import dataclass
from threading import Event, Lock
from time import monotonic

class TaskCancelled(RuntimeError): pass
@dataclass(frozen=True,slots=True)
class TaskContext:
    request_id:str
    deadline:float
    _stop:Event
    def checkpoint(self):
        if self._stop.is_set() or monotonic()>=self.deadline:
            raise TaskCancelled("task scope cancelled or deadline exceeded")
    @property
    def cancelled(self):
        return self._stop.is_set() or monotonic()>=self.deadline

class TaskScope:
    """Bounded submissions, join-on-exit, sibling cancellation on error.

    Jobs are trusted Python callables accepting a context, must cooperate with
    checkpoint() and set bounded external I/O timeouts. A hung callable cannot
    be force-stopped by this thread executor. Not safe for arbitrary guest code.
    """
    def __init__(self,request_id:str,*,timeout:float,workers:int=4,max_tasks:int=32):
        if type(request_id) is not str or len(request_id)>128 or not request_id:
            raise ValueError("request ID policy")
        if type(workers) is not int or not 1<=workers<=8 or type(max_tasks) is not int or not 1<=max_tasks<=128 or type(timeout) not in (int,float) or not 0<timeout<=60:
            raise ValueError("task scope policy")
        self._event=Event()
        self.context=TaskContext(request_id,monotonic()+timeout,self._event)
        self._workers=workers;self._limit=max_tasks;self._futures=[]
        self._lock=Lock();self._pool=None;self._closed=False
    def __enter__(self):
        if self._pool is not None or self._closed:raise RuntimeError("task scope already used")
        self._pool=ThreadPoolExecutor(max_workers=self._workers,thread_name_prefix="vanta-scope")
        return self
    def cancel(self):
        self._event.set()
        with self._lock:
            for f in self._futures:f.cancel()
    def submit(self,fn,*args):
        def call():
            self.context.checkpoint()
            try:
                result=fn(self.context,*args)
                self.context.checkpoint()
                return result
            except BaseException:
                self._event.set()
                raise
        with self._lock:
            if self._pool is None or self._closed or len(self._futures)>=self._limit:raise RuntimeError("task scope closed or submission limit")
            self.context.checkpoint()
            f=self._pool.submit(call);self._futures.append(f);return f
    def __exit__(self,typ,value,tb):
        with self._lock:self._closed=True
        if typ is not None:self.cancel()
        try:
            if typ is None and self._futures:
                done,pending=wait(self._futures,timeout=max(0,self.context.deadline-monotonic()),return_when=FIRST_EXCEPTION)
                errors=[f.exception() for f in self._futures if f in done and not f.cancelled() and f.exception() is not None]
                if errors:
                    self.cancel();raise next((e for e in errors if not isinstance(e,TaskCancelled)),errors[0])
                if pending or self.context.cancelled:
                    self.cancel();raise TaskCancelled("task scope cancelled or deadline exceeded")
        finally:
            self._pool.shutdown(wait=True,cancel_futures=True)
        return False
