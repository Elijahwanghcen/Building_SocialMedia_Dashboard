"""SPEC 12 item 10 (serve): starts and stops cleanly with the poller faked; one instance at a time."""
import json
import socket
import time
import urllib.request

import pytest

from reeltracker.serve import AlreadyRunning, FileLock, Server


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_serve_starts_dashboard_polls_and_stops_cleanly(settings, conn):
    calls = []
    port = free_port()
    srv = Server(settings, interval=60, port=port, poll_fn=lambda: calls.append("poll"),
                 classify_fn=lambda: calls.append("classify"), digest_fn=lambda: calls.append("digest"),
                 log=lambda m: None)
    srv.start()
    try:
        assert srv.wait_for_dashboard(timeout=60)
        with urllib.request.urlopen(f"http://localhost:{port}/", timeout=5) as r:
            assert r.status == 200
        for _ in range(50):
            if calls[:2] == ["poll", "classify"]:
                break
            time.sleep(0.1)
        assert calls[:2] == ["poll", "classify"]
        state = json.loads((settings.data_dir / "serve_state.json").read_text())
        assert state["next_poll_at"]
        assert (settings.data_dir / "serve.lock").exists()
    finally:
        srv.stop()
    assert srv.dashboard.poll() is not None
    assert not srv.thread.is_alive()
    assert not (settings.data_dir / "serve.lock").exists()
    assert json.loads((settings.data_dir / "serve_state.json").read_text())["next_poll_at"] is None


def test_lock_blocks_second_instance_and_clears_stale(tmp_path):
    lock = FileLock(tmp_path / "serve.lock")
    lock.acquire()
    other = FileLock(tmp_path / "serve.lock")
    (tmp_path / "serve.lock").write_text("1")  # pid 1 is always alive
    with pytest.raises(AlreadyRunning):
        other.acquire()
    (tmp_path / "serve.lock").write_text("99999999")  # dead pid: stale lock is replaced
    other.acquire()
    assert other.held
    other.release()


def test_failing_poll_does_not_stop_cycle(settings, conn):
    seen = []

    def boom():
        raise RuntimeError("network down")

    srv = Server(settings, poll_fn=boom, classify_fn=lambda: seen.append("classify"), digest_fn=lambda: None,
                 start_dashboard=False, log=seen.append)
    srv.cycle()
    assert "classify" in seen and any("poll step failed" in str(m) for m in seen)


def test_restart_waits_for_the_scheduled_poll(settings, conn):
    """A restart soon after a poll does not poll again early: it waits until the scheduled time."""
    from datetime import timedelta

    from reeltracker.db import iso, utcnow

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    (settings.data_dir / "serve_state.json").write_text(json.dumps(
        {"last_poll_at": iso(utcnow() - timedelta(minutes=10)), "interval_minutes": 120}))
    calls, logs = [], []
    srv = Server(settings, interval=60, port=free_port(), poll_fn=lambda: calls.append("poll"),
                 classify_fn=lambda: None, digest_fn=lambda: None, log=logs.append, start_dashboard=False)
    srv.start()
    try:
        time.sleep(0.5)
        assert calls == [] and any("restarting does not poll again early" in m for m in logs)
        state = json.loads((settings.data_dir / "serve_state.json").read_text())
        assert state["next_poll_at"] > iso(utcnow() + timedelta(minutes=100))
    finally:
        srv.stop()


def test_catchup_fetches_history_between_polls_until_done(settings, conn):
    """Between polls serve keeps fetching older history, stopping an hour before the next poll."""
    from datetime import timedelta

    from reeltracker import serve as serve_mod
    from reeltracker.db import utcnow

    runs, logs = [], []
    results = iter(["backfill: 40 calls", None])
    srv = Server(settings, poll_fn=lambda: None, classify_fn=lambda: None, digest_fn=lambda: None,
                 start_dashboard=False, log=logs.append, catchup_fn=lambda: runs.append(1) or next(results))
    srv.stop_event.wait = lambda secs: srv.stop_event.set() if len(runs) >= 2 else None  # no real sleeping
    srv._wait_until(utcnow() + timedelta(hours=3))
    assert len(runs) == 2 and srv.catchup_open is False
    assert any("catch-up backfill: 40 calls" in m for m in logs)
    runs.clear()
    srv.stop_event.clear()
    srv.catchup_open = True
    srv.stop_event.wait = lambda secs: srv.stop_event.set()
    srv._wait_until(utcnow() + timedelta(minutes=serve_mod.CATCHUP_QUIET_MIN - 5))
    assert runs == []  # too close to the next poll
