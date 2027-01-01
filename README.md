<p align="center">
  <img alt="Preflight: check your paper before takeoff. A ground crew inspects a giant paper plane folded from a research paper: one circles a wrong average, one holds a magnifying glass over two suspiciously similar curves, one marks a row of shares that adds up to 106%." src="docs/assets/banner.webp" width="100%">
</p>

<p align="center">
  <b>English</b> ·
  <a href="README.zh-CN.md">简体中文</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/checks.md">Checks</a> ·
  <a href="#benchmark">Benchmark</a> ·
  <a href="docs/architecture.md">Architecture</a>
</p>

<p align="center">
  <a href="https://github.com/RiverYanggg/Preflight/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/RiverYanggg/Preflight/actions/workflows/ci.yml/badge.svg?branch=main"></a>
  <a href="pyproject.toml"><img alt="Python 3.11 and 3.12" src="https://img.shields.io/badge/python-3.11%20%7C%203.12-0B6B4F"></a>
  <a href="LICENSE"><img alt="AGPL-3.0 license" src="https://img.shields.io/badge/license-AGPL--3.0-0B6B4F"></a>
  <a href="CONTRIBUTING.md"><img alt="PRs welcome" src="https://img.shields.io/badge/PRs-welcome-0B6B4F"></a>
</p>

Preflight reads a research paper the way a careful reviewer would. Give it a PDF: it recomputes the tables, looks up the references, inspects the figures and reads the whole text for contradictions. Every finding takes you to the exact place in the paper.

<p align="center">
  <img alt="A paper is dropped in and a paper plane takes off, the checklist ticks off, findings jump to their place in the PDF, a question about one of them is answered, and a report is signed and exported" src="docs/assets/demo-en.webp" width="100%">
  <br><sub>A made-up example paper. Waiting time is shortened.</sub>
</p>

## What it catches

<p align="center">
  <a href="docs/checks.md#tables-and-statistics"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/average-en-dark.webp"><img alt="Averages that do not add up: a printed 86.4 that should be 81.6" src="docs/assets/findings/average-en-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#curves"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/seed-en-dark.webp"><img alt="A training curve whose noise matches NumPy seed 42, r = 0.999996" src="docs/assets/findings/seed-en-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#images"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/mirror-en-dark.webp"><img alt="Two samples that are the same image, mirrored" src="docs/assets/findings/mirror-en-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#text"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/hidden-en-dark.webp"><img alt="White text on white paper that tells AI reviewers to accept the paper" src="docs/assets/findings/hidden-en-light.webp" width="405"></picture></a>
  <a href="docs/checks.md#references"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/reference-en-dark.webp"><img alt="An invented reference with the arXiv number of ResNet" src="docs/assets/findings/reference-en-light.webp" width="405"></picture></a>
  <a href="docs/checks.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/findings/speedup-en-dark.webp"><img alt="An abstract that claims 3.2x while the text gives 1.84x" src="docs/assets/findings/speedup-en-light.webp" width="405"></picture></a>
</p>

All six are real findings from the [example papers](examples/README.md) in this repository, which were written with these mistakes planted in them.

## Highlights

- **The whole paper, not just the references.** Numbers, formulas, tables, figures, curves, citations, hidden text and claims that contradict each other.
- **Programs and AI, together.** 21 deterministic checks produce evidence you can recompute. An AI agent then reads the full text, verifies those leads and looks for what programs cannot see.
- **Every finding shows its source.** Click one and the PDF scrolls to the sentence, table cell or figure behind it.
- **"Not checked" never reads as "passed".** Anything skipped, offline or unfinished is listed as such, in the app and in the report.
- **A report you can sign.** Mark findings as handled or as false alarms, add notes, sign, and export a PDF or HTML file.
- **Runs on your machine.** Use the AI tool you already have: Codex, AntiGravity, Claude Code or DeepSeek. The programs also work without any AI.

## Quick start

You need [Git](https://git-scm.com) and [uv](https://docs.astral.sh/uv/), on macOS or Linux.

```sh
git clone https://github.com/RiverYanggg/Preflight.git
cd Preflight
uv run preflight dblp   # once: the latest DBLP index, for looking up references
uv run preflight
```

The DBLP index lets Preflight find most computer science papers on your own disk, in milliseconds. Installing it downloads 1.1 GB, keeps 3.3 GB and can take half an hour or more. You can skip it or do it later: references are then looked up online only, which is slower, and most venue and year checks are left out. Run the command again every few months to update it.

Open <http://127.0.0.1:8800> and drop in a PDF. No paper at hand? Try one of the [four example papers](examples/README.md), written with mistakes planted in them.

> [!NOTE]
> The app, its reports and the reviewer's instructions are in Chinese for now. Papers can be in English. [Help with an English interface](CONTRIBUTING.md) is very welcome.

### Choose an engine

Preflight finds the engines installed on your machine. You need one of them for the full check; checking references needs none.

| Engine | Set up |
|---|---|
| [Codex](https://github.com/openai/codex) (most tested) | Sign in with `codex login` |
| AntiGravity | Sign in with `agy login` |
| Claude Code | Sign in, or set `DEEPSEEK_API_KEY` to use DeepSeek models |
| DeepSeek Harness | Set `DEEPSEEK_API_KEY` |

`uv run preflight probe` shows what was found. Keys can go in `.local/.env`, which Git ignores; see [.env.example](.env.example).

### Use it without the app

```sh
uv run preflight run --harness codex --pdf paper.pdf --out out/paper --online
uv run preflight run --harness program_only --pdf paper.pdf --out out/paper   # no AI, no network
```

The checks are also a standard [agent skill](.agents/skills/academic-paper-audit/SKILL.md). Open this repository in Codex, AntiGravity or Claude Code and ask it to audit a PDF.

## What it checks

| Area | Examples |
|---|---|
| **References** | Papers that do not exist, wrong authors or identifiers, retracted work, placeholders |
| **Tables and statistics** | Averages that do not match their rows, shares that do not add up to 100%, impossible p-values, wrong bold "best" results |
| **Curves** | Lines that match a seeded random generator, two "independent" runs with the same noise |
| **Images** | Panels reused after cropping, mirroring or rotation; garbled text inside figures |
| **Text** | Leftover chatbot replies, hidden instructions to reviewers, unfilled placeholders, references to missing figures |
| **Reasoning** (AI) | Abstract against results, formulas against their description, claims stronger than their evidence |

How each check works, and when it can be wrong: [docs/checks.md](docs/checks.md).

## Benchmark

On 132 papers with 253 known problems that a reader can verify from the PDF alone, Preflight finds **247 (97.6%)**.

<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/benchmark-en-dark.webp"><img alt="Problems found by type: numbers 54 of 54, references 51 of 51, contradictions 40 of 40, formulas 37 of 37, details in figures 21 of 25, claims 19 of 21, fabricated curves 13 of 13, experiment settings 7 of 7, duplicated images 5 of 5" src="docs/assets/benchmark-en-light.webp" width="100%"></picture>
</p>

<details>
<summary>The same numbers as a table</summary>

| Problem type | Found | | Problem type | Found |
|---|---:|---|---|---:|
| Numbers | 54 / 54 | | Fabricated curves | 13 / 13 |
| References | 51 / 51 | | Experiment settings | 7 / 7 |
| Contradictions | 40 / 40 | | Duplicated images | 5 / 5 |
| Formulas | 37 / 37 | | Claims | 19 / 21 |
| | | | **Figures** | **21 / 25** |

</details>

On the 59 held-out papers it found 76 of 80, and 1.7% of the findings that could be judged were wrong.

**Read these numbers with care.** They come from Codex reading each paper twice, and the held-out papers were run this way only once. Models judged the results against written rules, 115 of the 253 results were carried over from an earlier version, and the papers themselves are not public. The weakest area is reading details inside figures. Method, comparisons and all limits: [benchmark/README.md](benchmark/README.md).

## How it works

<p align="center">
  <picture><source media="(prefers-color-scheme: dark)" srcset="docs/assets/flow-en-dark.webp"><img alt="PDF, 21 program checks, AI reads the full paper, a second pass looks only for what was missed, findings linked to the source text, review and sign" src="docs/assets/flow-en-light.webp" width="100%"></picture>
</p>

Only Codex searches a second time for missed problems. If a step fails, the result says so and keeps what was already found. More in [docs/architecture.md](docs/architecture.md).

## Privacy

- The app listens on `127.0.0.1` only, and papers, results and signatures stay on your disk.
- A full check gives the paper to the AI engine you choose, under that provider's terms.
- Looking up references sends titles, authors and identifiers to public scholarly databases, never the paper itself. In a full check, an entry that none of them has also goes to the web search of an AI engine on your machine. `PREFLIGHT_WEB_SEARCH=0` turns that off.

A PDF is untrusted input for an AI agent. Read [SECURITY.md](SECURITY.md) before you open Preflight to other people, and [docs/deployment.md](docs/deployment.md) for running it on a server with accounts and quotas.

> [!IMPORTANT]
> A finding is a lead, not a verdict on the authors. Check it against the source text before you act on it.

## Documentation

| | |
|---|---|
| [Checks](docs/checks.md) | What each check does and when it can be wrong |
| [Architecture](docs/architecture.md) | How a PDF becomes a report, and how to extend it |
| [Deployment](docs/deployment.md) | Settings, accounts, quotas, running on a server |
| [Engines](harnesses/README.md) | How the AI tools are driven |
| [Benchmark](benchmark/README.md) | Method, results, limits |
| [Changelog](CHANGELOG.md) | What changed |

## Contributing

False alarms and missed problems are the most useful reports: [open an issue](https://github.com/RiverYanggg/Preflight/issues/new/choose). To work on the code, start with [CONTRIBUTING.md](CONTRIBUTING.md).

## Acknowledgments

The check modules are adapted from Preflight 0.4.2. References are looked up in Crossref, arXiv, OpenReview, OpenAlex, Semantic Scholar and Hugging Face, and in a local copy of DBLP if you have one. This project is not related to the reference checker [paper-preflight](https://github.com/Fanglei-Liu/paper-preflight), which is well worth using for LaTeX and Word manuscripts.

## License

[AGPL-3.0](LICENSE). If you run a modified version as a service, you must offer its source code to the users.
