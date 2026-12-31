# Security

## Report a vulnerability

Please report it privately through [GitHub security advisories](https://github.com/RiverYanggg/Preflight/security/advisories/new), not in a public issue. If that page is not available, open an issue that only asks for a private contact and leaves out the details. The latest version on `main` receives fixes.

## What to know before you use it

**Papers are untrusted input.** A PDF can contain text written to steer an AI agent. Preflight looks for hidden instructions and tells the agent to treat the paper as data, but no instruction can fully prevent this. The agent runs commands on your machine to do its work. How far each engine is confined depends on the engine; see [docs/deployment.md](docs/deployment.md). For papers from people you do not trust, use a separate machine, container or user account without access to private files.

**The local app has no login.** By default it listens on `127.0.0.1` only. Do not forward that port to a network. To share it, turn on accounts first.

**On a shared server,** the first visitor to an empty installation becomes the administrator, so create that account before the server can be reached. Put HTTPS in front of it.

**Keys** are read from the environment or from `.local/.env`, which Git ignores. They are never sent to the browser, and known keys are removed from logs.
