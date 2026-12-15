"""Opt-in collection of wall-clock execution times, in seconds."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter
from typing import Callable, Iterator, ParamSpec, TypeVar


P = ParamSpec("P")
R = TypeVar("R")
_timings: ContextVar[list[float] | None] = ContextVar("execution_times", default=None)


@contextmanager
def collect_execution_times() -> Iterator[list[float]]:
    """Collect durations of decorated calls in this scope, in completion order."""
    timings: list[float] = []
    token = _timings.set(timings)
    try:
        yield timings
    finally:
        _timings.reset(token)


def measure_execution_time(function: Callable[P, R]) -> Callable[P, R]:
    """Preserve the result or exception and record elapsed time when collecting."""
    @wraps(function)
    def measured(*args: P.args, **kwargs: P.kwargs) -> R:
        timings = _timings.get()
        if timings is None:
            return function(*args, **kwargs)
        started = perf_counter()
        try:
            return function(*args, **kwargs)
        finally:
            timings.append(perf_counter() - started)

    return measured
