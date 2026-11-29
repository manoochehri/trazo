# Automation

**What do the GitHub workflows add, and why do they need GitHub Apps?** Everything on this page is optional. Trazo works without it: you ask your agent for work, `/check-pr` reviews it, and you start the merge yourself. The workflows add automatic review, a merge that checks its own conditions and an unattended builder, and they need the one-time [owner setup](install.md#owner-setup) first.

## The workflows

| Workflow | What it does | Switch |
|---|---|---|
| `ci.yml` | Runs the secret scan, the tests, a docker build and the documentation check on every pull request and on the default branch. | Always on. |
| `review.yml` and `report.yml` | Review a pull request automatically. `review.yml` runs the reviewer agent and holds no App key and no status-write token. `report.yml` then sets the `trazo/verdict` status. | Variable `AUTO_REVIEW_ENABLED` is `true`. |
| `owner-merge.yml` | Merges one pull request when its checks pass, and refuses with a reason otherwise. It runs only when someone starts it. | None. It is started by hand or by the main chat agent. |
| `drive.yml` | The drive: every 30 minutes it picks the top ready issue, an agent edits a copy of the code, and a script opens the pull request. A merge job merges that pull request only when the exact head has a success verdict, passing checks and no protected path changed. Each UTC day allows 4 agent runs (about $2 each) and 5 merges, only one drive pull request may be open at a time, and an open `drive-halt` issue stops everything. | Variable `DRIVE_ENABLED` is `true`. |

Three more workflows belong to Trazo's own repository and are not for yours: `docs.yml` publishes this site, `release.yml` cuts Trazo's release tags with the `trazo-builder` App, and `merge-audit.yml` checks recent merges after the fact. The sources are in [`.github/workflows/`](https://github.com/manoochehri/trazo/tree/main/.github/workflows).

**The drive is experimental and off by default.** It has not yet merged a change on its own, so leave it off until you can watch a run. The roadmap says where it is going.

## Why GitHub Apps

A workflow normally acts with its built-in token, `GITHUB_TOKEN`. GitHub does not let that token start more workflows, to prevent loops. Per [GitHub's documentation](https://docs.github.com/en/actions/concepts/security/github_token), events caused by it create no new workflow run, with two exceptions: dispatch events, and pull request events, which start runs that wait for a person to approve them.

That breaks automation in three ways:

- A pull request that the drive opens with the built-in token would get no CI and no review until someone approved the runs.
- A push or a merge made with the built-in token starts no push workflow, so the docs site would not rebuild by itself. `owner-merge.yml` starts the docs workflow by dispatch, which is one of the two exceptions.
- A status written with the built-in token is not tied to a separate reviewer identity.

A GitHub App is a separate identity with its own key, and its events do start workflows. Trazo uses two:

| App | What it does |
|---|---|
| `trazo-builder` | Lets the drive push a branch and open its pull request, so CI and review run on it. It also lets the drive clear its own halt after a fix. |
| `trazo-reviewer` | Lets `report.yml` set the `trazo/verdict` status as the reviewer, not as the repository owner. |

Both keys are secrets of a GitHub environment named `trazo-apps`, which only the `main` branch may read. Pull request code never holds a key. The setup script, and why it asks you to click twice in your browser, are in [owner setup](install.md#2-the-two-github-apps).

## Identity

Agents you run in your own sessions act through your GitHub account, so a review status is only as trustworthy as that account. Separate identities for the reviewer and security verdicts are on the roadmap. The limits that hold today are on [guardrails and limits](guardrails.md).

Next: switch on only what you need, in the order the [owner setup](install.md#owner-setup) gives: the key, the Apps, then automatic review.
