# Roadmap

**Where is Trazo going, and what should I treat as experimental?** This page lists what is planned and what is experimental today. Each item links to the issue that tracks it, and an item here is a plan, not a promise. What already works, and what has not been proven, is on [guardrails and limits](guardrails.md#how-far-to-trust-it-today).

## Planned

| Next | What it will do for you | Tracked in |
|---|---|---|
| Roles that react to GitHub | Each agent starts when GitHub changes: a label, a pull request or a schedule. It writes only through GitHub, so a blocker waits in a queue instead of in a chat window. | [#443](https://github.com/manoochehri/trazo/issues/443) |
| A project manager that works from GitHub state | The project manager agent picks up issues that need triage and refills an empty milestone without a person starting it. | [#443](https://github.com/manoochehri/trazo/issues/443) |
| Separate identities for reviewers | Reviewer and security verdicts are written by their own GitHub Apps, so a review status cannot be set by any other agent. | [#366](https://github.com/manoochehri/trazo/issues/366) |
| More agents | Antigravity and other agents that read `AGENTS.md`, with the adapter checked on each. | [#433](https://github.com/manoochehri/trazo/issues/433) |
| Easier setup for your own repository | The GitHub Apps setup script ships with the installer, and a default branch other than `main` works. | [#296](https://github.com/manoochehri/trazo/issues/296) |
| Stable and fast release channels | Pin to a stable release, or follow a fast channel that changes often, and never move between them silently. | [#293](https://github.com/manoochehri/trazo/issues/293) |
| A status page that updates itself | A scheduled job writes `STATUS.md` from live GitHub data, so it is never stale. | [#328](https://github.com/manoochehri/trazo/issues/328) |
| Agents that learn from review defects | Repeated review findings turn into fixes to the rules. | [#286](https://github.com/manoochehri/trazo/issues/286) |

## Experimental

These ship today and you can use them, but they have not been proven in live use. Leave them off until you can watch them run.

- **The unattended build runner.** It picks the next ready issue and builds it with nobody watching. It is experimental: expect to review its pull requests closely while its runs are still being checked ([#247](https://github.com/manoochehri/trazo/issues/247)). It is off by default in your repository.
- **Release automation and the merge audit.** They cut release tags and check recent merges after the fact. Both are Trazo's own and have not run live.
- **The hooks that block risky commands.** They are a backstop, not a guarantee, and some inputs have not been checked on a live session.

Next: [install it](install.md), or read what is proven on [guardrails and limits](guardrails.md#how-far-to-trust-it-today).
