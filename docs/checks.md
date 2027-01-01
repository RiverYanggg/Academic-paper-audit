# Checks

Preflight runs 21 program checks on a PDF. They are deterministic: the same PDF and the same database answers give the same result. In a full check, an AI engine then reads the paper, goes through these results and adds its own findings under the id `logic.agent`.

A finding means "look here". It is not a judgment about the authors. Each one comes with its evidence and an innocent explanation to consider.

| Level in the app | Internal levels | Meaning |
|---|---|---|
| 严重 (severe) | `BLOCKER`, `HIGH` | Fix or explain before you submit |
| 一般 (moderate) | `MEDIUM` | Check it |
| 轻微 (minor) | `LOW`, `INFO` | Small, or only a hint |
| 待核实 (to verify) | | Preflight could not decide. You have to look. |

A check that could not finish is shown as unfinished, not as passed. See [When something fails](architecture.md#when-something-fails).

## References

Source: [`citations.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks/citations.py). These checks need a bibliography that can be split into entries. If some entries stick together, the check is marked `partial`.

| Check | What it does | When it can be wrong |
|---|---|---|
| `citation.placeholder` | Finds unfinished entries: John Doe, `arXiv:2401.XXXXX`, TODO, example.com. | A dataset or challenge can have XXXX in its name. |
| `citation.verify` | Looks up each entry in public databases. Reports entries that cannot be found, identifiers that belong to another paper, wrong authors, altered titles, misspelled names, and a venue, year or author list that differs from the record, with the BibTeX of the right record. Smaller things are grouped at a low level: preprints that have since been published, conference years off by one, duplicates. Needs the network. | Books, theses, reports, translated titles and very new papers may not be indexed. Preprints change title and authors. A line break can spoil the title that was searched. Open the publisher's page before you call a reference fake. |
| `citation.retracted` | Compares DOIs and titles with a copy of the Retraction Watch data (about 69,000 records). Online, it also looks for retraction notices. Works offline. | The copy ages. The paper may cite the work because it was retracted. |

"Cannot be found" is reported only after at least three databases answered, including a general one (Crossref, OpenAlex or Semantic Scholar) and one of DBLP, arXiv and OpenReview. Otherwise the entry is listed as to verify. If that happens to more than 10% of the entries, the check ends as `error`.

In a full check, entries that no database has are also searched on the web, up to 12 per paper. The search runs on the engine that reads the paper, or on another engine you have if that one cannot search. Its answer is not taken on trust: Preflight opens the page and compares title and authors. If they match, the alert drops to a low level and shows the link, for you to confirm. A page that only cites the entry does not count. `preflight probe --web` shows which engines can search; `PREFLIGHT_WEB_SEARCH=0` turns this off.

With an OpenAlex key, entries without an arXiv number or DOI are looked up in OpenAlex first. If title and authors match completely, the entry is done. Any doubt sends it through all databases in the usual order. DataCite is slow and is asked only about entries that other databases often lack, such as datasets, theses, reports and lesser-known venues.

Venue and year are compared mostly with the local DBLP index. Without it, only what the other databases return is compared.

A reference that exists can still be cited for something it does not say. Only the AI reading looks at that, and only as far as the PDF allows.

## Curves

Source: [`curves.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks/curves.py). These checks read the coordinates of vector graphics. Plots saved as bitmaps are not covered.

| Check | What it does | When it can be wrong |
|---|---|---|
| `randomness.prng_figure` | Tests whether the noise of a curve or scatter plot equals the output of a random generator with a common seed (NumPy, Python, PyTorch, R). The match is corrected for the number of attempts and compared with wrong seeds. | Simulations, illustrations and random baselines are random on purpose. In a scatter plot, only the jitter may match. No finding proves nothing: the seed or generator may be outside the search. |
| `randomness.shared_noise` | Compares the step-by-step noise of every pair of curves with at least 40 points. Reports "different" runs that move together, or copies that were shifted or scaled. | Runs that share data order and test batches do correlate. The same baseline may be drawn twice. |
| `randomness.typed_digits` | Reads values back from the axis scale and looks for runs that end in keyboard sequences such as 123 or 777. | Needs an axis that can be read precisely. Compare with the training log. |

## Images

Source: [`figures.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks/figures.py). These checks use bitmap images embedded in the PDF.

| Check | What it does | When it can be wrong |
|---|---|---|
| `figure.duplicate` | Splits figures into panels and compares photos and micrographs with each other: identical, rotated, mirrored, cropped or rescaled. Compares only within the paper. | The same input shown for several methods, a zoomed inset, an augmentation example. Read the caption. |
| `figure.metadata` | Searches image data for traces of AI generators and of Photoshop or GIMP. | Exporting a PDF removes most metadata, so no finding means little. An editor's name may only mean cropping. |
| `figure.garbled_text` | Runs OCR on images and reports those where many words are not words, a sign of AI-made illustrations. | Low resolution, other languages, gene or chemical names. Zoom in and read it. |

## Tables and statistics

Source: [`numerics.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks/numerics.py). First compare the finding with the table in the PDF: a lost minus sign or a merged column causes most false alarms here.

| Check | What it does | When it can be wrong |
|---|---|---|
| `numeric.table_mean` | Finds "average" rows and columns, works out which cells they cover, and recomputes them within rounding. | Weighted averages, averages taken before rounding, rows copied from another paper. |
| `numeric.partition_sum` | Finds 3 to 8 neighboring columns that add up to 1 or 100 in most rows, and reports the rows that do not. | Categories that overlap do not have to add up. |
| `numeric.row_reuse` | Compares rows with at least 5 numbers. Reports rows that are identical under different names, differ by a constant or by whole numbers, or have different means but the same deviations. | One configuration listed under two names, or a baseline shared between tables. |
| `numeric.bold_best` | If bold marks the best value in most columns of a table, reports the columns where it does not. | Bold can also mean significance, best in a group, or the authors' method. |
| `numeric.stat_recheck` | Recomputes p-values from t, F, χ², r and z in the usual notation. Also runs the GRIM test: can this mean come from this many whole numbers? | One-sided tests, corrections for multiple comparisons, missing values, data that are not whole numbers. |
| `numeric.abstract_trace` | Looks for each decimal number of the abstract in the body and tables. | Differences and ratios computed from two table values. Whole numbers are not covered. |

## Text

Source: [`text_risk.py`](../.agents/skills/academic-paper-audit/scripts/auditcore/checks/text_risk.py). Most rules expect English. Pages that are one large image are reported as not covered.

| Check | What it does | When it can be wrong |
|---|---|---|
| `text.llm_residue` | Finds sentences left over from a chatbot, such as "Certainly! Here is a revised version". | Papers about language models quote such text. Their findings are ranked lower. |
| `text.hidden` | Finds text a reader cannot see (white, tiny or transparent) and reports instructions to reviewers or AI. Also reports visible sentences of that kind. | Papers about prompt injection. Tiny labels inside figures. |
| `text.placeholder` | Finds `??`, TODO, `XX.X%`, lorem ipsum and bracketed notes. | The paper's own notation, or a prompt template it shows. |
| `text.tortured` | Finds known odd substitutes for technical terms, such as "profound learning". | Literal translation, or a paper about this phenomenon. Not proof of plagiarism. |
| `text.crossref` | Finds references to figure and table numbers higher than any caption. | Figures of another paper or a supplement. Gaps in the middle, appendix numbers and Roman numerals are not covered. |
| `text.ai_disclosure` | Looks for a statement on the use of AI. | A missing statement is only a hint. Check the rules of your venue. |

## What is not covered

- **Similarity to other papers.** Preflight is not a plagiarism checker, for text or for images.
- **Code, raw data and logs.** Two more checks in the code (`randomness.prng_data`, `numeric.data_sanity`) need source data and do not run on a PDF.
- **Very large papers.** To keep run times bounded, some checks stop at a limit. The check is then shown as unfinished, with the reason: 260 curves and 120 scatter groups (160 curves for shared noise), 150 images or 500 panels, the 30 largest images for OCR, 600 table rows.

## Run a few checks only

`--only` and `--exclude` take ids or the first part of an id. This example does not use the network:

```sh
uv run python .agents/skills/academic-paper-audit/scripts/scan.py paper.pdf out/signals.json --only numeric text.hidden
```
