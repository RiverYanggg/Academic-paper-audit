# Deployment

How to run Preflight for yourself, how to share it with a group, and what the AI engines can reach on the machine.

## For yourself

```sh
uv run preflight dblp   # once, see "The DBLP index" below
uv run preflight
```

This listens on `http://127.0.0.1:8800`, without a login. Anyone who can use this machine can open that address, so on a computer with several users turn on [accounts](#for-a-group).

| Option | Default | Meaning |
|---|---|---|
| `--host` | `127.0.0.1` | Address to listen on |
| `--port` | `8800` | Port |
| `--data` | `.local/web_data` | Folder for papers, results and accounts |
| `--workers` | `2` | Papers checked at the same time |
| `--auth`, `--no-auth` | see below | Turn accounts on or off |
| `--harnesses` | all | Engines to allow, for example `codex,claude` |

Other commands: `preflight run` checks one PDF without the app, `preflight probe` lists the engines it finds, `preflight dblp` installs or updates the [DBLP index](#the-dblp-index), `preflight users` manages accounts. Each has `--help`.

To update, stop the server, then run `git pull` and start it again. Checks that were running start over.

## Environment variables

None is required. The server reads the process environment first, then `.local/.env`, then `.env`. Git ignores both files. [.env.example](../.env.example) is a starting point.

**Engines**

| Variable | Meaning |
|---|---|
| `DEEPSEEK_API_KEY` | Enables DeepSeek Harness, Claude Code with DeepSeek models, and the chat for both |
| `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` | Key for Claude Code, if it is not signed in |
| `OPENAI_API_KEY` | Counts as signed in for Codex. Without it, Preflight looks for `auth.json` in `CODEX_HOME`. |
| `CODEX_HOME` | Codex settings and login. Default `~/.codex` |
| `CODEX_BIN`, `AGY_BIN`, `CLAUDE_BIN`, `DSH_BIN` | Path of an engine that is not found automatically |
| `PAPER_AUDIT_HARNESS` | Engine selected first in the app |
| `PAPER_AUDIT_ENABLED_HARNESSES` | Same as `--harnesses`, which wins if both are set |

**Reference lookup**

| Variable | Meaning |
|---|---|
| `OPENALEX_API_KEY` | OpenAlex is asked before Crossref, so most entries no longer wait for Crossref. A free key covers about 1,000 searches a day, about one per entry without an arXiv number or DOI. When they are used up, the usual order applies again. |
| `S2_API_KEY` | Higher rate limit at Semantic Scholar |
| `PREFLIGHT_MAILTO` | Email address sent to Crossref as a contact. Crossref then allows 3 searches a second instead of 1. Nothing is sent if unset. |
| `PREFLIGHT_WEB_SEARCH` | `0` stops the web search for references that no database has. On by default in a full check. |
| `PAPER_AUDIT_HOME` | Folder with an optional local DBLP index, `dblp.sqlite`. Default `~/.cache/academic-paper-audit` |

**Server**

| Variable | Meaning |
|---|---|
| `PAPER_AUDIT_AUTH` | `1` turns accounts on, like `--auth` |
| `PAPER_AUDIT_ADMIN_USER`, `PAPER_AUDIT_ADMIN_PASS`, `PAPER_AUDIT_ADMIN_NAME` | Creates the first administrator. Used only with accounts on and no accounts in the database. |
| `PAPER_AUDIT_DAILY_FULL_QUOTA` | Full checks per member in 24 hours, for new accounts. Default 10, `0` for no limit |
| `PAPER_AUDIT_MAX_USER_ACTIVE` | Unfinished checks a member can have at once. Default 2, `0` for no limit |
| `CHROME_BIN` | Browser used to export PDF reports, if none is found |

To export PDF reports, the server needs Chrome, Chromium or Edge, and a Chinese font. On Debian and Ubuntu: `apt install fonts-noto-cjk`. If either is missing, the app opens the print dialog of your own browser instead.

## The DBLP index

[DBLP](https://dblp.org) lists about nine million computer science papers, including arXiv preprints, and gives its data away under CC0. With a copy on your disk, most references are found in milliseconds without asking anyone. Most venue and year checks need it.

```sh
uv run preflight dblp
```

This downloads the file that DBLP publishes every day (1.1 GB), checks it, and builds the index. Allow half an hour or more: the download depends on DBLP's server, and building takes about five minutes. It needs 5 GB of free space while it runs and keeps 3.3 GB. No GPU is needed. If the download stops, run the command again and it continues.

- **The index does not update itself.** Run the same command every few months. The old index stays in use until the new one is ready, and the server does not have to be restarted. To do it every month with cron: `0 3 1 * * cd /srv/Preflight && .venv/bin/preflight dblp`.
- **Newer papers are not reported as missing.** What is not in the index is looked up online.
- **Without a good connection on the server,** download [dblp.xml.gz](https://dblp.org/xml/dblp.xml.gz) elsewhere, copy it over and run `uv run preflight dblp dblp.xml.gz`.
- **Another folder:** set `PAPER_AUDIT_HOME`, for example to share one index between several users of a machine.

## For a group

> [!WARNING]
> Accounts keep papers apart in the web app. They do not confine the AI engines. Read [What is isolated](#what-is-isolated) before you let others in.

1. **Create the administrator before anyone can reach the server.** On an empty database, the first visitor becomes administrator.

   ```sh
   uv run preflight users create-admin --username alice
   ```

   It asks for the password. If you use another data folder, put it before the subcommand: `preflight users --data /srv/preflight create-admin …`. Papers checked earlier without accounts are assigned to this administrator.

2. **Install the [DBLP index](#the-dblp-index)**, with the account that runs the server: `uv run preflight dblp`.

3. **Start the server with accounts on.**

   ```sh
   uv run preflight --auth --harnesses codex
   ```

   Accounts turn on by themselves only when `--host` is not a loopback address. Behind a proxy the server still listens on `127.0.0.1`, so `--auth` is required there.

4. **Put HTTPS in front of it**, as shown [below](#reverse-proxy).

5. **Invite people.** Create codes in the app or on the command line. Each person registers with a code.

   ```sh
   uv run preflight users create-invite --max-uses 5 --days 7 --quota 10
   ```

| | Member | Administrator |
|---|---|---|
| Sees | Their own papers | All papers |
| Full checks in 24 hours | 10 by default, set per invite or user | No limit |
| Unfinished checks at once | 2 by default | No limit |
| Manages users and invites | No | Yes |

Checking references only does not count toward the daily limit. Neither does retrying an existing check, so treat the limit as a guard against accidents, not as a cost cap.

`preflight users` also has `create-user`, `reset-password` (signs the user out everywhere) and `list-users`.

### Reverse proxy

The proxy must accept uploads of 80 MB, pass the `Host` header, and set `X-Forwarded-For` and `X-Forwarded-Proto`. The last one marks the login cookie as HTTPS-only. Caddy does all of this by default:

```caddyfile
preflight.example.org {
    reverse_proxy 127.0.0.1:8800
}
```

For nginx, inside the `server` block that handles HTTPS:

```nginx
client_max_body_size 100m;

location / {
    proxy_pass http://127.0.0.1:8800;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_read_timeout 300s;
}
```

Run the proxy on the same machine. After 10 failed logins in 5 minutes an address is blocked for a while, and Preflight trusts `X-Forwarded-For` only from a local proxy. With a proxy on another machine, all visitors count as one address and can lock each other out.

### Backup

Everything is in the data folder:

| Path | Content |
|---|---|
| `studio.db` | Accounts, job list, finding status, notes, signatures, chats |
| `jobs/` | Papers, page images, reports |
| `http_cache.sqlite` | Answers from bibliographic databases. Can be deleted. |

Stop the server and copy the folder. To copy while it runs, use `sqlite3 studio.db ".backup copy.db"` for the database, because recent changes may still be in `studio.db-wal`.

## What leaves the machine

| When | What | To whom |
|---|---|---|
| Full check | The paper: text, page images and program results | The provider of the engine you chose |
| Chat | Paper text, findings, your notes, the conversation | The same provider. For Claude Code with a `DEEPSEEK_API_KEY`, DeepSeek. |
| Reference lookup | Titles, authors and identifiers, sometimes a whole reference entry | Crossref, arXiv, OpenReview, OpenAlex, Semantic Scholar, DataCite, Europe PMC, Open Library, doi.org, Hugging Face |
| Full check, for references that no database has | That one reference entry, at most 12 per paper | The web search of the engine you chose, or of another installed engine if it cannot search. With `PAPER_AUDIT_ENABLED_HARNESSES`, only the engines in it. |

The app always looks references up online. To run without any network access, use the command line:

```sh
uv run preflight run --harness program_only --pdf paper.pdf --out out/paper
```

## What is isolated

A paper is untrusted input. It can contain text meant to steer an AI agent. Preflight searches for hidden instructions and tells the agent to treat the paper as data, but neither is a guarantee. What matters is what a misled agent could do.

Every engine runs as the same system user as Preflight. It starts in the repository folder with network access, and it receives the environment of the server, including the API keys in it. The administrator password from `PAPER_AUDIT_ADMIN_PASS` is left out.

| Engine | Started with | Confinement |
|---|---|---|
| Codex | `--sandbox workspace-write`, `approval_policy="never"`, network on | Codex's own sandbox limits **writing** to the repository, the job folder and temporary folders. Reading is not limited to the paper. |
| AntiGravity | `--mode auto --dangerously-skip-permissions` | None. It can do whatever the user can. |
| Claude Code | `--dangerously-skip-permissions` | None. It can do whatever the user can. |
| DeepSeek Harness | `dsh headless` | Preflight sets none. It depends on DeepSeek Harness itself. |
| None (`program_only`) | Python only | No agent runs, so there is nothing to mislead. A PDF is still opened by MuPDF and other libraries. |

In practice:

- **Isolated:** members cannot open each other's papers, findings or chats in the app.
- **Not isolated:** an agent working on one paper can read other papers in the data folder, the database, `.env` and the engine's login. With the default data folder, it can also change them, even in the Codex sandbox, because the folder is inside the repository.
- **Chat with Codex** uses a read-only sandbox, which can still read files on the machine.

So for a shared server:

- Run Preflight in a container, a virtual machine or under a separate user that holds no other private files.
- Share one server only among people who may see each other's papers.
- Use API keys with a spending limit, made for this server.
- Allow only the engines you need with `--harnesses`. Prefer Codex, or allow `program_only` alone.

Without a login, Preflight answers only to `localhost` and `127.0.0.1`, and refuses requests that come from other web pages. Do not listen on anything else: `--no-auth` with another address gives every paper to anyone who can reach the port.
