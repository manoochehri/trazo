# Automation

**What do the optional GitHub workflows add?** Trazo works without them. You ask your agent for work, `/check-pr` reviews it, and you start the merge yourself. The workflows add automatic review, a merge that checks its own conditions, and an unattended builder. They need the one-time [owner setup](install.md#owner-setup) first.

## The workflows

| Workflow | What it does | Switch |
|---|---|---|
| CI | Runs the secret scan, the tests and the documentation check on every pull request. | Always on. |
| Automatic review | Reviews each pull request and posts a verdict on it. | Turn on in the owner setup. |
| Merge | Merges one pull request when its checks pass, and says why when it refuses. It runs only when you start it. | None. |
| Drive | Every 30 minutes it picks the top ready issue, an agent makes a change, and a pull request opens for it. It merges that pull request only when review passes, checks pass and no protected file changed. | Off by default. Turn on in the owner setup. |

The drive is experimental. It has not yet merged a change on its own, so leave it off until you can watch a run. The roadmap says where it is going.

## Why GitHub Apps

A workflow normally acts as GitHub's built-in token. GitHub does not let that token start new workflows, to prevent loops. So a pull request or a merge made that way would get no CI and no review. A GitHub App is a separate identity, and its actions do start workflows. Trazo uses two Apps, one for the builder and one for the reviewer. The setup steps are in [owner setup](install.md#2-the-two-github-apps).

## Identity

Agents you run in your own sessions act through your GitHub account, so a review status is only as trustworthy as that account. Separate identities for the reviewer and security verdicts are on the roadmap. The limits that hold today are on [guardrails and limits](guardrails.md).

Next: switch on only what you need, in the order the [owner setup](install.md#owner-setup) gives: the Apps first, then automatic review.
