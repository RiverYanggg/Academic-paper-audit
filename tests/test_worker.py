"""The reading runs beside the program checks."""

import json
import shutil
import threading
from pathlib import Path

import pytest
from auditcore import runner

from harnesses import adapters
from web.worker import run_job

ROOT = Path(__file__).resolve().parents[1]


def _job(tmp_path):
    shutil.copy(ROOT / "tests/sample.pdf", tmp_path / "paper.pdf")
    cfg = {"id": "j", "mode": "full", "harness": "codex", "model": "", "online": False, "repo_root": str(ROOT)}
    (tmp_path / "job_config.json").write_text(json.dumps(cfg), encoding="utf-8")
    return tmp_path


def _reader(seen, reading):
    """Stands in for the engine: says what it was given at the start and after waiting."""

    def audit(harness, pdf, out, *, signals_path, wait_signals, **kw):
        seen.append(signals_path.is_file())
        reading.set()
        seen.append(wait_signals() and signals_path.is_file())
        return {"ok": False, "error": "到此为止"}

    return audit


def test_reading_starts_before_the_checks_are_done(monkeypatch, tmp_path):
    seen, reading = [], threading.Event()

    def checks(*a, **kw):
        assert reading.wait(10)
        return []

    monkeypatch.setattr(adapters, "run_harness_audit", _reader(seen, reading))
    monkeypatch.setattr(runner, "run_checks", checks)
    assert run_job(_job(tmp_path)) == 1 and seen == [False, True]


def test_crashed_checks_do_not_leave_the_reading_waiting(monkeypatch, tmp_path):
    seen, reading = [], threading.Event()

    def checks(*a, **kw):
        assert reading.wait(10)
        raise RuntimeError("坏掉的检查")

    monkeypatch.setattr(adapters, "run_harness_audit", _reader(seen, reading))
    monkeypatch.setattr(runner, "run_checks", checks)
    with pytest.raises(RuntimeError):
        run_job(_job(tmp_path))
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.name.startswith("ThreadPool"):
            t.join(5)
    assert seen == [False, False]
