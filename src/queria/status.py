"""Shows on stderr what a long command is doing, so it does not look stuck."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import IO


def _elapsed(started: float) -> str:
    seconds = int(time.monotonic() - started)
    return f"{seconds // 60}m{seconds % 60:02d}s" if seconds >= 60 else f"{seconds}s"


@contextmanager
def step(message: str, *, stream: IO[str] | None = None) -> Iterator[None]:
    """Names a stage of a command and, on a terminal, counts the seconds it takes."""
    stream = stream or sys.stderr
    if not stream.isatty():
        print(f"{message}...", file=stream, flush=True)
        yield
        return
    started = time.monotonic()
    done = threading.Event()

    def tick() -> None:
        while not done.wait(1):
            stream.write(f"\r{message}... {_elapsed(started)}")
            stream.flush()

    stream.write(f"{message}...")
    stream.flush()
    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        done.set()
        ticker.join()
        stream.write(f"\r\033[K{message}... {_elapsed(started)}\n")
        stream.flush()


@contextmanager
def waiting(
    message: str, *, delay: float = 1.0, stream: IO[str] | None = None
) -> Iterator[None]:
    """Shows ``message`` with a counter while the block runs, then clears it."""
    stream = stream or sys.stderr
    if not stream.isatty():
        yield
        return
    started = time.monotonic()
    done = threading.Event()
    shown = threading.Event()

    def tick() -> None:
        if done.wait(delay):
            return
        while True:
            stream.write(f"\r{message}... {_elapsed(started)}")
            stream.flush()
            shown.set()
            if done.wait(1):
                return

    ticker = threading.Thread(target=tick, daemon=True)
    ticker.start()
    try:
        yield
    finally:
        done.set()
        ticker.join()
        if shown.is_set():
            stream.write("\r\033[K")
            stream.flush()
