"""Findings across rounds. Claude can only mark findings fixed or disputed; reviewers or the owner close them.

Lifecycle:
  open --Claude fixed--> fixed --reviewer resolved--> closed
                               --still present-----> open
  open --Claude disputed--> disputed --reviewer withdraws/resolved--> closed
                                     --reviewer upholds-----------> escalated (owner rules)
  open after max_rounds --> escalated
  escalated --owner overrule--> closed   --owner uphold--> open (no further dispute allowed)
"""
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

OPEN, FIXED, DISPUTED, CLOSED, ESCALATED = "open", "fixed", "disputed", "closed", "escalated"


@dataclass
class Finding:
    id: str
    reviewer: str
    severity: str
    rule: str
    problem: str
    fix: str = ""
    file: str = ""
    line: int = 0
    evidence: str = ""
    status: str = OPEN
    derived: bool = False       # recomputed by the pipeline each round, not judged by a model
    disputable: bool = True
    owner_upheld: bool = False
    history: list[dict] = field(default_factory=list)

    def log(self, rnd: int, actor: str, action: str, note: str = "") -> None:
        self.history.append({"round": rnd, "actor": actor, "action": action, "note": note})

    def rebuttal(self) -> str:
        return next((h["note"] for h in reversed(self.history) if h["action"] in ("disputed", "fixed")), "")


@dataclass
class Ledger:
    ticket: str
    round: int = 0
    reviewed_sha: str = ""
    evidence_passed: bool = False
    findings: dict[str, Finding] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path, ticket: str) -> "Ledger":
        if not path.exists():
            return cls(ticket)
        raw = json.loads(path.read_text())
        raw["findings"] = {k: Finding(**v) for k, v in raw["findings"].items()}
        return cls(**raw)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2))

    def active(self, reviewer: str) -> list[Finding]:
        return [f for f in self.findings.values() if f.reviewer == reviewer and not f.derived
                and f.status in (OPEN, FIXED, DISPUTED)]

    def next_id(self, reviewer: str) -> str:
        prefix = reviewer[0].upper()
        n = sum(1 for k in self.findings if k.startswith(prefix) and k[1:].isdigit()) + 1
        return f"{prefix}{n}"

    def add(self, f: Finding) -> None:
        f.log(self.round, f.reviewer, "raised", f.problem)
        self.findings[f.id] = f

    def judge(self, fid: str, verdict: str, note: str, actor: str) -> None:
        """Apply a reviewer verdict: resolved | withdrawn | still_present."""
        f = self.findings.get(fid)
        if not f or f.status not in (OPEN, FIXED, DISPUTED):
            return
        if verdict in ("resolved", "withdrawn"):
            f.status = CLOSED
        elif f.status == DISPUTED:
            f.status = ESCALATED
            verdict = "upheld"
        else:
            f.status = OPEN
        f.log(self.round, actor, verdict, note)

    def sync_derived(self, current: list[Finding]) -> None:
        """Derived findings close when their condition is gone and reopen when it returns."""
        now = {f.id: f for f in current}
        for fid, f in list(self.findings.items()):
            if f.derived and fid not in now and f.status != CLOSED:
                f.status = CLOSED
                f.log(self.round, "pipeline", "resolved", "condition no longer present")
        for fid, new in now.items():
            old = self.findings.get(fid)
            if old is None:
                self.add(new)
            elif old.status == CLOSED:
                old.status, old.problem = OPEN, new.problem
                old.log(self.round, "pipeline", "reopened", new.problem)
            elif old.status == ESCALATED:
                continue
            else:
                old.problem = new.problem
                self.judge(fid, "still_present", new.problem, "pipeline")

    def escalate_stale(self, max_rounds: int) -> None:
        if self.round < max_rounds:
            return
        for f in self.findings.values():
            if f.status == OPEN:
                f.status = ESCALATED
                f.log(self.round, "pipeline", "escalated", f"still open after {max_rounds} rounds")

    def respond(self, fid: str, action: str, note: str) -> None:
        f = self.findings.get(fid)
        if not f:
            raise SystemExit(f"No finding {fid}")
        if f.status != OPEN:
            raise SystemExit(f"{fid} is {f.status}; only open findings can be answered")
        if action == DISPUTED and not f.disputable:
            raise SystemExit(f"{fid} cannot be disputed")
        if action == DISPUTED and f.owner_upheld:
            raise SystemExit(f"{fid} was upheld by the owner; it must be fixed")
        if not note.strip():
            raise SystemExit("A reason is required")
        f.status = action
        f.log(self.round, "claude", action, note)

    def rule(self, fid: str, decision: str, note: str) -> None:
        f = self.findings.get(fid)
        if not f or f.status != ESCALATED:
            raise SystemExit(f"{fid} is not escalated")
        if decision == "overrule":
            f.status = CLOSED
        else:
            f.status, f.owner_upheld = OPEN, True
        f.log(self.round, "owner", decision, note)

    def gate(self, head: str) -> tuple[str, str]:
        """Return (status, reason). status: pass | needs_owner | fail | stale."""
        if self.reviewed_sha != head:
            return "stale", f"No review for HEAD {head[:10]}. Run: honest review {self.ticket}"
        if not self.evidence_passed:
            return "fail", "Evidence (build/lint/test) failed at HEAD"
        by = lambda s: sorted(f.id for f in self.findings.values() if f.status == s)
        if by(OPEN):
            return "fail", f"Open findings: {', '.join(by(OPEN))}"
        pending = by(FIXED) + by(DISPUTED)
        if pending:
            return "stale", f"Responses not yet verified: {', '.join(pending)}. Commit and re-run review"
        if by(ESCALATED):
            return "needs_owner", f"Escalated to owner: {', '.join(by(ESCALATED))}"
        return "pass", "All findings closed and evidence passed"
