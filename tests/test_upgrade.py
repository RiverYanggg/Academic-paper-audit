from decisions import classify
from derived import compute
from entries import check


def test_impact():
    x = dict(impact="LOW", certainty="confirmed", severity="LOW", requires_correction=True)
    assert classify(x)["severity"] == "MEDIUM"
    assert classify(dict(x, certainty="uncertain"))["severity"] == "LOW"
    assert classify(dict(x, requires_correction=False))["severity"] == "LOW"
    assert classify(dict(x, severity="HIGH"))["severity"] == "HIGH"


def test_rounding():
    assert compute(dict(op="delta", inputs=["12.4", "20.9"], printed="8.4"))["status"] == "consistent"
    assert compute(dict(op="delta", inputs=["12.4", "20.9"], printed="8.7"))["status"] == "check"
    assert compute(dict(op="sum", inputs=[15, 22], printed=38, exact=True))["status"] == "check"
    assert compute(dict(op="relative_pct", inputs=[0, 12], printed=1))["status"] == "unresolved"
    assert compute(dict(op="ratio", inputs=["3.00", "9.00"], printed="3.0"))["status"] == "consistent"
    assert compute(dict(op="mean", inputs=[1, 2, 3], printed=2))["status"] == "consistent"


def test_entries(tmp_path):
    assert check(tmp_path / "example.pdf", [], tmp_path / "cache.sqlite")["items"] == []
