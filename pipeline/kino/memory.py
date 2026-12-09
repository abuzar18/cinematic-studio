"""Memory keeper: makes idle engine parts give their RAM back.

Kinoloom runs one ComfyUI per job type (pictures on 8188, LTX video on 8189,
Qwen pictures on 8190, MiniMax H3 on 8199). Its GPU broker unloads a part from
the graphics card when another part needs it, but by default it asks ComfyUI to
keep its RAM caches (gpu_broker.evict_keep_conditioning). On 3 Dec 2026 the
picture part held 20 GB of RAM an hour after casting ended; with ~50 GB of
programs on 32 GB, Windows paged to disk and an LTX pass took 22 min instead
of 4. One ComfyUI `/free` with free_memory brought that part to 4 GB.

`tidy()` does one pass: every part the broker reports as empty (nothing loaded
on the card, no job, not the part the current lease is on) that still holds
more than `keep_mb` of RAM gets that `/free`. A part that is warm (kept loaded
for a quick re-use) is left alone unless free RAM is below `low_ram_mb`; then
it is unloaded through the broker first, so its bookkeeping stays right.
`setup\\11-engine-tune.ps1` fixes the engine setting itself; this keeper covers
the time before the engine restarts, and anything the broker misses.

`Keeper` runs `tidy()` at most once a minute; the Studio runs one in a
background thread and a film's render loop calls it on every poll.
"""
from __future__ import annotations

import ctypes
import json
import os
import tempfile
import logging
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field

log = logging.getLogger("kino.memory")

KEEP_MB = 5000          # an idle ComfyUI with nothing cached sits at 2.7-4 GB
LOW_RAM_MB = 6000       # below this much free RAM, warm parts are unloaded too
EVERY_S = 60
RETRY_S = 600           # a part that did not shrink is not asked again for 10 min
# the Studio and every film window run a keeper; this shared stamp lets one pass a minute run
STAMP = os.path.join(tempfile.gettempdir(), "kino-memory.stamp")


def _http(url: str, body: dict | None = None, timeout: float = 15) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


def free_ram_mb() -> int | None:
    """Free physical RAM in MB (Windows), None elsewhere."""
    if sys.platform != "win32":
        return None

    class MemStatus(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    st = MemStatus()
    st.dwLength = ctypes.sizeof(MemStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):  # type: ignore[attr-defined]
        return None
    return int(st.ullAvailPhys // (1024 * 1024))


def port_memory(ports: list[int]) -> dict[int, int]:
    """RAM (private MB) of the process listening on each port. One PowerShell call."""
    if sys.platform != "win32" or not ports:
        return {}
    want = ",".join(str(int(p)) for p in ports)
    ps = ("$want = @(" + want + "); $out = @{}; "
          "netstat -ano -p TCP | ForEach-Object { $f = -split $_; "
          "if ($f.Count -ge 5 -and $f[3] -eq 'LISTENING' -and $f[1] -match '^127\\.0\\.0\\.1:(\\d+)$') { "
          "$p = [int]$Matches[1]; if ($want -contains $p) { "
          "try { $out[\"$p\"] = [int]((Get-Process -Id ([int]$f[4]) -ErrorAction Stop).PrivateMemorySize64 / 1MB) } "
          "catch {} } } }; $out | ConvertTo-Json -Compress")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True,
                           text=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        raw = json.loads(r.stdout.strip() or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {}
    return {int(k): int(v) for k, v in (raw or {}).items()}


def tidy(api_url: str, *, keep_mb: int = KEEP_MB, low_ram_mb: int = LOW_RAM_MB,
         skip: set[int] | None = None) -> list[str]:
    """One pass. Returns a line per part it freed (empty when nothing needed it)."""
    try:
        st = _http(f"{api_url}/api/gpu/state", timeout=10)
    except (OSError, urllib.error.URLError, ValueError):
        return []
    lease = (st.get("active_lease") or {}).get("port")
    rows = [r for r in st.get("ports") or [] if isinstance(r.get("port"), int)]
    low = (free_ram_mb() or 1 << 30) < low_ram_mb
    idle = [r for r in rows if not r.get("busy") and r.get("port") != lease
            and (r.get("state") == "empty" or (low and r.get("state") == "warm"))
            and r["port"] not in (skip or set())]
    if not idle:
        return []
    mem = port_memory([r["port"] for r in idle])
    done: list[str] = []
    for r in idle:
        port, before = r["port"], mem.get(r["port"])
        if before is None or before <= keep_mb:
            continue
        try:
            if r.get("state") == "warm":
                # the broker refuses while any job holds the card ("a render is active");
                # then the part stays as it is, so the broker's records stay true
                if not _http(f"{api_url}/api/gpu/evict", {"port": port, "mode": "warm"}, timeout=120).get("ok"):
                    continue
            _http(f"http://127.0.0.1:{port}/free", {"unload_models": True, "free_memory": True})
        except (OSError, urllib.error.URLError, ValueError) as e:
            log.debug("free on %s failed: %s", port, e)
            continue
        done.append(f"port {port} ({r.get('model') or 'idle'}): {before / 1024:.1f} GB in RAM, asked to free it")
    return done


def _claim_pass(every_s: float, stamp: str | None = None) -> bool:
    """True when no other window ran a pass in the last every_s seconds (and marks this one)."""
    stamp = stamp or STAMP
    try:
        if time.time() - os.path.getmtime(stamp) < every_s * 0.9:
            return False
    except OSError:
        pass                                    # no stamp yet
    try:
        with open(stamp, "w", encoding="ascii") as f:
            f.write(str(os.getpid()))
    except OSError:
        pass                                    # can't mark it: run anyway, /free is harmless twice
    return True


@dataclass
class Keeper:
    """Calls tidy() at most every `every_s`; remembers parts that would not shrink."""
    api_url: str
    every_s: float = EVERY_S
    keep_mb: int = KEEP_MB
    low_ram_mb: int = LOW_RAM_MB
    _last: float = 0.0
    _tried: dict[int, float] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def tick(self, force: bool = False) -> list[str]:
        now = time.monotonic()
        with self._lock:
            if not force and now - self._last < self.every_s:
                return []
            self._last = now
            if not _claim_pass(self.every_s):
                return []
            skip = {p for p, t in self._tried.items() if now - t < RETRY_S}
            lines = tidy(self.api_url, keep_mb=self.keep_mb, low_ram_mb=self.low_ram_mb, skip=skip)
            for line in lines:
                self._tried[int(line.split()[1])] = now
                log.info("memory: %s", line)
            return lines

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.wait(self.every_s):
            try:
                self.tick(force=True)
            except Exception as e:  # noqa: BLE001 - a background helper must never die
                log.debug("memory keeper pass failed: %s", e)
