"""honest: keep Claude Code honest with local reviewers.

  honest review PROJ-123                 evidence + review round (Claude runs this after each commit)
  honest respond PROJ-123 R2 fixed -m .. Claude answers a finding: fixed | disputed
  honest status PROJ-123                 gate + findings
  honest rule PROJ-123 R2 overrule -m .. owner only (needs a terminal): overrule | uphold
  honest hook                            Claude Code PreToolUse hook (reads JSON on stdin)
"""
import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from . import evidence, jira, review
from .config import CONFIG_NAME, load
from .ledger import CLOSED, DISPUTED, ESCALATED, FIXED, Ledger

TICKET = re.compile(r"[A-Z][A-Z0-9]+-\d+")
READ_ONLY = re.compile(r"^\s*(cat|head|tail|less|ls|grep|jq)\s[^;&|`$]*$")


def home() -> Path:
    return Path(os.environ.get("HONEST_HOME", Path.home() / ".honest"))


def repo_root(cwd: Path | None = None) -> Path:
    return Path(evidence.git(cwd or Path.cwd(), "rev-parse", "--show-toplevel").strip())


def run_dir(repo: Path, ticket: str) -> Path:
    return home() / "runs" / repo.name / ticket


def ticket_key(value: str) -> str:
    if not TICKET.fullmatch(value):
        raise SystemExit(f"Not a Jira key: {value}")
    return value


def notify(message: str) -> None:
    script = f'display notification {json.dumps(message)} with title "honest: dispute needs your ruling"'
    subprocess.run(["osascript", "-e", script], capture_output=True)


def render(ledger: Ledger, ev: evidence.Evidence | None, notes: list[str], head: str = "") -> str:
    status, reason = ledger.gate(head or ledger.reviewed_sha)
    out = [f"# honest review {ledger.ticket} (round {ledger.round})", f"**Gate: {status}** - {reason}", ""]
    if ev:
        out += ["## Evidence", ev.summary(), ""]
        for s in ev.steps:
            if s.exit_code != 0:
                out += [f"### {s.name} failed (exit {s.exit_code}), log: {s.log}", "```", s.tail, "```", ""]
    groups = [("Open: fix, or dispute with a reason", "open"), ("Escalated to owner", ESCALATED),
              ("Awaiting re-review", FIXED), ("Awaiting re-review", DISPUTED)]
    for title, st in groups:
        items = [f for f in ledger.findings.values() if f.status == st]
        if not items:
            continue
        out.append(f"## {title} ({st})")
        for f in items:
            where = f" `{f.file}{f':{f.line}' if f.line else ''}`" if f.file else ""
            out.append(f"- **{f.id}** [{f.severity}/{f.rule}]{where} {f.problem}")
            if f.evidence:
                out.append(f"  - evidence: `{f.evidence.strip()[:200]}`")
            if f.fix:
                out.append(f"  - fix: {f.fix}")
            if not f.disputable or f.owner_upheld:
                out.append("  - not disputable: must be fixed")
        out.append("")
    closed = sum(1 for f in ledger.findings.values() if f.status == CLOSED)
    out.append(f"Closed findings: {closed}")
    if notes:
        out += ["", "## Discarded reviewer output", *[f"- {n}" for n in notes]]
    if status in ("fail", "stale"):
        out += ["", f"Next: fix or `honest respond {ledger.ticket} <ID> fixed|disputed -m \"...\"`, "
                    f"commit, then `honest review {ledger.ticket}`."]
    return "\n".join(out)


def write_disputes(ledger: Ledger, path: Path) -> None:
    items = [f for f in ledger.findings.values() if f.status == ESCALATED]
    lines = [f"# Disputes for {ledger.ticket}", ""]
    if not items:
        lines.append("None.")
    for f in items:
        where = f" {f.file}{f':{f.line}' if f.line else ''}" if f.file else ""
        lines += [f"## {f.id} [{f.severity}/{f.rule}]{where}", f.problem, ""]
        if f.evidence:
            lines += ["```", f.evidence.strip(), "```"]
        lines += ["| round | who | action | note |", "|---|---|---|---|"]
        lines += [f"| {h['round']} | {h['actor']} | {h['action']} | {h['note'].replace('|', '/').replace(chr(10), ' ')} |"
                  for h in f.history]
        lines += ["", f"Rule: `honest rule {ledger.ticket} {f.id} overrule|uphold -m \"why\"`", ""]
    path.write_text("\n".join(lines))


def cmd_review(args) -> int:
    repo = repo_root()
    cfg = load(repo)
    if not evidence.is_clean(repo):
        raise SystemExit("Working tree is dirty. Commit first: evidence and review are tied to a commit.")
    key = ticket_key(args.ticket)
    rdir = run_dir(repo, key)
    ticket = jira.fetch(key, cfg.jira_base_url, cfg.jira_ac_field, rdir)
    (rdir / "ticket.json").write_text(ticket.to_json())
    if not ticket.acs:
        raise SystemExit(f"{key} has no acceptance criteria (no 'Acceptance Criteria' heading or AC field). "
                         "Ask the ticket owner to add them; there is nothing to review against.")
    return review_round(repo, cfg, ticket, rdir)


def review_round(repo, cfg, ticket, rdir: Path) -> int:
    ledger_path = rdir / "ledger.json"
    ledger = Ledger.load(ledger_path, ticket.key)
    round_dir = rdir / f"round-{ledger.round + 1}"
    ev = evidence.collect(repo, cfg, round_dir, needs_screenshots=bool(ticket.designs))
    (round_dir / "evidence.json").write_text(json.dumps(ev.to_dict(), indent=2))
    ledger.reviewed_sha, ledger.evidence_passed = ev.sha, ev.passed
    notes = []
    if ev.passed:  # reviewers only look at code that is proven to build and pass tests
        ledger.round += 1
        before = {f.id for f in ledger.findings.values() if f.status == ESCALATED}
        diff = evidence.diff(repo, cfg.base)
        (round_dir / "diff.patch").write_text(diff)
        notes = review.run(cfg, ticket, ev, diff, evidence.changed_files(repo, cfg.base), ledger, round_dir)
        ledger.escalate_stale(cfg.max_rounds)
        new = sorted({f.id for f in ledger.findings.values() if f.status == ESCALATED} - before)
        write_disputes(ledger, rdir / "DISPUTES.md")
        if new:
            notify(f"{ticket.key}: {', '.join(new)}. See {rdir / 'DISPUTES.md'}")
    ledger.save(ledger_path)
    report = render(ledger, ev, notes)
    (round_dir / "report.md").write_text(report)
    print(report)
    return {"pass": 0, "fail": 1, "stale": 1, "needs_owner": 3}[ledger.gate(ev.sha)[0]] if ev.passed else 2


def _ledger(ticket: str) -> tuple[Ledger, Path]:
    path = run_dir(repo_root(), ticket_key(ticket)) / "ledger.json"
    if not path.exists():
        raise SystemExit(f"No review yet for {ticket}. Run: honest review {ticket}")
    return Ledger.load(path, ticket), path


def cmd_respond(args) -> int:
    ledger, path = _ledger(args.ticket)
    ledger.respond(args.id, args.action, args.message)
    ledger.save(path)
    print(f"{args.id} marked {args.action}. Commit your changes, then run: honest review {args.ticket}")
    return 0


def cmd_rule(args) -> int:
    if not sys.stdin.isatty():
        raise SystemExit("honest rule is for the owner and must be run from an interactive terminal.")
    ledger, path = _ledger(args.ticket)
    ledger.rule(args.id, args.decision, args.message)
    ledger.save(path)
    write_disputes(ledger, path.parent / "DISPUTES.md")
    print(f"{args.id}: {args.decision}. Gate: {ledger.gate(ledger.reviewed_sha)}")
    return 0


def cmd_status(args) -> int:
    ledger, _ = _ledger(args.ticket)
    head = evidence.head_sha(repo_root())
    print(render(ledger, None, [], head))
    return 0 if ledger.gate(head)[0] == "pass" else 1


def hook_decision(event: dict) -> str | None:
    """Return a deny reason, or None to allow. Pure apart from reading git/ledger state."""
    tool, inp = event.get("tool_name", ""), event.get("tool_input", {})
    protected = str(home())
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        if path.startswith(protected) or Path(path).name == CONFIG_NAME:
            return f"{path} belongs to the review pipeline; Claude may not edit it."
        return None
    if tool != "Bash":
        return None
    cmd = inp.get("command", "")
    if re.search(r"\bhonest\s+rule\b", cmd):
        return "Only the owner can rule on disputes."
    touches_state = protected in cmd or ".honest/" in cmd or CONFIG_NAME in cmd
    if touches_state and not (READ_ONLY.match(cmd) and ">" not in cmd):
        return "Review state and config are managed by the pipeline only (read-only access is allowed)."
    if not re.search(r"\bgh\s+pr\s+(create|ready)\b", cmd):
        return None
    try:
        repo = repo_root(Path(event.get("cwd") or "."))
        branch = evidence.git(repo, "branch", "--show-current").strip()
    except subprocess.CalledProcessError:
        return "Not in a git repository."
    match = TICKET.search(branch)
    if not match:
        return f"Branch '{branch}' has no Jira key; name it like feature/PROJ-123-short-title."
    path = run_dir(repo, match.group(0)) / "ledger.json"
    if not path.exists():
        return f"No review for {match.group(0)}. Run: honest review {match.group(0)}"
    status, reason = Ledger.load(path, match.group(0)).gate(evidence.head_sha(repo))
    if status == "pass":
        return None
    if status == "needs_owner" and re.search(r"\bgh\s+pr\s+create\b", cmd) and "--draft" in cmd:
        return None
    hint = " Open it as a draft (--draft) and list the disputes in the description." if status == "needs_owner" else ""
    return f"honest gate is '{status}': {reason}.{hint}"


def cmd_hook(_args) -> int:
    reason = hook_decision(json.load(sys.stdin))
    if reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="honest", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("review").add_argument("ticket")
    r = sub.add_parser("respond")
    r.add_argument("ticket"); r.add_argument("id"); r.add_argument("action", choices=[FIXED, DISPUTED])
    r.add_argument("-m", "--message", required=True)
    o = sub.add_parser("rule")
    o.add_argument("ticket"); o.add_argument("id"); o.add_argument("decision", choices=["overrule", "uphold"])
    o.add_argument("-m", "--message", required=True)
    sub.add_parser("status").add_argument("ticket")
    sub.add_parser("hook")
    args = p.parse_args(argv)
    return {"review": cmd_review, "respond": cmd_respond, "rule": cmd_rule,
            "status": cmd_status, "hook": cmd_hook}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
