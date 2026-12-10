"""A thread pool that keeps Textual's timers alive however many Azure calls are waiting.

On Windows Textual sleeps for each timer in the asyncio default executor (one thread per timer, for the whole
sleep). acapilot's background reads (`@work(thread=True)`) use the same default executor, and a read that waits for
Azure holds its thread. With a few dozen apps the pool (cpu count + 4 threads, 12 on an 8-core laptop) fills with
waiting reads, the timers can no longer get a thread, and the screen stops redrawing and answering the arrow keys
even though nothing in acapilot is busy. The stall report from a real run showed exactly that.

SplitExecutor gives Textual's timer sleeps their own pool and the background reads another, so one can never starve
the other.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

WORK_THREADS = 32
TIMER_THREADS = 48     # one per timer that is sleeping at the same moment; threads are only created when needed
_TIMER_MODULE = "textual._win_sleep"


class SplitExecutor(ThreadPoolExecutor):
    def __init__(self, work_threads: int = WORK_THREADS, timer_threads: int = TIMER_THREADS,
                 timer_module: str = _TIMER_MODULE) -> None:
        super().__init__(max_workers=work_threads, thread_name_prefix="acapilot-work")
        self._timers = ThreadPoolExecutor(max_workers=timer_threads, thread_name_prefix="acapilot-timer")
        self._timer_module = timer_module

    def submit(self, fn, /, *args, **kwargs):
        if getattr(fn, "__module__", "") == self._timer_module:
            return self._timers.submit(fn, *args, **kwargs)
        return super().submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self._timers.shutdown(wait=False, cancel_futures=True)   # sleeping timers are not worth waiting for
        super().shutdown(wait=wait, cancel_futures=cancel_futures)


class InFlight:
    """At most one background read of a kind at a time. A read that never finishes stops blocking after max_age."""

    def __init__(self, max_age: float = 30.0) -> None:
        import time
        self._clock, self.max_age, self.since = time.monotonic, max_age, 0.0

    def start(self) -> bool:
        now = self._clock()
        if self.since and now - self.since < self.max_age:
            return False
        self.since = now
        return True

    def done(self) -> None:
        self.since = 0.0
