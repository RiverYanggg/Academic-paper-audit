# Benchmark

**Preflight finds 247 of 253 known problems (97.63%) in 132 papers.** This is Codex with `gpt-6.3-astra`, reading each paper twice. It counts only problems that can be judged from the PDF alone.

The papers, the labels and the results per paper are not public. You can recompute some of the published counts, but you cannot reproduce the result. Please read the [limits](#limits) before you quote the number.

## Results

| Group | Papers | One pass | Two passes | What it is |
|---|---:|---:|---:|---|
| Development | 36 | 55/58 | 56/58 | Used to choose the method |
| Held-out | 59 | 73/80 | 76/80 | Not used to choose the method |
| Planted errors | 11 | | 75/75 | Problems inserted on purpose. Carried over, not rerun |
| Fabricated references | 10 | | 40/40 | Invented or altered references. Carried over, not rerun |
| Control | 16 | | | No known problems. Used to count wrong findings |
| **Total** | **132** | | **247/253** | |

One pass on the held-out group was run twice and gave 73 both times.

| Problem type | Found | | Problem type | Found |
|---|---:|---|---|---:|
| Numbers | 54/54 | | Experiment settings | 7/7 |
| References | 51/51 | | Duplicated images | 5/5 |
| Contradictions | 40/40 | | Claims | 19/21 |
| Formulas | 37/37 | | Figures | 21/25 |
| Fabricated curves | 13/13 | | | |

### Wrong findings

A second model session checked every finding against the paper. "Wrong" means that Preflight misread something, or that the point is true but needs no action.

| Group | One pass | Two passes | Could not be judged (two passes) |
|---|---:|---:|---:|
| Development | 3/603 | 5/848 | 120 |
| Held-out | 13/998 | 24/1392 (1.72%) | 204 |
| Control | 5/224 | 9/319 (2.82%) | 49 |

The second number is the count of findings that could be judged. It is not the number of papers, references or statements checked, so this is not a false-alarm rate per paper.

### What the second pass costs

It adds about seven findings per paper (27 instead of 20) and takes longer: about 8.5 instead of 5 minutes for a held-out paper.

### What is still missed

| Paper | Problem | Kind |
|---|---|---|
| P055 | A diagram names Softmax as the objective instead of cross-entropy | Reading an image |
| P068 | The labels in one panel are shifted | Reading an image |
| P116 | An example sentence in a figure appears twice | Reading an image |
| P124 | Two rows in a diagram are swapped | Reading an image |
| P072 | An existing similarity measure is listed as a contribution of the paper | Claim |
| P108 | A constant in a lemma lacks its condition | Claim |

## Limits

- **The two-pass setup was run completely only once on the held-out group.** A second run was planned, but stopped when the quota ran out. The rule set in advance for accepting the method was therefore not fully tested.
- **The development group was used to choose the method.** Its result is not independent.
- **Three held-out problems had been seen earlier.** Without them, the result is 74/77.
- **115 of the 253 results were carried over** from an earlier version: planted errors and fabricated references.
- **The order of reading has changed since.** The AI now reads the paper before it sees the program results, and has to answer each of them. Only three papers were run again, with Codex: all 17 known problems were found, against 16 before.
- **Models did the scoring,** following written rules. No person judged the detections.
- **26 problems were removed** from an earlier list of 279 because they cannot be decided from the PDF. Preflight had found 14 of them and missed 12.
- **Your setup may differ.** The app uses your own Codex settings and model, and the bibliographic databases change.

## Comparison with other methods

These numbers use an earlier, stricter scoring on all 279 problems. Compare them with each other, not with the 247/253 above.

| Method | Found |
|---|---:|
| Preflight 0.4.2 | 207/279 |
| Codex without this project | 161/279 |
| This project, one pass | 235/279 |

Preflight 0.4.2 is the earlier tool from which the check modules were adapted. It is not a version of this project.

The later scoring differs in two ways. A finding counts at any severity, and missed problems were judged again by [explicit rules](prompts/realign.txt). The two other methods were not judged again, so there is no comparison under the new scoring.

## References on public data

The reference check alone, without an AI engine or web search, on a sample of [HALLMARK](https://github.com/rpatrik96/hallmark) (`test_public`): up to 8 entries for each of 14 kinds of error, and correct entries. None of them was used to tune the rules. "Before" is version 1.0.0.

| | Errors found | Found at MEDIUM or higher | False alarms |
|---|---:|---:|---:|
| Before, with the local DBLP index | 75/112 | 62/112 | 0/60 |
| Now, with the local DBLP index | 108/112 | 95/112 | 0/60 |
| Before, without it (smaller sample) | 37/56 | 31/56 | 0/30 |
| Now, without it (smaller sample) | 41/56 | 35/56 | 0/30 |

Almost all of the gain is in wrong venues, preprints cited as published, invented venues and incomplete author lists, and most of it [needs the index](../docs/deployment.md#environment-variables). The sample is drawn by kind of error, so these are not scores on the whole benchmark. [tools/hallmark.py](tools/hallmark.py) repeats the measurement.

## Engines

A small test with an earlier version: two papers, 11 problems, the same results of the program checks given to each engine.

| Setup | Found |
|---|---:|
| Codex | 11/11 |
| AntiGravity, `gemini-4-neon-high` | 11/11 |
| DeepSeek Harness, `deepseek-flash` | 11/11 |
| Claude Code, `deepseek-flash` | 10/11 |
| Program checks alone | 3/11 |

This shows that the engines work. It is too small to rank them.

## How it was scored

1. An engine reads the anonymized paper with the program results. It does not see the labels.
2. Another session compares its findings with the known problems, following [grade.txt](prompts/grade.txt). A finding counts if it names the same defect in the same place, even in other words. Pointing at the same place for another reason does not count.
3. Problems still missed are judged again under [realign.txt](prompts/realign.txt). In the held-out group, three votes decide by majority. In the development group, one vote does.
4. Another session checks each finding on its own, following [verify.txt](prompts/verify.txt).

## Files

The prompts and the output labels are in Chinese.

| File | Content |
|---|---|
| [metrics.json](metrics.json) | All published counts. The current result is under `current`. |
| [prompts/](prompts) | Instructions for reading, scoring and checking findings |
| [tools/summary.py](tools/summary.py) | Adds up the counts of the earlier scoring (207, 161 and 235 of 279) |
| [tools/hallmark.py](tools/hallmark.py) | Measures the reference check on public data. Asks the databases, needs no private data |
| [tools/ab.py](tools/ab.py) | Compares one pass with two. Needs the private data |
| Other scripts in [tools/](tools) | The rest of the evaluation. Need the private data |

Recompute the counts, without network access:

```sh
python benchmark/tools/summary.py
```

It prints the earlier scoring only. For the current result, add up the groups in `metrics.json`:

```sh
python -c "import json; g = json.load(open('benchmark/metrics.json'))['current']['groups'].values(); print(*map(sum, zip(*g)), sep='/')"
```
