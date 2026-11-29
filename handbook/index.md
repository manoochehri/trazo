---
hide:
  - toc
---

<div class="trazo-hero" markdown>

![Trazo logo](assets/logo.svg){ .trazo-hero__logo }

# Trazo { .trazo-sr-only }

**Your GitHub repo and VS Code, run like a well-managed engineering team.**
{ .trazo-hero__headline }

Trazo turns your GitHub repository and your VS Code experience into a well-managed engineering team. Your coding agents get jobs (engineer, reviewer, security, project manager and more), work through issues and pull requests, and are checked by separate agents. You keep what only a person should decide: money, secrets, settings and releases.
{ .trazo-hero__subline }

```sh
T=$(mktemp -d)
curl -fsSL https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh -o "$T/install.sh"
bash "$T/install.sh" install latest
```

[Install](install.md){ .md-button .md-button--primary }
[How it works](how-it-works.md){ .md-button }

</div>

The [install page](install.md) has the details. It works with Claude Code (which runs in [VS Code](https://code.claude.com/docs/en/vs-code) or a terminal), with Codex, and with any agent that reads `AGENTS.md`. Codex inside VS Code and Antigravity are not tested yet. It is not an editor extension and not a build service.

## Who it is for

You already use a coding agent on a real repository, and you want it to do real work without you wondering afterwards what it decided on its own. Trazo gives that agent the jobs, checks and limits of a small engineering team, inside the GitHub repository and the editor you already have.

## Why use Trazo

<div class="grid cards" markdown>

-   **Stop wondering whether the agent graded its own work.** A different agent reviews risky changes in its own session. A skeptic agent checks every number against a bar you write down, and each number carries its sample size.

-   **Keep your decisions on money, secrets and settings.** Agents handle everything a pull request can undo. Money and production, secrets, repository and release settings, force-push or deletion on the default branch, and changes to the rules themselves stay with you.

-   **Pick up tomorrow where today ended.** Plans and decisions are files and issues in your repository, not chat history, so the next session reads them first.

-   **Keep the agent you already use.** There is no new application to open. You keep your editor, your terminal and your GitHub repository.

</div>

## What a change looks like

Say you want to fix the date format on an invoice page.

1. You type "work on issue 12". An engineer agent builds the fix on its own branch, in a separate copy of the repository, and opens a pull request with its tests.
2. Your CI checks run on the pull request.
3. A reviewer agent reads the change in its own session. If the change touches a sensitive file, a security agent reads it too.
4. You see a pass, or a list of must-fix items that the engineer then addresses.
5. You type "merge it". The merge workflow merges the pull request once the checks pass, or says in one line which check is missing.

Pull requests that change only documentation need green CI and no review. The details are on [how it works](how-it-works.md), and a real pull request is walked through on the [guardrails page](guardrails.md#a-real-pull-request-as-proof).

## What you get

| What | Where it lives | Why |
|---|---|---|
| Seven agent job descriptions | `.trazo/roles/` | Architect, engineer, senior engineer, project manager, reviewer, security and skeptic each have a defined job. |
| Rules in one file | `.trazo/rules.md` | Claude Code and Codex read the same rules. |
| Merge rules | The merge workflow, a GitHub workflow | Documentation-only changes need green CI. Changes to sensitive files, such as workflows, hooks, settings and the rules, also need a reviewer pass and a security pass. |
| Decision records | `.trazo/project/adr/` | Each choice is written down, with the reason. |
| A charter | `.trazo/project/charter/` | Goal, budget and a stop rule, written first. |
| Hooks for Claude Code | `.claude/settings.json` | They block risky commands. See [what changes in your files](in-your-repo.md), where the folder is called the overlay. |

## Install with one command

Run the three commands above at the root of a git repository (you need `git`, `curl` and the [GitHub CLI](https://cli.github.com/)), then run `/kickoff` in your agent. Or paste this into your agent: "Install Trazo into this repo. Download `https://raw.githubusercontent.com/manoochehri/trazo/main/scripts/install.sh` into a new temporary directory outside the repository (`mktemp -d`), never into the repository, run `bash` on that file with `install latest`, and leave the repository's own files alone. Tell me what it placed. Do not set secrets or variables."

## Common questions about Trazo

**How does Trazo work with AGENTS.md?** `AGENTS.md` says how to work in your repository: build, test and conventions. Trazo decides whether an action is allowed, such as spending money, reading a secret or changing settings. The installer adds one marked block and leaves the rest of the file alone; [the rule for a disagreement](in-your-repo.md) is on its own page.

**Which agents does it work with?** Agents that read `AGENTS.md`, Claude Code and Codex, not every tool that runs in VS Code.

| Agent | What you get |
|---|---|
| Claude Code | The rules, role commands such as `/work` and `/pm`, and the hooks |
| Codex | The rules and agent definitions, no hooks; tested once by the author ([details](in-your-repo.md)) |
| Other `AGENTS.md` readers | The rules only; the hooks are Claude Code settings and do not apply |
| Antigravity | not tested yet |

**Do I need VS Code?** No. The installer is a shell script, and Claude Code and Codex run in a terminal.

**What does it cost?** Trazo is free under the MIT license. Your agent provider and GitHub Actions bill you as they always do.

**Does anything leave my repository?** The installer only downloads files from the Trazo repository. Nothing from your repository is sent to Trazo.

**Is it production ready?** Trazo is early software. The [roadmap](roadmap.md) says where it is going, and the [guardrails page](guardrails.md#how-far-to-trust-it-today) lists what is proven and what is not.

**Can I remove it?** Yes. Download the installer to a temporary directory as above and run it with `uninstall`. It keeps `.trazo/project/`.

Next: [install it](install.md), then see [how it works](how-it-works.md), [use it](use-it.md), [what changes in your repo](in-your-repo.md), [guardrails and limits](guardrails.md) and the [roadmap](roadmap.md).
