"""The skill can be installed on its own, so its requirements must match the project's."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_skill_requirements_match_the_project():
    lines = (ROOT / ".agents/skills/academic-paper-audit/requirements.txt").read_text(encoding="utf-8").splitlines()
    skill = {x.strip() for x in lines if x.strip() and not x.startswith("#")}
    project = set(tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["dependencies"])
    assert skill <= project, skill - project


def test_every_check_is_registered():
    from auditcore import registry

    assert len([k for k in registry.load_all() if registry.in_scope(k, "pdf")]) == 21


def test_links_in_the_docs_exist():
    pages = [*ROOT.glob("*.md"), *(ROOT / "docs").glob("*.md"), *(ROOT / x / "README.md" for x in ("benchmark", "examples", "harnesses"))]
    broken = []
    for page in pages:
        text = page.read_text(encoding="utf-8")
        for link in re.findall(r"\]\(([^)\s]+)\)|(?:src|href)=\"([^\"]+)\"", text):
            target = (link[0] or link[1]).split("#")[0]
            if target and not re.match(r"[a-z]+:", target) and not (page.parent / target).exists():
                broken.append(f"{page.relative_to(ROOT)} -> {target}")
    assert not broken, broken


def test_a_check_that_stops_at_a_limit_is_not_ok():
    from auditcore.models import CheckResult

    res = CheckResult("figure.duplicate", "x", "ok")
    res.capped(150, 150, "张图片")
    assert res.status == "ok" and not res.note
    res.capped(151, 150, "张图片")
    assert res.status == "partial" and "共 151 张图片，只检查了 150 张" in res.note


def test_pictures_named_in_the_front_end_exist():
    static = Path(__file__).resolve().parents[1] / "web" / "static"
    files = [*static.glob("js/*.js"), *static.glob("css/*.css")]
    named = {m for f in files for m in re.findall(r"\bimg/[\w-]+\.\w+", f.read_text(encoding="utf-8"))}
    assert named and all((static / m).is_file() for m in named)
