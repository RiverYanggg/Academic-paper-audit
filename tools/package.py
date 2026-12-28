"""Package only the project skill, independent of any local audit files."""
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

root = Path(__file__).resolve().parents[1]
skill = root / ".agents/skills/academic-paper-audit"
dest = root / "academic-paper-audit.zip"
files = ["SKILL.md", "LICENSE", "requirements.txt", "review.schema.json",
         "agents/openai.yaml", "scripts/auditcore/templates/app.html"]
files += ["scripts/auditcore/data/" + x for x in [
    "checklist.yaml", "checklist_pdf.yaml", "known_unindexed.tsv",
    "retraction_index.tsv.gz", "vocab.txt.gz"]]
files += [p.relative_to(skill).as_posix() for p in (skill/"scripts").rglob("*.py")]
with ZipFile(dest.with_suffix(".zip.tmp"), "w") as archive:
    for name in sorted(files):
        path = skill/name
        if not path.resolve().is_relative_to(skill.resolve()):
            raise ValueError(name)
        info = ZipInfo(path.relative_to(root).as_posix())
        info.external_attr = 0o100644 << 16
        archive.writestr(info, path.read_bytes(), compress_type=ZIP_DEFLATED)
dest.with_suffix(".zip.tmp").replace(dest)
print(f"{dest.name} · {len(files)} files")
