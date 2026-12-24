import json

from Backend.application import worker_progress


def test_worker_progress_tracks_scan_completion_atomically(monkeypatch, tmp_path):
    path = tmp_path / "progress.json"
    monkeypatch.setenv("QUANTGRID_WORKER_PROGRESS_FILE", str(path))
    monkeypatch.setenv("QUANTGRID_AUTO_PAPER_ENABLED", " true ")
    monkeypatch.setattr(worker_progress, "_state", {})
    worker_progress.record_worker_progress("started")
    worker_progress.record_worker_progress("scan", scan_status="started")
    started = json.loads(path.read_text())
    assert started["auto_paper_enabled"] is True
    assert "last_scan_started_at" in started
    assert "last_scan_completed_at" not in started
    worker_progress.record_worker_progress("strategy")
    worker_progress.record_worker_progress("scan", scan_status="completed")
    completed = json.loads(path.read_text())
    assert completed["started_at"] == started["started_at"]
    assert completed["last_scan_status"] == "completed"
    assert completed["last_scan_completed_at"] >= completed["last_scan_started_at"]
    assert list(tmp_path.iterdir()) == [path]


def test_worker_progress_pending_deadline_cleared_on_terminal_scan(monkeypatch, tmp_path):
    path = tmp_path / "progress.json"
    monkeypatch.setenv("QUANTGRID_WORKER_PROGRESS_FILE", str(path))
    monkeypatch.setattr(worker_progress, "_state", {})
    deadline = "2026-12-18T03:47:00+00:00"
    worker_progress.record_worker_progress("scan", scan_status="opening_bar_pending", opening_pending_until=deadline)
    assert json.loads(path.read_text())["opening_pending_until"] == deadline
    worker_progress.record_worker_progress("scan", scan_status="started")
    assert json.loads(path.read_text())["opening_pending_until"] == deadline
    worker_progress.record_worker_progress("scan", scan_status="failed")
    failed = json.loads(path.read_text())
    assert failed["last_scan_status"] == "failed"
    assert "opening_pending_until" not in failed
