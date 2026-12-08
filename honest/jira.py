"""Fetch the ticket straight from Jira so Claude never supplies (or rephrases) its own requirements."""
import base64
import json
import os
import re
import subprocess
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path

KEYCHAIN_SERVICE = "honest-jira"


@dataclass
class Ticket:
    key: str
    summary: str
    description: str
    acs: list[str]
    designs: list[str] = field(default_factory=list)  # local image paths

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


def adf_to_text(node) -> str:
    """Flatten Atlassian Document Format to markdown-ish text (headings '# ', list items '- ')."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    kind = node.get("type")
    if kind == "text":
        return node.get("text", "")
    if kind == "hardBreak":
        return "\n"
    inner = "".join(adf_to_text(c) for c in node.get("content", []))
    if kind == "heading":
        return "#" * node.get("attrs", {}).get("level", 1) + " " + inner.strip() + "\n"
    if kind == "listItem":
        return "- " + inner.strip() + "\n"
    if kind in ("paragraph", "codeBlock", "blockquote", "rule"):
        return inner.strip() + "\n"
    if kind in ("table", "tableRow"):
        return inner + "\n"
    if kind in ("tableCell", "tableHeader"):
        return inner.strip() + " | "
    return inner


AC_HEADING = re.compile(r"^\W*(acceptance criteria|ac'?s)\W*$", re.I)
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)]|AC\s*\d+[:.)-]?)\s*")


def extract_acs(text: str) -> list[str]:
    """Lines under an 'Acceptance Criteria' heading, until the next heading."""
    acs, inside = [], False
    for line in text.splitlines():
        stripped = line.strip().lstrip("#").strip()
        if AC_HEADING.match(stripped.rstrip(":")):
            inside = True
            continue
        if inside and line.lstrip().startswith("#"):
            break
        if inside and stripped:
            acs.append(BULLET.sub("", stripped).strip())
    return [a for a in acs if a]


def _token(email: str) -> str:
    if tok := os.environ.get("JIRA_API_TOKEN"):
        return tok
    out = subprocess.run(
        ["security", "find-generic-password", "-s", KEYCHAIN_SERVICE, "-a", email, "-w"],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        raise SystemExit(
            "No Jira token. Set JIRA_API_TOKEN or store it in the keychain:\n"
            f"  security add-generic-password -s {KEYCHAIN_SERVICE} -a \"$JIRA_EMAIL\" -w"
        )
    return out.stdout.strip()


def _get(url: str, auth: str) -> bytes:
    req = urllib.request.Request(url, headers={"Authorization": f"Basic {auth}", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.read()


def fetch(key: str, base_url: str, ac_field: str, dest: Path) -> Ticket:
    email = os.environ.get("JIRA_EMAIL")
    if not base_url or not email:
        raise SystemExit("Set JIRA_EMAIL and JIRA_BASE_URL (or [jira].base_url in .honest.toml).")
    auth = base64.b64encode(f"{email}:{_token(email)}".encode()).decode()
    fields = "summary,description,attachment" + (f",{ac_field}" if ac_field else "")
    issue = json.loads(_get(f"{base_url}/rest/api/3/issue/{key}?fields={fields}", auth))
    return parse_issue(issue, ac_field, dest, lambda url: _get(url, auth))


def parse_issue(issue: dict, ac_field: str, dest: Path, download) -> Ticket:
    f = issue["fields"]
    description = adf_to_text(f.get("description"))
    acs = extract_acs(adf_to_text(f[ac_field])) if ac_field and f.get(ac_field) else []
    if ac_field and f.get(ac_field) and not acs:  # AC field without a heading: every line is an AC
        acs = [BULLET.sub("", line).strip() for line in adf_to_text(f[ac_field]).splitlines() if line.strip()]
    acs = acs or extract_acs(description)
    designs = []
    for att in f.get("attachment") or []:
        if att.get("mimeType", "").startswith("image/"):
            path = dest / "designs" / Path(att["filename"]).name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(download(att["content"]))
            designs.append(str(path))
    return Ticket(issue["key"], f.get("summary", ""), description, acs, designs)
