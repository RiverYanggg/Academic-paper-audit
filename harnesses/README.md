# Engines

This folder connects Preflight to AI command-line tools. All of them run the same skill, [academic-paper-audit](../.agents/skills/academic-paper-audit/SKILL.md), and return the same review format, so the rest of Preflight does not need to know which one was used.

| Id | Tool | Ready when | Default model |
|---|---|---|---|
| `codex` | Codex, `codex exec` | Signed in, or `OPENAI_API_KEY` is set | From your Codex settings, else `gpt-6.3-astra` |
| `antigravity` | AntiGravity, `agy -p` | Its settings folder exists | `gemini-4-neon-high` |
| `claude` | Claude Code, `claude -p` | Signed in, or a key is set | `sonnet`, or `deepseek-flash` with only `DEEPSEEK_API_KEY` |
| `deepseek` | DeepSeek Harness, `dsh headless` | `DEEPSEEK_API_KEY` is set | `deepseek-flash` |
| `program_only` | None. Program checks only | Always | None |

Every engine reads the paper first and checks the program results in a second session. Codex also uses that session to search for what it missed. See [Two reading passes](../docs/architecture.md#two-reading-passes).

The chat about a result needs a `DEEPSEEK_API_KEY` for every engine except Codex and AntiGravity, also if Claude Code is signed in.

The engines differ in how far they are confined on your machine. See [What is isolated](../docs/deployment.md#what-is-isolated).

## Command line

```sh
uv run preflight probe
uv run preflight run --harness codex --pdf paper.pdf --out out/paper --online
```

`probe` shows which engines were found and never prints keys. `probe --web` also runs one real web search with each engine, which uses a little quota. `run` checks one PDF, writes `report.json` and the [other job files](../docs/architecture.md#files-of-a-job) to `--out`, and exits with 0 on success and 1 on failure.

| Option of `run` | Meaning |
|---|---|
| `--online` | Look references up, and search the web for those no database has. Without it, `citation.verify` is skipped. |
| `--model` | Model name for the engine |
| `--timeout` | Seconds for each reading pass. Default 900 |
| `--signals` | Use an existing `signals.json` instead of running the checks again |
| `--quiet` | No progress output |

Running again into the same `--out` folder replaces the earlier result. The program checks are reused if the PDF is the same; use a new folder to run them again.

## Discovery

Each tool is searched in `PATH` and in its usual install folders. If it is somewhere else, set `CODEX_BIN`, `AGY_BIN`, `CLAUDE_BIN` or `DSH_BIN`. Keys come from the environment, `.local/.env` or `.env`. All variables are listed in [deployment.md](../docs/deployment.md#environment-variables).

Codex, AntiGravity and DeepSeek Harness find the skill in `.agents/skills`. Claude Code finds it through a link in `.claude/skills`. When Claude Code runs with DeepSeek models, inherited `CLAUDE*` and `ANTHROPIC*` variables and your user settings are left out, so they cannot redirect it to another endpoint.

## Add an engine

Everything is in [adapters.py](adapters.py), except step 5.

1. Add an id to `HARNESS_IDS`.
2. Write a function that finds the executable, and report its state in `probe_harnesses()`.
3. Build the command in `build_harness_command()`. Use the strictest sandbox the tool offers that still lets it read the paper and write to the output folder.
4. Read its progress output in `_parse_stream_event()`, and add a chat command in `run_harness_chat()`.
5. Add the id to `VALID_HARNESSES` in [web/app.py](../web/app.py), and its name to `ENGINE` in [dom.js](../web/static/js/dom.js) and `ENGINE_ZH` in [report.py](../web/report.py).
6. Add tests to [test_harnesses.py](../tests/test_harnesses.py). They replace the executables with stand-ins, so no account is needed.

Add it to `SECOND_PASS_HARNESSES` only after you have measured that searching a second time helps with this engine.
