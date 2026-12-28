# Security policy

## Reporting a vulnerability

Please do **not** open a public issue for security vulnerabilities.

Use GitHub's private vulnerability reporting instead:

**Repository → Security → Report a vulnerability**

(or open a draft advisory via the *Security* tab of this repository).

This ensures the report stays private until a fix is available.

## Scope

In scope:

- the desktop application (`fishao_market/`, `hud_rs/`),
- the sync server (`server/`),
- the build and release pipeline (`.github/workflows/`, packaging scripts).

Out of scope:

- vulnerabilities in third-party dependencies (report them upstream;
  Dependabot opens update PRs here),
- issues that require a locally malicious database/backup file already on
  the victim's machine (backups are always validated before restore).

## Supported versions

Only the latest release receives security fixes. The current supported
version is **1.1.0**; see [Releases](../../releases) on GitHub.
