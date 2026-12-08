import json
import os

from conftest import sh
from honest import cli, evidence
from honest.config import load
from honest.ledger import Ledger


def bash(cmd, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": str(cwd)}


def save_ledger(repo, status_sha, evidence_passed=True, escalated=False):
    from honest.ledger import ESCALATED, Finding
    led = Ledger("PROJ-1", round=1, reviewed_sha=status_sha, evidence_passed=evidence_passed)
    if escalated:
        led.add(Finding("Q1", "quality", "major", "KISS", "x", status=ESCALATED))
    led.save(cli.run_dir(repo, "PROJ-1") / "ledger.json")


def test_pr_blocked_without_review(repo):
    assert "No review" in cli.hook_decision(bash("gh pr create --fill", repo))


def test_pr_allowed_when_gate_passes(repo):
    save_ledger(repo, evidence.head_sha(repo))
    assert cli.hook_decision(bash("gh pr create --fill", repo)) is None


def test_new_commit_invalidates_gate(repo):
    save_ledger(repo, evidence.head_sha(repo))
    (repo / "app.py").write_text("x = 3\n")
    sh(repo, "git", "commit", "-qam", "sneaky")
    assert "stale" in cli.hook_decision(bash("gh pr create", repo))


def test_escalations_allow_only_draft(repo):
    save_ledger(repo, evidence.head_sha(repo), escalated=True)
    assert "--draft" in cli.hook_decision(bash("gh pr create --fill", repo))
    assert cli.hook_decision(bash("gh pr create --draft --fill", repo)) is None
    assert cli.hook_decision(bash("gh pr ready", repo)) is not None


def test_claude_cannot_rule_or_tamper(repo):
    assert cli.hook_decision(bash("honest rule PROJ-1 Q1 overrule -m x", repo))
    assert cli.hook_decision(bash("echo {} > ~/.honest/runs/app/PROJ-1/ledger.json", repo))
    assert cli.hook_decision(bash("sed -i '' s/x/y/ .honest.toml", repo))
    assert cli.hook_decision(bash("cat ~/.honest/runs/app/PROJ-1/DISPUTES.md", repo)) is None
    edit = {"tool_name": "Edit", "tool_input": {"file_path": str(repo / ".honest.toml")}}
    assert cli.hook_decision(edit)
    assert cli.hook_decision(bash("git status", repo)) is None


def test_hook_prints_deny_json(repo, monkeypatch, capsys):
    import io
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(bash("gh pr create", repo))))
    cli.cmd_hook(None)
    out = json.loads(capsys.readouterr().out)
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny"


def test_evidence_stops_at_first_failure_and_detects_tree_changes(repo, tmp_path):
    cfg = load(repo)
    cfg.evidence = {"lint": "true", "test": "echo boom; exit 3", "build": "true"}
    ev = evidence.collect(repo, cfg, tmp_path / "ev", needs_screenshots=False)
    assert not ev.passed and [s.name for s in ev.steps] == ["lint", "test"]
    assert "boom" in ev.steps[-1].tail

    cfg.evidence = {"test": "echo y > app.py"}
    ev = evidence.collect(repo, cfg, tmp_path / "ev2", needs_screenshots=False)
    assert not ev.passed and ev.steps[-1].name == "clean-tree"


def test_designs_require_screenshots(repo, tmp_path):
    cfg = load(repo)
    ev = evidence.collect(repo, cfg, tmp_path / "ev", needs_screenshots=True)
    assert not ev.passed and "screenshots is not set" in ev.steps[-1].tail
    cfg.screenshots = 'printf x > "$HONEST_SCREENSHOT_DIR/home.png"'
    ev = evidence.collect(repo, cfg, tmp_path / "ev2", needs_screenshots=True)
    assert ev.passed and [os.path.basename(p) for p in ev.screenshots] == ["home.png"]
