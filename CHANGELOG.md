# Changelog

## Unreleased

### Added

- The web page carries the lettering and the paper plane of the README banner. The plane takes off when an audit starts, and progress is painted as runway bars. A faint plane marks the empty 问问 AI pane and an audit without findings.
- References that exist are also compared with their record: venue, year and full author list. The finding shows the right entry as BibTeX, with a button to copy it.
- One grouped, low-level suggestion each for preprints that have since been published, conference years off by one, and duplicate entries. Withdrawn arXiv papers are reported.
- Europe PMC and Open Library as further sources.
- `preflight dblp` downloads the latest DBLP data and builds the local index. Run it again to update.
- A full check searches the web for references that no database has, opens the page and compares title and authors. `PREFLIGHT_WEB_SEARCH=0` turns this off, `preflight probe --web` tests it.

### Changed

- Looking up references is faster. DataCite, which takes 10 to 20 seconds per search, is no longer asked about entries from well-known venues or arXiv, and is not asked twice. With `OPENALEX_API_KEY`, OpenAlex is asked before Crossref. With `PREFLIGHT_MAILTO`, Crossref is asked 3 times a second instead of once. Retraction notices are looked up while references are checked, not afterwards.
- Checking figures for random-number traces and garbled lettering is faster, with the same findings. A paper with many curves that took nine minutes now takes about one.
- The AI reads the paper before it sees the program results, and starts while references are still being looked up.
- The AI answers every program alert. Only a rejection with a reason removes an alert from the report; the reason is shown.
- Tables with numbers that the AI did not recalculate are named in the report.

### Fixed

- Alerts the AI had reported were sometimes listed as excluded, with an unrelated reason.
- Bibliographies in Elsevier, Harvard and two-column layouts, with LaTeX in titles, or with URLs split over two lines are parsed more reliably. "URL", "doi:" and "Accessed" are no longer taken for the title.
- Splitting the bibliography could take minutes on papers with a long appendix. It now takes seconds.
- Numbered lists in answers of 问问 AI kept starting again at 1.
- The DOI of a whole book on one of its chapters is no longer reported as the DOI of another paper.
- Retractions that Crossref lists but the bundled Retraction Watch copy does not have yet are reported.
- Model and system cards are no longer reported as missing, or as having wrong authors because someone else uploaded a model of the same name.

## 1.0.0 (2026-12-31)

The project is now called **Preflight**. The agent skill keeps its name, `academic-paper-audit`.

### Added

- A second reading pass with Codex that looks only for what the first one missed.
- A shorter app: drop in a PDF, watch the checklist, review findings next to the paper, export a signed report.
- A redesigned report: conclusion, list of findings, details, how each was handled, what was checked, signature.
- Conversations about a result, with the paper, the findings and your notes as context.
- Accounts, invitations and daily quotas for a shared server.
- One command, `preflight`, to start the app, run a check, list engines and manage accounts.
- Continuous integration, contribution guide, security policy and English documentation.

### Changed

- Benchmark result: 247 of 253 known problems found, 237 before. See [benchmark/README.md](benchmark/README.md) for the limits of this number.
- Dependencies moved from `requirements-web.txt` to `pyproject.toml` with a lock file. `python -m web` still works.

### Fixed

- A web page open in the same browser could submit papers to the local app. Such requests are now refused.
- `PAPER_AUDIT_AUTH` and the quota settings were ignored when set in `.env`.
- The login rate limit could be avoided with a forged `X-Forwarded-For` header.
- Checks that stop at a size limit were shown as passed. They are now shown as unfinished, with the reason.
- On Linux without a Chinese font, exported PDF reports had empty boxes for some characters. The app now prints from your own browser instead.
- `preflight run` could take a result left in the output folder by an earlier run for a new one.

### Removed

- Generated HTML manuals and one-off benchmark scripts.
