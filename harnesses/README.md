# Multi-Harness Adapters (`harnesses/`)

Thin, zero-duplication adapters for running the canonical `.agents/skills/academic-paper-audit` skill across four agent harnesses plus deterministic program-only mode:

| Harness ID | Agent Runtime | Skill Discovery | Model / Auth |
|---|---|---|---|
| `codex` | OpenAI Codex CLI (`codex exec`) | Native `.agents/skills/` | ChatGPT/OpenAI login (default `gpt-6.3-astra`) |
| `antigravity` | Google AntiGravity CLI (`agy -p`) | Native `.agents/skills/` | AntiGravity CLI login (default `gemini-4-neon-high`) |
| `claude` | Claude Code CLI (`claude -p`) | `.claude/skills/academic-paper-audit` symlink -> `../../.agents/skills/academic-paper-audit` | DeepSeek Anthropic endpoint (`https://api.deepseek.com/anthropic`), `deepseek-flash` via `DEEPSEEK_API_KEY` + `--setting-sources project,local` |
| `deepseek` | DeepSeek Harness (`dsh headless --json`) | Native `.agents/skills/` | DeepSeek official API, `deepseek-flash` / `deepseek-v4-pro` via `DEEPSEEK_API_KEY` |
| `program_only` | Python (`scan.py` + `export.py`) | N/A | Local 23-check deterministic scan, no LLM required |

## Quick Usage

```bash
# Inspect available harnesses (secret-safe)
.venv/bin/python -m harnesses probe

# Run with DeepSeek Harness (requires DEEPSEEK_API_KEY in env or untracked .local/.env)
export DEEPSEEK_API_KEY="sk-..."
.venv/bin/python -m harnesses run --harness deepseek --pdf benchmark/blind/P057/paper.pdf --out out/p057_dsh

# Run with Claude Code routed through DeepSeek API (deepseek-flash)
.venv/bin/python -m harnesses run --harness claude --pdf benchmark/blind/P057/paper.pdf --out out/p057_claude

# Run with Codex or AntiGravity
.venv/bin/python -m harnesses run --harness codex --pdf benchmark/blind/P057/paper.pdf --out out/p057_codex
.venv/bin/python -m harnesses run --harness antigravity --pdf benchmark/blind/P057/paper.pdf --out out/p057_agy

# Run deterministic program-only scan
.venv/bin/python -m harnesses run --harness program_only --pdf tests/sample.pdf --out out/sample_prog
```

## Security Notes

- Never commit API keys to git. Provide `DEEPSEEK_API_KEY` via environment variables or gitignored `.local/.env` / `.env`.
- `probe_harnesses()` never exposes raw keys or prefixes, and all harness logs pass through `redact_secrets()`.
- Claude Code runs with `--setting-sources project,local` and stripped inherited `CLAUDE*`/`ANTHROPIC*` environment variables so user-level `~/.claude/settings.json` overrides cannot hijack the DeepSeek endpoint.
