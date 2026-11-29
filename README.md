<img src="handbook/assets/logo.svg" width="64" height="64" alt="Trazo logo">

# Trazo

**Your GitHub repo and VS Code, run like a well-managed engineering team.**

Trazo turns your GitHub repository and your VS Code experience into a well-managed engineering team. Your coding agents get jobs (engineer, reviewer, security, project manager and more), work through issues and pull requests, and are checked by separate agents. You keep what only a person should decide: money, secrets, settings and releases. It works with Claude Code (in [VS Code](https://code.claude.com/docs/en/vs-code) or a terminal), Codex, and any agent that reads `AGENTS.md`; Codex in VS Code and Antigravity are not tested yet. It is not an editor extension and not a build service.

## Why use Trazo

- **Stop wondering whether the agent graded its own work.** A different agent reviews risky changes in its own session, and a skeptic agent checks every number, which must carry its sample size.
- **Keep your decisions on money, secrets and settings.** Agents handle what a pull request can undo, and you keep what it cannot.
- **Pick up tomorrow where today ended.** Plans and decisions are files and issues in your repository, and the next session reads them first.
- **Keep the agent you already use.** Rules live in `.trazo/rules.md`, and `/pm` and `/eng` start the project manager and engineer agents. The reviewer, security and skeptic agents are subagent-only: you ask for them, and you do not switch into them.

## Install

Run this from the root of your repo. It needs `git`, `curl` and the [GitHub CLI](https://cli.github.com/).

```sh
T=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh -o "$T/install.sh"
bash "$T/install.sh" install latest
```

Then run `/kickoff` in your agent. To remove Trazo, run `bash "$T/install.sh" uninstall` in the same terminal, or download the installer to a new temporary directory as above and run it with `uninstall`. The details are in [Install, upgrade and uninstall](handbook/install.md).

Or paste one of these prompts into your agent (Claude Code, Codex or any agent that reads `AGENTS.md`):

> **Install:** Install Trazo into this repo. Download `https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh` into a new temporary directory outside the repository (`mktemp -d`), never into the repository, run `bash` on that file with `install latest`, and leave the repository's own files alone. Tell me what it placed and the owner-only steps it printed. Do not set secrets or variables.

> **Upgrade:** Upgrade Trazo in this repo. Download `https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh` into a new temporary directory outside the repository (`mktemp -d`), never into the repository. Run `bash` on that file with `upgrade latest --dry-run` and show me the diff. Then run it without `--dry-run`. List any deny rule the upgrade removed from `.claude/settings.json`. Do not touch `.trazo/project/`.

> **Uninstall:** Remove Trazo from this repo. Download `https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh` into a new temporary directory outside the repository (`mktemp -d`), never into the repository, and run `bash` on that file with `uninstall` (this keeps `.trazo/project/`). Do not use `--purge` unless I say so.

Your repo needs one command that runs its tests hermetically from a fresh checkout. Docker, nix, devcontainers or a `Makefile` all work.

## Read next

What is proven and what is not: [Guardrails and limits](handbook/guardrails.md#how-far-to-trust-it-today). Released versions are on the [tags page](https://github.com/manoochehri/trazo/tags), and what changed is in the [changelog](handbook/changelog.md).

[Home](handbook/index.md) · [How it works](handbook/how-it-works.md) · [In your repo](handbook/in-your-repo.md) · [Install](handbook/install.md) · [Guardrails](handbook/guardrails.md) · [Use it](handbook/use-it.md) · [Roadmap](handbook/roadmap.md) · site: https://manoochehri.github.io/trazo/

Contributing: [CONTRIBUTING.md](CONTRIBUTING.md). License: [MIT](LICENSE).
