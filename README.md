# honest

Local Ollama reviewers that keep Claude Code honest. Before a human sees a PR, Claude's change is checked
against the Jira ticket's requirements, ACs and designs, under the rules senior engineers care about:
**short and simple (KISS)**, **only what was asked (YAGNI)**, **follow the designs**, and **nothing that pages
someone at 3am**.

## Principle: Claude is never the source of truth for what it is judged on

| What | Comes from | Not from |
|---|---|---|
| Requirements and ACs | Jira REST API, fetched by the pipeline | Claude's summary of the ticket |
| "It works" | build/lint/test run by the pipeline at a clean, committed HEAD | Claude saying tests pass |
| Findings | local models, and every quoted line is checked against the diff | (hallucinated findings are dropped) |
| A finding is fixed | the reviewer re-verifies it next round | Claude marking it fixed |
| A dispute is valid | the reviewer withdraws it, or **you** rule on it | Claude insisting |
| PR may open | `honest gate` via a Claude Code hook on `gh pr create` | Claude deciding it's ready |

## Flow

```
Claude commits ─► honest review PROJ-123
                   1. fetch ticket (summary, description, ACs, image attachments = designs)
                   2. evidence: [evidence] commands (+ screenshots if designs) ─ fail ► exit 2, no review
                   3. reviewers (one at a time, all local):
                        requirements  gpt-oss:20b   AC met? which test proves it? YAGNI / scope drift
                        quality       gpt-oss:20b   KISS, production risk, weak tests
                        design        gemma4:12b    screenshots vs Jira designs (only if designs)
                   4. checks in code: quote-in-diff, every AC has a test in the diff,
                      PR size limit, .honest.toml untouched
                   5. ledger: verify last round's fixes/disputes, add new findings
                  ◄─ report: exit 0 pass | 1 findings | 2 evidence failed | 3 needs owner
Claude: fix + `honest respond .. fixed`  or  `honest respond .. disputed -m "why"`, commit, repeat
```

A finding Claude disputes goes back to its reviewer. If the reviewer withdraws it, it closes. If the reviewer
upholds it, it **escalates to you**: it is written to `~/.honest/runs/<repo>/<TICKET>/DISPUTES.md` with the full
back-and-forth, and you get a macOS notification. Findings still open after `max_rounds` escalate too. While
disputes are pending Claude can only open a **draft** PR.

You rule from your own terminal (it refuses non-interactive shells, and the hook blocks Claude from running it):

```sh
honest rule PROJ-123 Q2 overrule -m "Retry is handled by the caller"   # closes it
honest rule PROJ-123 Q2 uphold   -m "Fix it"                           # reopens it, can't be disputed again
```

## Setup

```sh
# 1. Install the CLI
uv tool install --editable /path/to/claude-adversarial-code-review

# 2. Jira credentials (API token from id.atlassian.com → Security → API tokens)
export JIRA_EMAIL=you@company.com
export JIRA_BASE_URL=https://your-site.atlassian.net
security add-generic-password -s honest-jira -a "$JIRA_EMAIL" -w    # prompts for the token
#   (or export JIRA_API_TOKEN)

# 3. Models
ollama pull gpt-oss:20b && ollama pull gemma4:12b

# 4. In each repo to review
cp examples/.honest.toml /path/to/repo/.honest.toml   # set your evidence commands, commit it on main

# 5. Claude Code: skill + hook
cp -r claude/skills/ready-pr ~/.claude/skills/
#   merge claude/settings.snippet.json into ~/.claude/settings.json (or the repo's .claude/settings.json)
```

Then in Claude Code: `/ready-pr PROJ-123`.

Ticket requirements: ACs under an **Acceptance Criteria** heading in the description (or set `[jira].ac_field`).
Designs are the ticket's image attachments. A ticket without ACs is refused, because there is nothing to
review against.

## Commands

| Command | Who | Does |
|---|---|---|
| `honest review KEY` | Claude | evidence + one review round, prints the report |
| `honest respond KEY ID fixed\|disputed -m ".."` | Claude | answer an open finding (reason required) |
| `honest status KEY` | anyone | gate status for current HEAD + findings |
| `honest rule KEY ID overrule\|uphold -m ".."` | you | settle an escalated dispute |
| `honest hook` | Claude Code | PreToolUse hook: gates `gh pr create/ready`, protects state and config |

Run artifacts per round (evidence logs, screenshots, diff, raw model output, report) are in
`~/.honest/runs/<repo>/<TICKET>/round-N/`.

## Development

```sh
uv run pytest -q                 # unit tests: ledger, hook, evidence, quote checks, Jira parsing
uv run python scripts/smoke.py   # live 2-round run against your Ollama models; no Jira needed
```

The smoke test plants an unrequested plugin registry (YAGNI) and an untested error-case AC, then plays
Claude: it fixes the YAGNI and makes a bogus dispute about the missing test. Expected end state:
`needs_owner` with only `AC2-TEST` escalated.

## Known limits

- The hook's Bash protection is pattern-based. It stops the obvious ways Claude might edit state or config,
  not a determined bypass. The commit-bound gate, which re-runs evidence itself, is the real guarantee.
- Figma links in tickets are not fetched; attach design images to the ticket.
- Reviewers run one at a time (on 24 GB RAM the models don't fit together); a round takes about 1 to 3 minutes.
