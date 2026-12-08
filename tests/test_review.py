from honest.config import Config
from honest.jira import Ticket
from honest.review import ac_findings, derived_checks, diff_body, quote_in_diff

DIFF = """diff --git a/src/export.py b/src/export.py
--- a/src/export.py
+++ b/src/export.py
@@ -1,3 +1,5 @@
 def export(rows):
-    return ""
+    out = ",".join(rows[0].keys())
+    return   out
"""


def test_quote_must_exist_in_diff():
    body = diff_body(DIFF)
    assert quote_in_diff('+    out = ",".join(rows[0].keys())\nreturn out', body)
    assert not quote_in_diff("rows.sort()", body)
    assert not quote_in_diff("", body)


def test_ac_needs_met_status_and_a_test_in_the_diff():
    cfg = Config()
    ticket = Ticket("PROJ-1", "s", "", ["headers", "204 when empty"])
    files = ["src/export.py", "tests/test_export.py"]
    coverage = [
        {"ac": 1, "status": "met", "tests": ["tests/test_export.py"], "note": ""},
        {"ac": 2, "status": "met", "tests": ["tests/test_old.py"], "note": ""},  # test not in diff
    ]
    ids = {f.id for f in ac_findings(ticket, coverage, cfg, files)}
    assert ids == {"AC2-TEST"}
    node_id = [{"ac": 1, "status": "met", "tests": ["tests/test_export.py::T::test_x"], "note": ""}]
    assert not ac_findings(Ticket("P-1", "s", "", ["a"]), node_id, cfg, files)


def test_unassessed_ac_is_not_met():
    ids = {f.id for f in ac_findings(Ticket("P-1", "s", "", ["a"]), [], Config(), [])}
    assert ids == {"AC1", "AC1-TEST"}


def test_config_change_and_size_are_blockers():
    cfg = Config(max_diff_lines=1)
    found = {f.id: f for f in derived_checks(cfg, DIFF, [".honest.toml"])}
    assert set(found) == {"CONFIG", "SIZE"}
    assert not found["CONFIG"].disputable


def test_verify_auto_resolves_gone_code_and_treats_silence_as_still_present(monkeypatch, tmp_path):
    from honest import review
    from honest.evidence import Evidence
    from honest.ledger import CLOSED, ESCALATED, Finding, Ledger
    led = Ledger("P-1", round=2)
    led.add(Finding("Q1", "quality", "minor", "KISS", "gone", evidence="rows.sort()", status="fixed"))
    led.add(Finding("Q2", "quality", "major", "RISK", "still", evidence="return   out", status="disputed"))
    calls = []
    monkeypatch.setattr(review.llm, "chat", lambda *a, **k: calls.append(a) or {"verdicts": []})
    ticket = Ticket("P-1", "s", "", ["a"])
    review.verify(Config(), ticket, Evidence("sha"), DIFF, diff_body(DIFF), led, "quality", "sys", None, tmp_path)
    assert led.findings["Q1"].status == CLOSED          # quoted code no longer in diff
    assert led.findings["Q2"].status == ESCALATED       # no verdict on a dispute = upheld
    assert len(calls) == 1 and "Q1" not in calls[0][4]  # only pending finding sent to the model


def test_requirements_findings_about_tests_are_dropped(monkeypatch, tmp_path):
    from honest import review
    from honest.evidence import Evidence
    from honest.ledger import Ledger
    dup = {"severity": "blocker", "rule": "AC", "file": "tests/test_export.py", "evidence": "return   out",
           "problem": "no test for AC1", "fix": "add test"}
    yagni = {**dup, "rule": "YAGNI", "file": "src/export.py", "problem": "unused option"}
    replies = {"requirements": {"findings": [dup, yagni], "ac_coverage": [{"ac": 1, "status": "met", "tests": [], "note": ""}]},
               "quality": {"findings": []}}
    monkeypatch.setattr(review.llm, "chat", lambda url, model, system, *a, **k:
                        replies["requirements" if "Jira ticket asks" in system else "quality"])
    led = Ledger("P-1", round=1)
    notes = review.run(Config(), Ticket("P-1", "s", "", ["a"]), Evidence("sha"), DIFF,
                       ["src/export.py", "tests/test_export.py"], led, tmp_path)
    assert {f.id for f in led.findings.values()} == {"R1", "AC1-TEST"}
    assert led.findings["R1"].rule == "YAGNI" and any("about tests" in n for n in notes)
