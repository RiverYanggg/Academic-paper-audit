import json
from pathlib import Path

import pytest
from auditcore import registry
from auditcore.context import Paper, Project
from auditcore.gate import report_digest
from auditcore.runner import run_checks
from export import export

SAMPLE = Path(__file__).parent / "sample.pdf"


def test_exception_does_not_pass(monkeypatch):
    def broken(*args):
        raise ValueError("synthetic extraction error")

    monkeypatch.setattr(registry.load_all()["numeric.table_mean"], "func", broken)
    o = run_checks(Project(Paper(pdf=SAMPLE), scope="pdf"), only=["numeric.table_mean", "text.placeholder"])
    assert {r.check: r.status for r in o} == {"numeric.table_mean": "error", "text.placeholder": "ok"}


def test_failed_scan_keeps_gaps(tmp_path):
    review = json.loads(SAMPLE.with_name("example.json").read_text())
    report = export(SAMPLE, {}, review, tmp_path, True)
    assert report_digest(report) == report["sha"]
    assert all(c["status"] == "error" for c in report["checks"][:-1])
    assert (tmp_path / "p1.jpg").is_file()
    f = json.loads((tmp_path / "live.json").read_text())[0]
    assert json.loads((tmp_path / "locate.json").read_text())[f["fingerprint"]][0]["page"] == 1
    with pytest.raises(ValueError):
        export(SAMPLE, {"pdf": "bad"}, review, tmp_path)


def test_retired_history_checks_removed():
    all_checks = registry.load_all()
    assert "figure.gallery" not in all_checks
    assert "text.overlap" not in all_checks
    pdf_checks = [k for k in all_checks if registry.in_scope(k, "pdf")]
    assert len(pdf_checks) == 21
