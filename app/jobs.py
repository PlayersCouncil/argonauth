"""The scheduled jobs, run by a container of their own (the `argonauth_jobs` service).

    python jobs.py            run for good, starting each job when it is due
    python jobs.py --alive    exit 0 if a running copy has shown signs of life lately
                              (the container's health check)

This is the complete list of what runs on a timer. Each job is an ordinary management
command, started as a fresh process exactly as a person would start it by hand
(`docker exec <instance> python manage.py <job>`), and each prints one line per run. Times
are UTC.

A job that fails, or a database that is away, costs that one run: the next run is attempted
on schedule. A daily job whose time passes while the container is down is not caught up;
it runs the next day, and both daily jobs only tidy up.
"""
import os
import signal
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP = Path(__file__).resolve().parent

# (management command, schedule, what it does).
# A schedule is ("every", seconds) or ("daily", hour, minute) in UTC.
JOBS = (
    ("send_notices", ("every", 5 * 60),
     "tells the other sites of account changes they could not be told of when they happened"),
    ("prune_unverified", ("daily", 4, 10),
     "deletes accounts that never verified an email address in 7 days"),
    ("housekeeping", ("daily", 4, 20),
     "deletes expired sessions, app tokens, rate-limit and cache rows, username holds and old log lines"),
)

ALIVE_FILE = Path(os.environ.get("ARGONAUTH_JOBS_ALIVE_FILE", "/tmp/argonauth-jobs.alive"))
ALIVE_WITHIN = 120      # seconds without a sign of life before the health check fails
TICK = 5                # seconds between looks at the clock
JOB_TIMEOUT = 30 * 60   # a job still running after this is stopped


def next_run(schedule, after):
    """The first moment strictly after `after` (an aware UTC datetime) that `schedule` falls due."""
    if schedule[0] == "every":
        return after + timedelta(seconds=schedule[1])
    _, hour, minute = schedule
    due = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return due if due > after else due + timedelta(days=1)


def say(line):
    print(f"jobs: {datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z  {line}", flush=True)


def run(name):
    """Start one job and wait for it, showing signs of life meanwhile. Returns its exit status."""
    process = subprocess.Popen([sys.executable, "manage.py", name], cwd=APP)
    started = time.monotonic()
    try:
        while True:
            try:
                return process.wait(timeout=TICK)
            except subprocess.TimeoutExpired:
                ALIVE_FILE.touch()
                if time.monotonic() - started > JOB_TIMEOUT:
                    return "stopped after running too long"
    finally:
        # Also when the container is being stopped in the middle of a job
        if process.poll() is None:
            process.kill()
            process.wait()


def serve():
    def stop(*_):
        raise SystemExit(0)

    # As a container's first process, a signal with no handler would be ignored
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    now = datetime.now(timezone.utc)
    due = {name: next_run(schedule, now) for name, schedule, _ in JOBS}
    for name, schedule, what in JOBS:
        say(f"{name}: {what}. Next at {due[name]:%Y-%m-%d %H:%M}Z")
    while True:
        ALIVE_FILE.touch()
        now = datetime.now(timezone.utc)
        for name, schedule, _ in JOBS:
            if now >= due[name]:
                status = run(name)
                if status != 0:
                    say(f"{name} FAILED ({status}); it is tried again at its next time")
                # From now, not from when it was due: a slow run never queues another behind it
                due[name] = next_run(schedule, datetime.now(timezone.utc))
        time.sleep(TICK)


def alive():
    try:
        return time.time() - ALIVE_FILE.stat().st_mtime < ALIVE_WITHIN
    except OSError:
        return False


if __name__ == "__main__":
    if sys.argv[1:] == ["--alive"]:
        sys.exit(0 if alive() else 1)
    serve()
