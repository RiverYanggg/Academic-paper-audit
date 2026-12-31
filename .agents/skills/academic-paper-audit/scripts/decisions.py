"""Submission priority is separate from estimated effect on conclusions."""


def classify(x):
    row = dict(x)
    if row.get("certainty") == "confirmed" and row.get("requires_correction") and row["severity"] == "LOW":
        row["severity"] = "MEDIUM"
    return row
