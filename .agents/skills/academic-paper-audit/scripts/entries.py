"""Recheck reconstructed reference text independently of the PDF parser."""

import argparse
import json
from pathlib import Path

from auditcore.checks.citations import finding_from_verified, verify_raw_entries
from auditcore.context import Paper, Project


def check(pdf, entries, cache):
    if not isinstance(entries, list) or not all(isinstance(s, str) and s.strip() for s in entries):
        raise ValueError("Provide a JSON array of nonempty reference strings")
    p = Project(Paper(pdf=pdf), scope="pdf", config={"cache_db": str(cache)})
    rows, down = verify_raw_entries(p, entries)
    return dict(
        sources_down=sorted(down),
        items=[
            dict(
                raw=r["ref"].raw,
                verdict=r["verdict"],
                tried=r["tried"],
                id_unchecked=r.get("id_unchecked", False),
                findings=[f.to_dict() for f in finding_from_verified(r)],
            )
            for r in rows
        ],
    )


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("pdf", type=Path)
    a.add_argument("entries", help="JSON array, one complete citation per entry", type=Path)
    a.add_argument("--online", required=True, action="store_true")
    a.add_argument("--cache", type=Path, default=Path("biblio_cache.sqlite"))
    args = a.parse_args()
    print(json.dumps(check(args.pdf, json.loads(args.entries.read_text()), args.cache), ensure_ascii=False, indent=2))
