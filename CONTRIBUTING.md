# Contributing

Thank you for helping. Small, focused changes are the easiest to review.

## Report a false alarm or a missed problem

This is the most useful thing you can do. [Open an issue](https://github.com/RiverYanggg/Preflight/issues/new/choose) with the finding's text and what the paper really says. Only share papers that are public. For an unpublished one, describe the case or rebuild it as a small example.

## Set up

```sh
git clone https://github.com/RiverYanggg/Preflight.git
cd Preflight
uv sync
uv run preflight          # the app, on http://127.0.0.1:8800
uv run pytest -n 4        # about a minute; no AI engine or network needed
uv run ruff format . && uv run ruff check .
```

The front end is plain JavaScript modules in `web/static`. There is nothing to build: edit and reload.

## Where things are

| Folder | Contents |
|---|---|
| `.agents/skills/academic-paper-audit` | The checks and the reviewer's instructions; works on its own as an agent skill |
| `harnesses` | Starts Codex, AntiGravity, Claude Code and DeepSeek, and collects their results |
| `web` | The app: API, job queue, interface, exported report |
| `benchmark` | Scoring scripts, prompts, published counts |
| `examples` | Four synthetic papers with known mistakes |
| `tests` | The test suite |

[docs/architecture.md](docs/architecture.md) explains how they fit together, and how to add a check or an engine.

## Before you open a pull request

- Add a test. For a check, add one paper that should trigger it and one that should not.
- Say when the check cannot decide. An unfinished check must never look like a passed one.
- Do not tune a rule to one paper. If it needs an exception for a single title, it is not a rule.
- Changing `SKILL.md` or a prompt can change accuracy. Say what you tested, and on how many papers.
- Keep the interface quiet: one clear action per screen, no text that explains the obvious.
- Never commit API keys, unpublished papers or their results.

By contributing you agree that your work is released under [AGPL-3.0](LICENSE).
