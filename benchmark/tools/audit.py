from batch import *


def read(p):
    return json.loads(p.read_text())


mapping = read(root / "keys/map.json")
papers = {p["id"]: p for f in (root / "keys/splits").glob("*.json") for p in read(f)}


def target(k, phase):
    return root / "grading" / (k + "_" + phase + ".json")


def audit(job):
    k, phase = job
    try:
        data = read(root / "results" / (k + ".json"))
        issues = [dict(index=j + 1, **x) for j, x in enumerate(data["issues"])]
        inputs = (root / "prompts" / (phase + ".txt")).read_text()
        out = target(k, phase)
        with tempfile.TemporaryDirectory() as t:
            images = []
            if phase == "grade":
                items = [{q: x.get(q) for q in ("iid", "type", "desc", "where", "loc_only")} for x in papers[mapping[k][1]]["items"]]
                expected = [x["iid"] for x in items]
                payload = dict(items=items, issues=issues)
            else:
                issues = [x for x in issues if x["severity"] in ["MEDIUM", "HIGH"]]
                expected = [x["index"] for x in issues]
                payload = dict(issues=issues)
                if issues:
                    doc = pymupdf.open(root / "blind" / k / "paper.pdf")
                    pg = set()
                    for x in issues:
                        pg.add(x["page"] - 1)
                        pg.update(int(y) - 1 for y in re.findall(r"(?:p\.?\s*|第\s*)(\d+)", x["location"], re.I))
                    pg = sorted(j for j in pg if 0 <= j < len(doc))
                    images = render(doc, pg, t)
                    inputs += "\n图片按 PDF 页码排列 " + str([j + 1 for j in pg]) + "\n"
                    payload["pages"] = {str(i + 1): p.get_text() for i, p in enumerate(doc)}
            if not expected or not issues:
                o = [dict(iid=i, index=0, why="未提出提醒") for i in expected]
                out.write_text(json.dumps(dict(items=o), ensure_ascii=False))
                return "empty"
            execute(k + "_" + phase, phase, inputs + json.dumps(payload, ensure_ascii=False), images, t)
            rows = read(out)["items"]
            actual = [z["iid" if phase == "grade" else "index"] for z in rows]
            if sorted(expected) != sorted(actual) or phase == "grade" and not all(0 <= z["index"] <= len(issues) for z in rows):
                out.rename(out.with_suffix(".invalid"))
                return "invalid"
            return len(rows)
    except Exception as e:
        return str(e)[-200:]


if __name__ == "__main__":
    import collections

    attempts = collections.Counter()
    n = int(sys.argv[1])
    with cf.ProcessPoolExecutor(n) as pool:
        pending = {}
        while True:
            for f in list(pending):
                if f.done():
                    print(time.strftime("%H:%M:%S"), pending.pop(f), f.result(), flush=True)
            ready = sorted(p.stem for p in (root / "results").glob("P*.json"))
            work = [
                (k, phase)
                for k in ready
                for phase in ("grade", "verify")
                if not target(k, phase).exists() and (k, phase) not in pending.values() and attempts[k, phase] < 2
            ]
            for job in work[: n - len(pending)]:
                attempts[job] += 1
                pending[pool.submit(audit, job)] = job
            if not pending and (len(ready) == 132 or "once" in sys.argv):
                break
            time.sleep(4)
