# Architecture

How a PDF becomes a signed report, and where to change things.

## Three layers

| Layer | Folder | Job |
|---|---|---|
| Skill | `.agents/skills/academic-paper-audit` | The 21 program checks (`scripts/auditcore`), the reviewer's instructions (`SKILL.md`), the format of an AI review (`review.schema.json`), and the scripts that locate findings and build the report. Works without the other two layers. |
| Engines | `harnesses` | Finds the AI command-line tools on the machine, starts one with the skill, and turns its answer into a valid review. |
| Web app | `web` | Upload, job queue, accounts, result page, chat, signature, export. FastAPI, SQLite and plain JavaScript modules. No build step. |

Each layer uses only the ones above it in this table.

## The life of one PDF

```mermaid
flowchart TD
    U[Upload] --> Q[Queue]
    Q --> R[Render pages]
    R --> S[21 program checks]
    S --> A[First reading pass]
    A --> B[Second pass, Codex only]
    B --> E[Build report, locate findings]
    S -- references only --> E
    E --> W[Review in the app]
    W --> X[Sign and export]
```

1. **Upload.** The file must be a readable PDF without a password, up to 80 MB and 300 pages. The app offers two modes: a full check, or references only (the three citation checks, no AI).
2. **Queue.** `web/app.py` starts `web/worker.py` as a separate process for each job, two at a time by default (`--workers`). The worker writes files into the job's folder and never touches the database.
3. **Render.** Every page becomes a JPEG, for the viewer and for engines that can look at images.
4. **Program checks.** Results go to `signals.json`. Local checks run one after another because MuPDF is not thread-safe. Checks that use the network run in parallel.
5. **Reading.** The engine gets the PDF, the page images and the full text with a number on every line. It starts together with step 4 and does not see the program results yet.
   Meanwhile, `harnesses/websearch.py` searches the web for references no database has, and `auditcore/webpage.py` checks each page it finds. The results are written into `signals.json`.
   A second session then checks the program results. See [Two reading passes](#two-reading-passes). The engine writes `review.json`.
6. **Report.** `export.py` merges the review with the status of each check, and `locate.py` finds each finding in the PDF.
7. **Review.** You mark findings as handled or as false alarms (a reason is required) and add notes.
8. **Sign and export.** The signature covers the report, the PDF's SHA-256, and the status and note of every finding. If any of these changes, the signature is no longer valid and is left out of the export. PDF export needs Chrome, Chromium or Edge and a Chinese font on the machine that runs Preflight. Without them, use your browser's print dialog.

In a full check, the AI has to answer every program alert: adopted, rejected with a reason, or could not be settled. Only a rejection with a reason takes an alert out of the report. The checks tab lists those as excluded, with the reason, and you can restore them. An alert that was adopted but not written up, not settled or not answered stays in the report for you to decide. Hints of the lowest level are the exception: unless adopted, they are listed as excluded too.

## Two reading passes

The first pass reads the paper without the program results, so they cannot steer it. It runs while references are still being looked up.

Then a new session starts. It gets the same material plus the page, place and title of each finding already reported. It answers the program alerts, looks into checks that did not finish, and recalculates tables with numbers that the first pass left no record of. Tables still without a record are named in the report, and the reading is marked `partial`.

One pass can stop at the first mistake in a place, or take a wrong number in the paper for granted. So with Codex the second session also searches for what was missed. New findings are added. Nothing from the first pass is removed.

This search was measured with Codex only, so only engines in `SECOND_PASS_HARNESSES` (`harnesses/adapters.py`), currently `codex`, do it. It takes more time and produces more findings to go through. See the [benchmark](../benchmark/README.md).

## When something fails

Every check ends with one of four states:

| State | Meaning |
|---|---|
| `ok` | It ran to the end |
| `partial` | Some of the input could not be checked |
| `skipped` | It could not start, for example without a network connection or a text layer |
| `error` | It crashed, or too much was left unchecked |

Only `ok` can be shown as passed. The other three appear as unfinished in the app and in the report, together with the reason. `ok` does not mean there was something to check: a paper without vector curves passes the curve checks. The checks tab says so.

| What fails | What happens |
|---|---|
| One program check | It is marked `error`. The others continue. |
| A bibliography service | Other services are tried. References that stay open are listed for you to verify, not reported as fake. |
| The AI engine, first pass | The job fails. You can retry, or keep a report from the program checks alone. |
| The AI engine, after it wrote a valid review | The review is used. |
| The second pass | The first review is kept, and program alerts stay in the report unchecked. The reading is marked `partial` and the report says why. |
| Locating a finding | No box is drawn. The viewer opens the page if it is known. |
| The server restarts | Running jobs go back to the queue and start again. |

## How findings are located

Boxes come from quoted text, never from coordinates given by a model.

1. `textmap.py` maps every character of the PDF to its page, line and position. Hyphenation, ligatures, columns and the line numbers of submission templates do not get in the way.
2. The engine reads that text with line numbers, such as `[p2-L062] 86.4`. For each finding it returns anchors: the line numbers, the exact quote, and the part that matters most. It can test them with `anchors.py check`.
3. `locate.py` searches for the quote: first word for word, then in pieces if a figure or page break splits it, then approximately. Program findings are located from their evidence, for example the cells of a table row.

| Confidence | Meaning |
|---|---|
| `exact` | The quote matches, including digits, signs and comparison symbols, and the place is unambiguous |
| `approx` | The quote differs a little, or occurs more than once. The viewer says the position is approximate. |
| `region` | Only a line, a reference, a heading or a whole figure could be found |

Scanned papers have no text layer, so there is usually only a page number.

`locate.VERSION` is stored with the result. When it changes, older jobs are located again the next time they are opened.

## Files of a job

Each job has a folder, `.local/web_data/jobs/<id>` by default. `preflight run --out` writes the same main files.

| File | Written by | Content |
|---|---|---|
| `signals.json` | program checks | PDF hash, and each check's status, note, statistics and findings |
| `paper_lines.txt` | `anchors.py` | Full text with line numbers |
| `review.json` | the engine | Summary, findings with anchors, recalculations, limitations. Follows [review.schema.json](../.agents/skills/academic-paper-audit/review.schema.json). |
| `report.json` | `export.py` | The result: all 21 checks plus `logic.agent`, the AI reading |
| `locate.json` | `locate.py` | Boxes for each finding, as fractions of the page size |
| `progress.json`, `live.json` | worker | Progress, and findings to show while the job runs |
| `worker.log`, `harness.log` | worker, engine | Logs, with known API keys removed |

Accounts, the job list, finding status, notes, signatures and chats are in `studio.db`, not in these files. A finding keeps its identity through a fingerprint, a hash of the check and a stable key.

## Module map

| Path | Responsibility |
|---|---|
| [`SKILL.md`](../.agents/skills/academic-paper-audit/SKILL.md) | What the AI reviewer is told |
| [`auditcore/checks/`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks) | The checks, described in [checks.md](checks.md) |
| [`auditcore/registry.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/registry.py), [`runner.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/runner.py) | Registering and running checks |
| [`auditcore/refs.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/refs.py), [`biblio.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/biblio.py) | Splitting the bibliography, asking the databases |
| [`auditcore/tables.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/tables.py), [`figvec.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/figvec.py), [`prng.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/prng.py) | Tables, vector curves, random-stream matching |
| [`auditcore/textmap.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/textmap.py), [`locate.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/locate.py) | From a quote to a box |
| [`scan.py`](../.agents/skills/academic-paper-audit/scripts/scan.py), [`export.py`](../.agents/skills/academic-paper-audit/scripts/export.py) | Command-line entry points of the skill |
| [`harnesses/adapters.py`](../harnesses/adapters.py) | Everything about the engines |
| [`harnesses/websearch.py`](../harnesses/websearch.py) | Web search for references no database has |
| [`web/app.py`](../web/app.py), [`worker.py`](../web/worker.py), [`db.py`](../web/db.py) | API and queue, one job, SQLite |
| [`web/auth.py`](../web/auth.py), [`config.py`](../web/config.py) | Accounts, settings |
| [`web/report.py`](../web/report.py) | The exported report and its signature |
| [`web/chat.py`](../web/chat.py), [`chat_context.py`](../web/chat_context.py) | Questions about a result |
| [`web/static/`](../web/static) | The interface |

## Add a check

1. Write a function in a module under `auditcore/checks/` and register it. A new module must also be imported in `registry.load_all()`.

   ```python
   @check("numeric.my_check", "Name shown to the reader")
   def my_check(prj, res):
       tables = all_tables(prj)
       if not tables:
           raise Skip("No table could be extracted")
       res.stats["tables"] = len(tables)
       res.findings.append(Finding("numeric.my_check", Severity.MEDIUM, "Title", "Evidence", location="p.3 Table 1"))
   ```

2. Say what was not covered: raise `Skip` when there is no input, and set `res.status = "partial"` with a note when some input could not be read. Pass `network=True` if the check needs the network.
3. Fill in `benign` (the innocent explanation) and `action` (what the author should do).
4. Give it a label in `web/report.py` (`CHECK_ZH`) and `web/static/js/dom.js` (`CHECK_ZH`, `CHECK_INFO`).
5. Add a test with a paper that should trigger it and one that should not. Describe it in [checks.md](checks.md), and update the count in `tests/test_packaging.py`.

## Add an engine

See [harnesses/README.md](../harnesses/README.md#add-an-engine).
