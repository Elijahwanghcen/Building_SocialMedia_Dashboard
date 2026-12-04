"""`serve`: poll now and every interval, fetch older history between polls, classify new posts, write a digest
on Mondays, and serve the dashboard."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import webbrowser
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from reeltracker.db import iso, parse_ts, utcnow

DASHBOARD = Path(__file__).resolve().parents[2] / "dashboard" / "app.py"
CLASSIFY_PER_CYCLE = 20
CLASSIFY_MAX_AGE_DAYS = 90
CATCHUP_EVERY_MIN = 15  # between polls, fetch more history this often while any is left
CATCHUP_QUIET_MIN = 60  # ...but stop this long before the next poll so Meta usage settles first


class AlreadyRunning(RuntimeError):
    pass


class FileLock:
    """Cross-platform single-instance lock: a file created exclusively, holding our PID."""

    def __init__(self, path: Path):
        self.path = path
        self.held = False

    @staticmethod
    def _alive(pid: int) -> bool:
        if pid <= 0:
            return False
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                self.held = True
                return
            except FileExistsError:
                try:
                    pid = int(self.path.read_text().strip() or 0)
                except (OSError, ValueError):
                    pid = 0
                if self._alive(pid) and pid != os.getpid():
                    raise AlreadyRunning(f"another poller is running (pid {pid}); lock file {self.path}") from None
                self.path.unlink(missing_ok=True)  # stale lock
        raise AlreadyRunning(f"could not take lock {self.path}")

    def release(self) -> None:
        if self.held:
            self.path.unlink(missing_ok=True)
            self.held = False


class Server:
    def __init__(self, settings, interval: int = 60, port: int = 8501, poll_fn: Callable | None = None,
                 classify_fn: Callable | None = None, digest_fn: Callable | None = None, start_dashboard: bool = True,
                 log: Callable[[str], None] | None = None, catchup_fn: Callable | None = None):
        self.s = settings
        self.interval = interval
        self.port = port
        self.poll_fn = poll_fn or self._poll
        self.classify_fn = classify_fn or self._classify
        self.digest_fn = digest_fn or self._digest
        # history catch-up between polls (only with the real poller unless a test passes one)
        self.catchup_fn = catchup_fn if catchup_fn is not None else (self._catchup if poll_fn is None else None)
        self.catchup_open = True
        self.start_dashboard = start_dashboard
        self.log = log or (lambda m: print(m, flush=True))
        self.lock = FileLock(settings.data_dir / "serve.lock")
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self.dashboard: subprocess.Popen | None = None
        self.cycles = 0
        self.resume_at: datetime | None = None
        self.current_interval = interval

    # -- default work ----------------------------------------------------------------------------------------
    def _poll(self):
        from reeltracker.poller import poll_and_backfill

        return poll_and_backfill(self.s)

    def _catchup(self):
        from reeltracker.poller import backfill_catchup

        return backfill_catchup(self.s)

    def _classify(self):
        from reeltracker.ai.classify import classify_pending
        from reeltracker.db import open_db

        conn = open_db(self.s)
        try:
            counts = classify_pending(conn, self.s, limit=CLASSIFY_PER_CYCLE, max_age_days=CLASSIFY_MAX_AGE_DAYS)
            self.log(f"classified: {counts}")
        finally:
            conn.close()

    def _digest(self):
        from reeltracker.ai.digest import generate_digest
        from reeltracker.db import open_db

        conn = open_db(self.s)
        try:
            self.log(f"weekly digest written: {generate_digest(conn, self.s, days=7)}")
        finally:
            conn.close()

    # -- state shown in the dashboard ------------------------------------------------------------------------
    def _write_state(self, **kw) -> None:
        f = self.s.data_dir / "serve_state.json"
        try:
            state = json.loads(f.read_text())
        except (OSError, ValueError):
            state = {}
        state.update(kw)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(state))

    def _monday_digest_due(self) -> bool:
        local = datetime.now(self.s.tz)
        return local.weekday() == 0 and not (self.s.reports_dir / f"digest_{local:%Y-%m-%d}.md").exists()

    def cycle(self) -> None:
        self.cycles += 1
        self._write_state(last_cycle_started_at=iso(utcnow()), pid=os.getpid())
        for name, fn in (("poll", self.poll_fn), ("classify", self.classify_fn)):
            if self.stop_event.is_set():
                return
            try:
                res = fn()
                if name == "poll" and res is not None and getattr(res, "next_interval_minutes", None):
                    self.current_interval = max(self.interval, int(res.next_interval_minutes))
            except Exception:  # noqa: BLE001 - one failed step must not stop serve
                self.log(f"{name} step failed:\n{traceback.format_exc(limit=3)}")
        if self._monday_digest_due() and not self.stop_event.is_set():
            try:
                self.digest_fn()
            except Exception:  # noqa: BLE001
                self.log(f"digest step failed:\n{traceback.format_exc(limit=3)}")

    def _resume_at(self) -> datetime | None:
        """When the last serve's schedule says the next poll is due, if that is still in the future.

        A restart then waits for it instead of polling again right away (the posts were just collected)."""
        try:
            state = json.loads((self.s.data_dir / "serve_state.json").read_text())
            due = parse_ts(state["last_poll_at"]) + timedelta(minutes=int(state["interval_minutes"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return due if due > utcnow() else None

    def _wait_until(self, until: datetime) -> None:
        """Sleep until the next poll; meanwhile fetch older history every few minutes while any is left,
        stopping an hour before the poll so the poll starts with Meta usage low."""
        while not self.stop_event.is_set():
            left = (until - utcnow()).total_seconds()
            if left <= 0:
                return
            if self.catchup_fn and self.catchup_open and left > CATCHUP_QUIET_MIN * 60:
                try:
                    msg = self.catchup_fn()
                    if msg is None:
                        self.catchup_open = False  # history complete; checked again after the next poll
                    else:
                        self.log(f"catch-up {msg}")
                except Exception:  # noqa: BLE001 - a failed catch-up must not stop serve
                    self.log(f"catch-up step failed:\n{traceback.format_exc(limit=3)}")
                left = (until - utcnow()).total_seconds()
            self.stop_event.wait(max(0.0, min(CATCHUP_EVERY_MIN * 60, left)))

    def _loop(self) -> None:
        if self.resume_at and not self.stop_event.is_set():
            self.log(f"last poll was recent: next poll at {self.resume_at.astimezone(self.s.tz):%I:%M %p %Z} "
                     "(restarting does not poll again early)")
            self._wait_until(self.resume_at)
        while not self.stop_event.is_set():
            self.cycle()
            self.catchup_open = True
            nxt = utcnow() + timedelta(minutes=self.current_interval)
            self._write_state(last_poll_at=iso(utcnow()), next_poll_at=iso(nxt), interval_minutes=self.current_interval)
            self.log(f"next poll at {nxt.astimezone(self.s.tz):%I:%M %p %Z} (every {self.current_interval} min)")
            self._wait_until(nxt)

    # -- lifecycle -------------------------------------------------------------------------------------------
    def start(self) -> None:
        self.lock.acquire()
        self.resume_at = self._resume_at()
        self._write_state(next_poll_at=iso(self.resume_at or utcnow()), started_at=iso(utcnow()), port=self.port)
        if self.start_dashboard:
            env = dict(os.environ, REELTRACKER_HOME=str(self.s.root), PYTHONUNBUFFERED="1")
            cmd = [sys.executable, "-m", "streamlit", "run", str(DASHBOARD), "--server.port", str(self.port),
                   "--server.headless", "true", "--browser.gatherUsageStats", "false",
                   "--server.fileWatcherType", "none", "--client.toolbarMode", "minimal"]
            kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if os.name == "nt" else {}
            self.dashboard = subprocess.Popen(cmd, env=env, cwd=str(self.s.root), stdout=subprocess.DEVNULL,
                                              stderr=subprocess.STDOUT, **kwargs)
            self.log(f"dashboard: http://localhost:{self.port}")
        self.thread = threading.Thread(target=self._loop, name="reeltracker-poller", daemon=True)
        self.thread.start()

    def wait_for_dashboard(self, timeout: float = 30) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                with urllib.request.urlopen(f"http://localhost:{self.port}/_stcore/health", timeout=2) as r:
                    if r.status == 200:
                        return True
            except OSError:
                time.sleep(0.5)
        return False

    def stop(self) -> None:
        self.stop_event.set()
        if self.dashboard and self.dashboard.poll() is None:
            self.dashboard.terminate()
            try:
                self.dashboard.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.dashboard.kill()
                self.dashboard.wait(timeout=5)
        if self.thread:
            self.thread.join(timeout=30)
        self._write_state(next_poll_at=None, stopped_at=iso(utcnow()))
        self.lock.release()
        self.log("serve stopped cleanly")


def run_serve(settings, interval: int = 60, port: int = 8501, open_browser: bool = True) -> int:
    from reeltracker.db import open_db

    open_db(settings).close()
    server = Server(settings, interval=interval, port=port)
    try:
        server.start()
    except AlreadyRunning as e:
        print(f"not starting: {e}")
        return 1

    def _term(signum, frame):  # noqa: ARG001
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, _term)
    try:
        if server.wait_for_dashboard() and open_browser:
            webbrowser.open(f"http://localhost:{port}")
        print(f"Reel Tracker is running: http://localhost:{port}  (Ctrl+C to stop)", flush=True)
        while True:
            time.sleep(1)
            if server.dashboard and server.dashboard.poll() is not None:
                print("dashboard process exited; stopping")
                break
    except KeyboardInterrupt:
        print("\nstopping…", flush=True)
    finally:
        server.stop()
    return 0
