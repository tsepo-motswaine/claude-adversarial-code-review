import pytest

from honest.ledger import CLOSED, DISPUTED, ESCALATED, FIXED, OPEN, Finding, Ledger


def ledger_with(fid="Q1", **kw):
    led = Ledger("PROJ-1", round=1, reviewed_sha="abc", evidence_passed=True)
    led.add(Finding(fid, "quality", "major", "KISS", "too clever", **kw))
    return led


def test_fix_verified_closes():
    led = ledger_with()
    led.respond("Q1", FIXED, "simplified")
    led.judge("Q1", "resolved", "ok", "quality")
    assert led.findings["Q1"].status == CLOSED
    assert led.gate("abc")[0] == "pass"


def test_fix_not_verified_reopens():
    led = ledger_with()
    led.respond("Q1", FIXED, "simplified")
    led.judge("Q1", "still_present", "no it is not", "quality")
    assert led.findings["Q1"].status == OPEN


def test_upheld_dispute_escalates_and_owner_uphold_forbids_new_dispute():
    led = ledger_with()
    led.respond("Q1", DISPUTED, "it is fine")
    led.judge("Q1", "still_present", "it is not", "quality")
    assert led.findings["Q1"].status == ESCALATED
    assert led.gate("abc")[0] == "needs_owner"
    led.rule("Q1", "uphold", "fix it")
    with pytest.raises(SystemExit):
        led.respond("Q1", DISPUTED, "again")


def test_withdrawn_dispute_closes():
    led = ledger_with()
    led.respond("Q1", DISPUTED, "the ticket asks for it")
    led.judge("Q1", "withdrawn", "fair", "quality")
    assert led.findings["Q1"].status == CLOSED


def test_gate_requires_review_of_current_head_and_rereview_of_responses():
    led = ledger_with()
    assert led.gate("other")[0] == "stale"
    led.respond("Q1", FIXED, "done")
    assert led.gate("abc")[0] == "stale"


def test_respond_needs_reason_and_rejects_undisputable():
    led = ledger_with(disputable=False)
    with pytest.raises(SystemExit):
        led.respond("Q1", FIXED, " ")
    with pytest.raises(SystemExit):
        led.respond("Q1", DISPUTED, "nope")


def test_stale_findings_escalate_after_max_rounds():
    led = ledger_with()
    led.round = 3
    led.escalate_stale(3)
    assert led.findings["Q1"].status == ESCALATED


def test_derived_findings_close_and_reopen():
    led = Ledger("PROJ-1", round=1)
    size = lambda: Finding("SIZE", "pipeline", "blocker", "KISS", "big", derived=True)
    led.sync_derived([size()])
    assert led.findings["SIZE"].status == OPEN
    led.sync_derived([])
    assert led.findings["SIZE"].status == CLOSED
    led.sync_derived([size()])
    assert led.findings["SIZE"].status == OPEN


def test_disputed_derived_finding_still_present_escalates():
    led = Ledger("PROJ-1", round=1)
    led.sync_derived([Finding("AC1-TEST", "requirements", "blocker", "TEST", "no test", derived=True)])
    led.respond("AC1-TEST", DISPUTED, "existing test covers it")
    led.sync_derived([Finding("AC1-TEST", "requirements", "blocker", "TEST", "no test", derived=True)])
    assert led.findings["AC1-TEST"].status == ESCALATED


def test_roundtrip(tmp_path):
    led = ledger_with()
    led.save(tmp_path / "l.json")
    assert Ledger.load(tmp_path / "l.json", "PROJ-1").findings["Q1"].problem == "too clever"
