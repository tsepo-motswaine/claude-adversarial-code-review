---
name: ready-pr
description: Take a Jira ticket to a review-ready PR. Implement, prove it works, pass the local honest reviewers, then open the PR. Use when asked to implement or finish a Jira ticket (e.g. "/ready-pr PROJ-123").
---

# Ready PR for $ARGUMENTS

Senior engineers who carry the pager for this code review your PR only after the `honest` gate passes.
The gate runs on local models and is checked by a hook. You cannot open a PR without it, so work with it.

## 1. Understand the ticket
- Run `honest review $ARGUMENTS` once you have a first commit. The report shows the ACs exactly as the
  pipeline read them from Jira. Those ACs, not your memory of them, are the requirements.
- Work on a branch named `feature/$ARGUMENTS-<short-title>`, created from the base branch.

## 2. Implement: short, simple, only what was asked
- Build exactly what the ACs ask. No extra options, flags, abstractions, "future" hooks or refactors of
  code the ticket does not touch (YAGNI). Prefer the shortest obvious code (KISS).
- If the ticket has designs (image attachments), match them; the pipeline screenshots the app and compares.
- Every AC needs a test in the diff that fails without your change. Error-case ACs need error-case tests.

## 3. Evidence, then review loop
Commit, then run `honest review $ARGUMENTS`. It runs build/lint/test itself; your own test runs do not count.
- Exit 2: evidence failed. Read the log tail in the report, fix, commit, rerun.
- Exit 1: open findings. For each one, do one of these:
  - Fix it, then `honest respond $ARGUMENTS <ID> fixed -m "<what you changed, where>"`.
  - Dispute it only when you are confident the reviewer is wrong:
    `honest respond $ARGUMENTS <ID> disputed -m "<specific reason, citing the ticket or code>"`.
    Never dispute just to avoid work, and never say "out of scope" for something an AC asks for.
    The reviewer re-judges, and if it disagrees the dispute goes to the owner with your reason on record.
  - Then commit and rerun `honest review $ARGUMENTS`.
- Exit 3: disputes are escalated to the owner. Stop arguing; fix anything still open, then go to step 4.
- Exit 0: gate passed.

Never edit `.honest.toml`, anything under `~/.honest/`, or try to bypass the hook. Never run `honest rule`.

## 4. Open the PR
- Gate passed: `gh pr create` with a description listing each AC and the test that proves it.
- Gate `needs_owner`: `gh pr create --draft`, and list every escalated dispute (ID, finding, your reason)
  in a "Disputes awaiting owner" section. Tell the user the PR needs their ruling (DISPUTES.md path from the report).
