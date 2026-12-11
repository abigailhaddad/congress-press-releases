"""A run that hits its time budget must stop at a resumable point, not be killed mid-batch (the 2026-12-11 run was cancelled at the
340-minute job timeout, skipping the final upload and the state commit)."""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from congress_press import crawl


def test_past_deadline_flag():
    crawl.DEADLINE = None
    assert not crawl.past_deadline()
    crawl.DEADLINE = time.time() - 1
    assert crawl.past_deadline()
    crawl.DEADLINE = time.time() + 600
    assert not crawl.past_deadline()
    crawl.DEADLINE = None


def test_run_with_expired_deadline_starts_no_site(tmp_path, monkeypatch):
    monkeypatch.setattr(crawl, "STATE", tmp_path)
    called = []
    monkeypatch.setattr(crawl, "crawl_site", lambda *a, **k: called.append(1))
    crawl.run(upload=False, max_minutes=-1, limit=5)
    assert called == []
    crawl.DEADLINE = None
