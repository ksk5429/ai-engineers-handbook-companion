"""Run records: an append-only event log written by the runner, plus measurements.

The event log is the authoritative history of a run. It is written by this code as
each step happens (one JSON object per line, flushed immediately), so it survives a
crash. A narrative written afterwards by a model or a person is not a substitute.

Limits of this evidence: the log shows what this process recorded. It does not
prove the host clock was right, that the files were not edited afterwards (hashes
detect edits only if the hash itself is kept elsewhere), or that a remote service
did what its response says.

Hash chain (review FABLE52 R1-security-F3): every event carries prev_sha256, the
SHA-256 of the previous line (64 zeros for the first), and after each write the
recorder replaces events.head with the event count and the hash of the last line.
verify_log() checks both, so an ACCIDENTAL or careless edit, truncation or
extension is refused before a resume replays it.

Limit (review SFR-4; documented, not fixed): the head sits in the same folder as
the log, by design, and protects nothing against a deliberate actor who can write
there. Cutting events.jsonl after any line and rewriting events.head with two
values (the new event count and the SHA-256 of the new last line) makes the cut
log verify: every remaining line still links to the one before, so no re-chaining
is needed. Editing only the last line needs the same one-line head rewrite; an
edit further up needs the chain recomputed from that line on, which is also cheap
for someone who has read this code. Consequences: such a person can remove the
model_charge and model_turn events of calls already made, so resume() restores
fewer tokens to the spend cap than were spent (the cap can be reset this way), and
can drop or replace the steps that a resume replays. Only a copy of the head (or of
each charge) kept where that person cannot write would close the gap; this example
does not. The line is written before the head, so a process killed between the two
writes leaves a log one event ahead of its head; that run is refused, not resumed
(fail closed), and must be started again.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import platform
import sys
import time
import tracemalloc
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def sha256_tree(paths: list[Path]) -> str:
    """One hash over several files (name + content), order-independent."""
    digest = hashlib.sha256()
    for path in sorted(paths, key=lambda p: p.as_posix()):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def peak_rss_bytes() -> int | None:
    """Peak resident memory of this process, or None where it cannot be read."""
    if sys.platform == "win32":
        class Counters(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t),
                        ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t),
                        ("PeakPagefileUsage", ctypes.c_size_t)]
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        kernel32, psapi = ctypes.WinDLL("kernel32"), ctypes.WinDLL("psapi")
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p      # a HANDLE is pointer-sized
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.POINTER(Counters),
                                               ctypes.c_ulong]
        handle = kernel32.GetCurrentProcess()
        if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return int(counters.PeakWorkingSetSize)
        return None
    try:
        import resource  # Unix only
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return int(peak if sys.platform == "darwin" else peak * 1024)  # macOS bytes, Linux KiB
    except (ImportError, OSError):
        return None


def environment() -> dict[str, Any]:
    return {"python": platform.python_version(), "implementation": platform.python_implementation(),
            "os": platform.platform(), "machine": platform.machine()}


# --8<-- [start:recorder]
class RunRecorder:
    """Appends events to <run_dir>/events.jsonl and flushes each one to disk."""

    def __init__(self, run_dir: Path) -> None:
        self.run_dir = run_dir
        run_dir.mkdir(parents=True, exist_ok=True)
        self.path = run_dir / "events.jsonl"
        lines = _lines(self.path)
        self.seq = len(lines)
        self._prev = _line_sha(lines[-1]) if lines else GENESIS
        self._t0 = time.perf_counter()
        self._cpu0 = time.process_time()
        if not tracemalloc.is_tracing():
            tracemalloc.start()

    def emit(self, event_type: str, **data: Any) -> dict[str, Any]:
        self.seq += 1
        event = {"seq": self.seq, "prev_sha256": self._prev, "type": event_type,
                 "utc": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                 "t_s": round(time.perf_counter() - self._t0, 6), **data}
        line = json.dumps(event)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
        self._prev = _line_sha(line)
        head = self.run_dir / (HEAD_NAME + ".tmp")
        head.write_text(json.dumps({"events": self.seq, "last_line_sha256": self._prev}), encoding="utf-8")
        os.replace(head, self.run_dir / HEAD_NAME)
        return event

    def resources(self) -> dict[str, Any]:
        _, traced_peak = tracemalloc.get_traced_memory()
        return {"wall_s": round(time.perf_counter() - self._t0, 4),
                "cpu_s": round(time.process_time() - self._cpu0, 4),
                "python_heap_peak_bytes": traced_peak,
                "process_peak_rss_bytes": peak_rss_bytes()}
# --8<-- [end:recorder]


def load_events(run_dir: Path) -> list[dict[str, Any]]:
    path = run_dir / "events.jsonl"
    if not path.exists():
        return []
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            events.append(json.loads(line))
    return events


GENESIS = "0" * 64
HEAD_NAME = "events.head"


def _line_sha(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()


def _lines(path: Path) -> list[str]:
    return [l for l in path.read_text(encoding="utf-8").splitlines() if l.strip()] if path.exists() else []


# --8<-- [start:verify_log]
def verify_log(run_dir: Path) -> list[str]:
    """Problems that make the event log untrustworthy; an empty list means it verifies."""
    try:
        lines = _lines(run_dir / "events.jsonl")
        head = json.loads((run_dir / HEAD_NAME).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [f"event log or {HEAD_NAME} unreadable: {type(exc).__name__}"]
    problems, prev = [], GENESIS
    for n, line in enumerate(lines, start=1):
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return problems + [f"event {n} is not JSON"]
        if not isinstance(event, dict) or event.get("seq") != n:
            problems.append(f"event {n}: sequence number is not {n}")
        elif event.get("prev_sha256") != prev:
            problems.append(f"event {n}: hash chain broken (an earlier line was edited, or the "
                            "log predates the chain)")
        prev = _line_sha(line)
    if head != {"events": len(lines), "last_line_sha256": prev}:
        problems.append(f"log does not end where the recorder last wrote ({HEAD_NAME}): "
                        "truncated, extended or last line edited")
    return problems
# --8<-- [end:verify_log]
