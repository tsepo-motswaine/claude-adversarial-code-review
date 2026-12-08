from honest.jira import adf_to_text, extract_acs, parse_issue

ADF = {"type": "doc", "content": [
    {"type": "paragraph", "content": [{"type": "text", "text": "Users need to export."}]},
    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Acceptance Criteria"}]},
    {"type": "orderedList", "content": [
        {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "CSV has headers"}]}]},
        {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Empty list returns 204"}]}]},
    ]},
    {"type": "heading", "attrs": {"level": 2}, "content": [{"type": "text", "text": "Notes"}]},
    {"type": "paragraph", "content": [{"type": "text", "text": "not an AC"}]},
]}


def test_adf_acs_stop_at_next_heading():
    assert extract_acs(adf_to_text(ADF)) == ["CSV has headers", "Empty list returns 204"]


def test_plain_text_acs_with_numbering():
    text = "Intro\nAcceptance criteria:\nAC1: login works\n2) logout works\n\n# Out of scope\nSSO"
    assert extract_acs(text) == ["login works", "logout works"]


def test_parse_issue_downloads_only_images(tmp_path):
    issue = {"key": "PROJ-1", "fields": {"summary": "Export", "description": ADF, "attachment": [
        {"filename": "design.png", "mimeType": "image/png", "content": "u1"},
        {"filename": "spec.pdf", "mimeType": "application/pdf", "content": "u2"}]}}
    t = parse_issue(issue, "", tmp_path, lambda url: b"png")
    assert [p.split("/")[-1] for p in t.designs] == ["design.png"]
    assert t.acs == ["CSV has headers", "Empty list returns 204"]


def test_ac_custom_field_without_heading(tmp_path):
    issue = {"key": "PROJ-1", "fields": {"summary": "s", "description": None, "customfield_1": "- one\n- two"}}
    assert parse_issue(issue, "customfield_1", tmp_path, None).acs == ["one", "two"]
