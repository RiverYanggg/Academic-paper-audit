<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/banner-dark.webp">
    <img alt="Preflight: check the whole paper before you submit" src="docs/assets/banner-light.webp" width="100%">
  </picture>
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
  <img alt="A paper is dropped in, the checklist ticks off, findings jump to their place in the PDF, and a report is exported" src="docs/assets/demo.webp" width="100%">
  <br><sub>A made-up example paper. Waiting time is shortened.</sub>
</p>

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
uv run preflight
```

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

<p align="center">
  <img alt="The result page: the paper on the left with a table row highlighted, the finding that explains the wrong average on the right" src="docs/assets/result.webp" width="100%">
</p>

## Benchmark

On 132 papers with 253 known problems that a reader can verify from the PDF alone, Preflight finds **247 (97.6%)**.

| Problem type | Found | | Problem type | Found |
|---|---:|---|---|---:|
| Numbers | 54 / 54 | | Fabricated curves | 13 / 13 |
| References | 51 / 51 | | Experiment settings | 7 / 7 |
| Contradictions | 40 / 40 | | Duplicated images | 5 / 5 |
| Formulas | 37 / 37 | | Claims | 19 / 21 |
| | | | **Figures** | **21 / 25** |

On the 59 held-out papers it found 76 of 80, and 1.7% of the findings that could be judged were wrong.

**Read these numbers with care.** They come from Codex reading each paper twice, and the held-out papers were run this way only once. Models judged the results against written rules, 115 of the 253 results were carried over from an earlier version, and the papers themselves are not public. The weakest area is reading details inside figures. Method, comparisons and all limits: [benchmark/README.md](benchmark/README.md).

## How it works

```mermaid
flowchart LR
    A[PDF] --> B[21 program checks]
    B --> C[AI reads the full paper]
    C --> D[Second pass:<br>only what was missed]
    D --> E[Findings linked<br>to the source text]
    E --> F[Review and sign]
```

The second pass currently runs with Codex only. If a step fails, the result says so and keeps what was already found. More in [docs/architecture.md](docs/architecture.md).

## Privacy

- The app listens on `127.0.0.1` only, and papers, results and signatures stay on your disk.
- A full check gives the paper to the AI engine you choose, under that provider's terms.
- Looking up references sends titles, authors and identifiers to public scholarly databases, never the paper itself.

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
