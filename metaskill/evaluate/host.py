"""How many task sessions the host's memory has room for (runner.md 2.7).

A worker costs its Hermes process, which runs on the host outside its container, plus its
container, which a skill's task can fill to its limit (SANDBOX_MEMORY): measured, a script
filled 410 MB of the 512 MB in every run (#107). The containers' memory comes from the same RAM
as Hermes': under native Linux or WSL2, and under Docker Desktop, whose VM takes it from the host
as it grows. So a worker is counted at both (WORKER_MEMORY). HERMES_MEMORY is measured: about
300 MB a worker on Windows with Hermes 0.23, 323 MB (#94) and 366 MB (#107) on WSL2 with Hermes
0.21.5, each a running session plus the warm child waiting for the next one (prewarm_agents).
Without warm children a worker costs less, so the cap is then on the safe side.

Reads the memory available now, with no extra dependency: Windows' GlobalMemoryStatusEx
and Linux's /proc/meminfo, held to the cgroup's own limit when there is one (in a
container, /proc/meminfo shows the host's memory). Elsewhere (macOS) it says nothing, and
only Docker caps the workers.
"""

from __future__ import annotations

import sys
from pathlib import Path

from .models import SANDBOX_MEMORY, size_bytes

# To re-measure: run a real evaluation with many sessions and sample /proc/meminfo's MemAvailable
# and the evaluator's process tree; read each container's peak from its cgroup (memory.peak) just
# before it is removed, not from `docker stats`, whose samples miss short peaks (#107).
HERMES_MEMORY = 350 * 1024 * 1024  # bytes of Hermes per worker: 300-366 MB measured
CONTAINER_MEMORY = size_bytes(SANDBOX_MEMORY)  # a container's limit, which a task can fill
WORKER_MEMORY = HERMES_MEMORY + CONTAINER_MEMORY
MEMINFO = Path("/proc/meminfo")
CGROUP = Path("/sys/fs/cgroup")  # cgroup v2: memory.max and memory.current


def available_memory() -> int | None:
    """Bytes of memory the host has available now, or None if it does not say."""
    try:
        if sys.platform == "win32":
            return _windows_available()
        if MEMINFO.is_file():
            available = _meminfo_available(MEMINFO.read_text(encoding="ascii",
                                                             errors="replace"))
            limit = _cgroup_available(CGROUP)
            if available is None or limit is None:
                return available if limit is None else limit
            return min(available, limit)
    except (OSError, ValueError, AttributeError):
        pass
    return None


def capacity(per_worker: int = WORKER_MEMORY) -> int | None:
    """How many workers the available memory holds at `per_worker` bytes each, at least 1;
    None if the host does not say. Read it before any warm child starts, since it counts
    the memory those children take as used."""
    available = available_memory()
    if available is None or available < 1 or per_worker < 1:
        return None
    return max(1, available // per_worker)


def _meminfo_available(text: str) -> int | None:
    """MemAvailable from /proc/meminfo, in bytes; None on kernels too old to give it."""
    for line in text.splitlines():
        name, _, rest = line.partition(":")
        if name == "MemAvailable":
            value, *unit = rest.split()
            return int(value) * (1024 if unit == ["kB"] else 1)
    return None


def _cgroup_available(root: Path) -> int | None:
    """What the cgroup's memory limit leaves (memory.max - memory.current, less the
    inactive file cache), or None without a limit ("max") or a cgroup v2 to read.

    memory.current counts the page cache, which the kernel reclaims before it runs out:
    counted as used, a container that had read a few GB of files would run one session at
    a time. Only the inactive part is added back, as MemAvailable does on the host; the
    active part may be in use."""
    try:
        limit = (root / "memory.max").read_text(encoding="ascii").strip()
        if limit == "max":
            return None
        used = int((root / "memory.current").read_text(encoding="ascii").strip())
        used -= min(used, _inactive_file(root / "memory.stat"))
        return max(0, int(limit) - used)
    except (OSError, ValueError):
        return None


def _inactive_file(stat: Path) -> int:
    """inactive_file from the cgroup's memory.stat, in bytes; 0 if it does not say."""
    try:
        text = stat.read_text(encoding="ascii", errors="replace")
    except OSError:
        return 0
    for line in text.splitlines():
        name, _, value = line.partition(" ")
        if name == "inactive_file":
            try:
                return max(0, int(value.strip()))
            except ValueError:
                return 0
    return 0


def _windows_available() -> int | None:
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    status = MemoryStatus()
    status.dwLength = ctypes.sizeof(MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None
    return int(status.ullAvailPhys)
