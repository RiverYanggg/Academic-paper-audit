"""Compute derived columns, allowing for independent rounding of printed values."""

import json
import sys
from decimal import Decimal as D


def number(v):
    n = D(str(v).replace("−", "-").replace(",", "").rstrip("%"))
    if not n.is_finite():
        raise ValueError("Expected a finite value")
    return n


def compute(row):
    values = list(map(number, row["inputs"]))
    result = number(row["printed"])
    if not values:
        raise ValueError("No operands")

    def half(v):
        return D("0.5").scaleb(v.as_tuple().exponent)

    errors = [D(0) if row.get("exact") else half(v) for v in values]
    tolerance = D(0) if row.get("exact") else half(result)
    op = row["op"]
    if op in ("mean", "sum"):
        divisor = len(values) if op == "mean" else 1
        value = sum(values) / divisor
        tolerance += sum(errors) / divisor
    elif op == "delta":
        old, new = values
        value = new - old
        tolerance += sum(errors)
    elif op in ("relative_pct", "ratio"):
        old, new = values
        if abs(old) <= errors[0]:
            return dict(row, status="unresolved", reason="denominator may be zero")

        def transform(b, a):
            return (a / b - 1) * 100 if op == "relative_pct" else a / b

        value = transform(old, new)
        bounds = [transform(old + i * errors[0], new + j * errors[1]) for i in (-1, 1) for j in (-1, 1)]
        tolerance += max(abs(v - value) for v in bounds)
    else:
        raise ValueError(op)
    return dict(row, computed=str(value), tolerance=str(tolerance), status="check" if abs(result - value) > tolerance else "consistent")


if __name__ == "__main__":
    for row in json.load(sys.stdin, parse_float=str):
        print(json.dumps(compute(row), ensure_ascii=False))
