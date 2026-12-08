"""Run the local reviewers and turn their output into ledger updates, after checking it against the diff."""
import json
import re
from pathlib import Path

from . import llm
from .config import CONFIG_NAME, Config
from .evidence import Evidence
from .jira import Ticket
from .ledger import Finding, Ledger

PROMPTS = Path(__file__).parent / "prompts"

FINDING = {
    "type": "object",
    "properties": {
        "severity": {"enum": ["blocker", "major", "minor"]},
        "rule": {"enum": ["AC", "YAGNI", "KISS", "RISK", "TEST", "DESIGN"]},
        "file": {"type": "string", "description": "Path from the diff (or screenshot filename for DESIGN)"},
        "line": {"type": "integer", "description": "Line number in the new file, 0 if unknown"},
        "evidence": {"type": "string", "description": "Exact lines copied from the diff (or what you see, for DESIGN)"},
        "problem": {"type": "string", "description": "One or two sentences: what is wrong and why it matters"},
        "fix": {"type": "string", "description": "Concrete change to make"},
    },
    "required": ["severity", "rule", "file", "evidence", "problem", "fix"],
}
# Design findings: gemma4 emits keys alphabetically, so these names read in a sensible order that way too.
DESIGN_FINDING = {
    "type": "object",
    "properties": {
        "difference": {"type": "string", "description": "What the screenshot shows vs what the design shows"},
        "file": {"type": "string", "description": "Screenshot filename"},
        "fix": {"type": "string", "description": "Concrete change to make"},
        "severity": {"enum": ["blocker", "major", "minor"]},
    },
    "required": ["difference", "file", "fix", "severity"],
}
VERDICT = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "verdict": {"enum": ["resolved", "withdrawn", "still_present"]},
        "note": {"type": "string"},
    },
    "required": ["id", "verdict", "note"],
}
AC_COVERAGE = {
    "type": "object",
    "properties": {
        "ac": {"type": "integer"},
        "status": {"enum": ["met", "partial", "not_met"]},
        "tests": {"type": "array", "items": {"type": "string"}},
        "note": {"type": "string"},
    },
    "required": ["ac", "status", "tests", "note"],
}


def schema(reviewer: str) -> dict:
    props = {"findings": {"type": "array", "items": DESIGN_FINDING if reviewer == "design" else FINDING}}
    if reviewer == "requirements":
        props = {"ac_coverage": {"type": "array", "items": AC_COVERAGE}, **props}
    return {"type": "object", "properties": props, "required": list(props)}


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def diff_body(diff: str) -> str:
    """Code lines of the diff without +/- markers, whitespace-collapsed, for quote matching."""
    lines = [l[1:] for l in diff.splitlines()
             if l[:1] in "+- " and not l.startswith(("+++", "---"))]
    return _norm(" ".join(lines))


def quote_in_diff(quote: str, body: str) -> bool:
    parts = [_norm(re.sub(r"^[+-]", "", l.strip())) for l in quote.splitlines()]
    parts = [p for p in parts if len(p) > 3]
    return bool(parts) and all(p in body for p in parts)


def changed_lines(diff: str) -> int:
    return sum(1 for l in diff.splitlines() if l[:1] in "+-" and not l.startswith(("+++", "---")))


def derived_checks(cfg: Config, diff: str, files: list[str]) -> list[Finding]:
    out = []
    if CONFIG_NAME in files:
        out.append(Finding("CONFIG", "pipeline", "blocker", "RISK",
                           f"The diff modifies {CONFIG_NAME}, which defines how this PR is judged.",
                           f"Revert {CONFIG_NAME}; ask the owner to change it in a separate PR.",
                           file=CONFIG_NAME, derived=True, disputable=False))
    n = changed_lines(diff)
    if n > cfg.max_diff_lines:
        out.append(Finding("SIZE", "pipeline", "blocker", "KISS",
                           f"{n} changed lines exceeds the {cfg.max_diff_lines}-line limit; too large to review safely.",
                           "Split into smaller PRs, or remove anything the ticket does not need.", derived=True))
    return out


def ac_findings(ticket: Ticket, coverage: list[dict], cfg: Config, files: list[str]) -> list[Finding]:
    by_ac = {c.get("ac"): c for c in coverage}
    tests_in_diff = {f for f in files if cfg.is_test_file(f)}
    out = []
    for i, ac in enumerate(ticket.acs, 1):
        c = by_ac.get(i, {"status": "not_met", "tests": [], "note": "Reviewer did not assess this AC."})
        if c["status"] != "met":
            out.append(Finding(f"AC{i}", "requirements", "blocker", "AC",
                               f"AC{i} is {c['status']}: \"{ac}\". {c['note']}", "Implement the AC fully.", derived=True))
        paths = [t.split("::")[0].strip() for t in c.get("tests", [])]  # accept pytest-style node ids
        tests = [t for t in paths if t and any(t.endswith(f) or f.endswith(t) for f in tests_in_diff)]
        if not tests:
            out.append(Finding(f"AC{i}-TEST", "requirements", "blocker", "TEST",
                               f"No added or changed test in the diff covers AC{i}: \"{ac}\".",
                               "Add a test that fails without the change and passes with it.", derived=True))
    return out


def _describe(f: Finding) -> str:
    reply = f' Agent says ({f.status}): "{f.rebuttal()}"' if f.status != "open" else " Agent has not responded."
    where = f" {f.file}:{f.line}" if f.file else ""
    return f"- {f.id} [{f.severity}/{f.rule}]{where} {f.problem} Quoted: `{f.evidence.strip()[:300]}`.{reply}"


def _prompt(ticket: Ticket, ev: Evidence, diff: str, sections: list[tuple[str, str]]) -> str:
    acs = "\n".join(f"AC{i}: {a}" for i, a in enumerate(ticket.acs, 1))
    parts = [
        f"# Jira ticket {ticket.key}: {ticket.summary}",
        "## Description", ticket.description.strip() or "(empty)",
        "## Acceptance criteria", acs,
        "## Evidence (commands run by the pipeline, not reported by the agent)", ev.summary(),
    ]
    for title, body in sections:
        parts += [f"## {title}", body]
    parts += ["## Diff", f"```diff\n{diff}\n```"]
    return "\n\n".join(parts)


def _call(cfg: Config, reviewer: str, system: str, user: str, fmt: dict, images: list[str] | None = None) -> dict:
    last = None
    for _ in range(2):  # one retry for malformed JSON
        try:
            # gemma4's implicit reasoning loops on image comparisons until the token cap; it answers well without it.
            think = False if reviewer == "design" else None
            return llm.chat(cfg.ollama_url, cfg.models[reviewer], system, user, fmt, cfg.num_ctx, images, think)
        except ValueError as e:
            last = e
    raise SystemExit(f"{reviewer} reviewer ({cfg.models[reviewer]}) failed: {last}")


VERIFY_TASK = (
    "TASK: verify ONLY the findings listed below against the current diff. Return one verdict per finding id. "
    "Do not raise new findings in this step."
)


def verify(cfg, ticket, ev, diff, body, ledger, reviewer, system, images, out_dir) -> None:
    """Close findings whose quoted code is gone; ask the reviewer about the rest in a focused call."""
    for f in ledger.active(reviewer):
        if reviewer != "design" and f.evidence and not quote_in_diff(f.evidence, body):
            ledger.judge(f.id, "resolved", "Quoted code is no longer in the diff.", "pipeline")
    pending = ledger.active(reviewer)
    if not pending:
        return
    ids = [f.id for f in pending]
    fmt = {"type": "object", "required": ["verdicts"], "properties": {"verdicts": {
        "type": "array", "items": {**VERDICT, "properties": {**VERDICT["properties"], "id": {"enum": ids}}}}}}
    user = _prompt(ticket, ev, diff, [("Findings to verify", "\n".join(_describe(f) for f in pending))])
    result = _call(cfg, reviewer, system + "\n\n" + VERIFY_TASK, user, fmt, images)
    (out_dir / f"{reviewer}-verify.json").write_text(json.dumps(result, indent=2))
    verdicts = [v for v in result.get("verdicts", []) if v["id"] in ids]
    for v in verdicts:
        ledger.judge(v["id"], v["verdict"], v.get("note", ""), reviewer)
    answered = {v["id"] for v in verdicts}
    for fid in ids:  # silence is not approval (judge ignores findings already closed or escalated)
        if fid not in answered:
            ledger.judge(fid, "still_present", "Reviewer gave no verdict; assumed still present.", reviewer)


def run(cfg: Config, ticket: Ticket, ev: Evidence, diff: str, files: list[str],
        ledger: Ledger, out_dir: Path) -> list[str]:
    """One review round. Mutates the ledger; returns notes about discarded model output."""
    notes = []
    derived = derived_checks(cfg, diff, files)
    if any(f.id == "SIZE" for f in derived):
        # Too big to fit the reviewers' context honestly: keep prior AC findings as they are.
        derived += [f for f in ledger.findings.values() if f.derived and f.id.startswith("AC") and f.status != "closed"]
        ledger.sync_derived(derived)
        return ["Diff exceeds the size limit; model reviewers were skipped."]

    body = diff_body(diff)
    reviewers = ["requirements", "quality"] + (["design"] if ticket.designs else [])
    persona = (PROMPTS / "_persona.md").read_text()
    for reviewer in reviewers:
        system = persona + "\n\n" + (PROMPTS / f"{reviewer}.md").read_text()
        images, images_note = None, ""
        if reviewer == "design":
            images = ticket.designs + ev.screenshots
            images_note = "\n\nImages in order: " + ", ".join(
                [f"DESIGN {Path(p).name}" for p in ticket.designs] + [f"SCREENSHOT {Path(p).name}" for p in ev.screenshots])
        verify(cfg, ticket, ev, diff, body, ledger, reviewer, system, images, out_dir)
        known = [f for f in ledger.findings.values() if f.reviewer == reviewer and f.status != "closed"]
        disputes = [f for f in ledger.findings.values() if f.reviewer == reviewer and f.derived and f.status == "disputed"]
        sections = [("Already reported (do not repeat these)", "\n".join(_describe(f) for f in known) or "(none)")]
        if disputes:
            sections.append(("Agent disputes about your AC assessment (weigh them honestly)",
                             "\n".join(_describe(f) for f in disputes)))
        user = _prompt(ticket, ev, diff, sections) + images_note
        result = _call(cfg, reviewer, system, user, schema(reviewer), images)
        (out_dir / f"{reviewer}.json").write_text(json.dumps(result, indent=2))

        shots = {Path(p).name for p in ev.screenshots}
        seen = {_norm(f.evidence) for f in known if f.evidence}
        for raw in result.get("findings", []):
            if reviewer == "design":
                raw = {**raw, "rule": "DESIGN", "problem": raw["difference"], "evidence": raw["difference"]}
            ok = raw["file"] in shots if reviewer == "design" else quote_in_diff(raw.get("evidence", ""), body)
            if not ok:
                notes.append(f"Discarded {reviewer} finding (evidence not found): {raw.get('problem', '')[:120]}")
                continue
            if reviewer == "requirements" and (raw["rule"] == "TEST" or cfg.is_test_file(raw.get("file", ""))):
                # AC test coverage comes only from ac_coverage (AC<n>-TEST); test quality is the quality reviewer's.
                notes.append(f"Discarded requirements finding about tests (covered by AC checks): {raw['problem'][:120]}")
                continue
            if reviewer != "design" and _norm(raw["evidence"]) in seen:
                continue  # same code already flagged
            seen.add(_norm(raw["evidence"]))
            ledger.add(Finding(ledger.next_id(reviewer), reviewer, raw["severity"], raw["rule"], raw["problem"],
                               raw.get("fix", ""), raw.get("file", ""), raw.get("line", 0) or 0, raw.get("evidence", "")))
        if reviewer == "requirements":
            derived += ac_findings(ticket, result.get("ac_coverage", []), cfg, files)

    ledger.sync_derived(derived)
    return notes

