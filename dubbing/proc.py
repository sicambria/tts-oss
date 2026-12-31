"""Run external tools so that Stop, timeouts and app exit never leave them behind."""
from __future__ import annotations

import atexit
import os
import signal
import subprocess
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Callable
from typing import Iterator

_stop_event: ContextVar[threading.Event | None] = ContextVar("dub_stop_event", default=None)
_running: set[subprocess.Popen] = set()


@contextmanager
def stoppable(event: threading.Event) -> Iterator[None]:
    """Make every ``run``/``check_stop`` in this thread honour ``event``."""
    token = _stop_event.set(event)
    try:
        yield
    finally:
        _stop_event.reset(token)


def check_stop() -> None:
    event = _stop_event.get()
    if event is not None and event.is_set():
        raise InterruptedError("Stopped")


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill a tool together with its own children (pip and separators spawn some)."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:  # it finished in the meantime
        pass
    proc.wait()


@atexit.register
def _kill_running() -> None:
    for proc in list(_running):
        _kill_tree(proc)


def run(cmd: list[str], timeout: float, on_line: Callable[[str], None] | None = None) -> subprocess.CompletedProcess:
    """Like ``subprocess.run`` with merged output, but Stop kills the whole process tree."""
    check_stop()
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", start_new_session=os.name != "nt")
    _running.add(proc)
    lines: list[str] = []

    def drain() -> None:
        for line in proc.stdout:
            lines.append(line)
            if on_line is not None and line.strip():
                on_line(line.rstrip())

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout
    try:
        while True:
            try:
                proc.wait(timeout=0.1)
                break
            except subprocess.TimeoutExpired:
                check_stop()
                if time.monotonic() > deadline:
                    raise RuntimeError(f"{Path(cmd[0]).name} took longer than {timeout:.0f} s and was ended.") from None
        reader.join()
    except BaseException:
        _kill_tree(proc)
        raise
    finally:
        _running.discard(proc)
    return subprocess.CompletedProcess(cmd, proc.returncode, "".join(lines), "")


@contextmanager
def finished_file(out: Path) -> Iterator[Path]:
    """Yield a temporary sibling that becomes ``out`` only when the block succeeds."""
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.stem}.partial{out.suffix}")
    try:
        yield partial
        partial.replace(out)
    finally:
        partial.unlink(missing_ok=True)
