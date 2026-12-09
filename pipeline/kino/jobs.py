"""Background jobs the Studio starts: films, dubs, vertical copies.

Each job is one JSON file in <repo>\\jobs\\<id>.json. The Studio creates it and
passes its id to the child process in the KINO_JOB environment variable; the
child reports its stage, progress and log lines into the same file. The Studio's
Tasks panel reads the files, so it works across restarts of either side.

Runs started from the terminal have no KINO_JOB and report nothing.
"""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path

from . import config

JOBS = config.REPO / "jobs"
ENV = "KINO_JOB"
LOG_LINES = 40
KEEP = 30                       # finished jobs kept on the list

log = logging.getLogger("kino.jobs")


def root(base: Path | None = None) -> Path:
    return base or JOBS


def _path(job_id: str, base: Path | None = None) -> Path:
    if not job_id or any(c in job_id for c in "\\/:.") or len(job_id) > 64:
        raise ValueError("bad job id")
    return root(base) / f"{job_id}.json"


def read(job_id: str, base: Path | None = None) -> dict:
    try:
        return json.loads(_path(job_id, base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write(job: dict, base: Path | None = None) -> None:
    """Atomic: write a temp file, then rename, so a reader never sees half a file."""
    p = _path(job["id"], base)
    p.parent.mkdir(parents=True, exist_ok=True)
    # one temp name per writer: the Studio and the job itself may write at the same moment
    tmp = p.with_name(f"{p.stem}.{os.getpid()}.{os.urandom(3).hex()}.tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
    try:
        for _ in range(10):         # the Studio may be reading it this instant (Windows locks)
            try:
                os.replace(tmp, p)
                return
            except PermissionError:
                time.sleep(0.05)
        log.debug("job %s not updated: file busy", job["id"])
    finally:
        tmp.unlink(missing_ok=True)


def create(kind: str, title: str, args: list[str], base: Path | None = None, **extra) -> dict:
    job_id = f"{datetime.now():%Y%m%d-%H%M%S}-{kind}-{os.urandom(2).hex()}"
    job = {"id": job_id, "kind": kind, "title": title, "args": args, "status": "starting",
           "stage": "starting", "progress": None, "message": "", "log": [], "pid": None,
           "started": time.time(), "updated": time.time(), "ended": None, "code": None,
           "output": "", "folder": "", **extra}
    write(job, base)
    return job


def update(job_id: str, base: Path | None = None, **fields) -> dict:
    job = read(job_id, base)
    if not job:
        return {}
    job.update(fields, updated=time.time())
    write(job, base)
    return job


def all_jobs(base: Path | None = None) -> list[dict]:
    d = root(base)
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json"), reverse=True):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return out


def prune(base: Path | None = None) -> None:
    """Keep every running job and the newest KEEP finished ones."""
    done = [j for j in all_jobs(base) if j.get("status") not in ("starting", "running")]
    for j in done[KEEP:]:
        _path(j["id"], base).unlink(missing_ok=True)


def remove(job_id: str, base: Path | None = None) -> None:
    _path(job_id, base).unlink(missing_ok=True)


# ---- inside the child process ----------------------------------------------------
class Reporter:
    """What a running job calls. A no-op when the process was not started by the Studio."""

    def __init__(self, job_id: str | None = None, base: Path | None = None) -> None:
        self.id = job_id if job_id is not None else os.environ.get(ENV, "")
        self.base = base
        self._last = 0.0

    @property
    def on(self) -> bool:
        return bool(self.id)

    def stage(self, name: str, progress: float | None = None, message: str = "", force: bool = True) -> None:
        """Set the current step. progress is 0..1 for the whole job, None = unknown."""
        if not self.on:
            return
        now = time.time()
        if not force and now - self._last < 1.0:     # many small steps: at most one write a second
            return
        self._last = now
        fields: dict = {"stage": name, "status": "running"}
        if progress is not None:
            fields["progress"] = round(max(0.0, min(1.0, progress)), 3)
        if message:
            fields["message"] = message
        update(self.id, self.base, **fields)

    def step(self, name: str, i: int, n: int, lo: float, hi: float, message: str = "") -> None:
        """Item i of n inside a stage that spans lo..hi of the whole job."""
        frac = lo + (hi - lo) * (i / n if n else 1)
        self.stage(f"{name} {i}/{n}", frac, message, force=i in (0, n))

    def set(self, **fields) -> None:
        if self.on:
            update(self.id, self.base, **fields)

    def finish(self, code: int, output: str = "") -> None:
        if not self.on:
            return
        status = {0: "done", 130: "stopped", 3: "needs you"}.get(code, "failed")
        fields = {"status": status, "code": code, "ended": time.time()}
        if status == "done":
            fields["progress"] = 1.0
            fields["stage"] = "done"
        if output:
            fields["output"] = output
        update(self.id, self.base, **fields)


class JobLogHandler(logging.Handler):
    """Copies INFO and above into the job file, so the panel shows the last lines."""

    def __init__(self, reporter: Reporter) -> None:
        super().__init__(logging.INFO)
        self.rep = reporter
        self.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record)[:300]
            job = read(self.rep.id, self.rep.base)
            if not job:
                return
            job["log"] = (job.get("log") or [])[-(LOG_LINES - 1):] + [line]
            job["message"] = record.getMessage()[:200]
            if record.levelno >= logging.ERROR:
                job["error"] = record.getMessage()[:300]
            job["updated"] = time.time()
            write(job, self.rep.base)
        except Exception:  # noqa: BLE001 - logging must never break the job
            pass


_reporter: Reporter | None = None


def reporter() -> Reporter:
    """The one Reporter for this process."""
    global _reporter
    if _reporter is None:
        _reporter = Reporter()
    return _reporter
