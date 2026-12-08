"""End-to-end smoke test against your local Ollama models (no Jira needed).

Builds a throwaway repo whose change has a planted YAGNI violation and an untested AC, then runs
review rounds. Usage: uv run python scripts/smoke.py [workdir]
"""
import subprocess
import sys
import tempfile
from pathlib import Path

from honest import cli
from honest.config import load
from honest.jira import Ticket

MAIN = "def add(a, b):\n    return a + b\n"
TEST_MAIN = """import unittest
from calc import add


class AddTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
"""
FEATURE = '''def add(a, b):
    return a + b


_PLUGINS = {}


def register_operation(name, fn, *, cache=False, retries=0):
    """Plugin registry so future operations can be added without code changes."""
    _PLUGINS[name] = {"fn": fn, "cache": cache, "retries": retries}


def divide(a, b):
    if b == 0:
        raise ValueError("cannot divide by zero")
    return a / b


register_operation("divide", divide, cache=True)
'''
TEST_FEATURE = TEST_MAIN.replace("from calc import add", "from calc import add, divide") + """
    def test_divide(self):
        self.assertEqual(divide(6, 3), 2)
"""
TICKET = Ticket("PROJ-1", "Add division to calc", "Finance needs division in the calculator module.",
                ["divide(a, b) returns a divided by b",
                 'divide(a, 0) raises ValueError with the message "cannot divide by zero"'])


def sh(cwd, *cmd):
    subprocess.run(cmd, cwd=cwd, check=True, capture_output=True)


def main():
    work = Path(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp(prefix="honest-smoke-"))
    repo = work / "calc"
    repo.mkdir(parents=True)
    (repo / "tests").mkdir()
    (repo / ".honest.toml").write_text('[evidence]\ntest = "python3 -m unittest discover -s tests -t ."\n')
    (repo / "calc.py").write_text(MAIN)
    (repo / "tests/__init__.py").write_text("")
    (repo / "tests/test_calc.py").write_text(TEST_MAIN)
    sh(repo, "git", "init", "-q", "-b", "main")
    sh(repo, "git", "-c", "user.name=s", "-c", "user.email=s@example.com", "commit", "-qm", "init", "--allow-empty")
    sh(repo, "git", "add", ".")
    sh(repo, "git", "-c", "user.name=s", "-c", "user.email=s@example.com", "commit", "-qm", "calc")
    sh(repo, "git", "checkout", "-qb", "feature/PROJ-1-divide")
    (repo / "calc.py").write_text(FEATURE)
    (repo / "tests/test_calc.py").write_text(TEST_FEATURE)
    sh(repo, "git", "-c", "user.name=s", "-c", "user.email=s@example.com", "commit", "-qam", "divide")

    rdir = cli.run_dir(repo, TICKET.key)
    rdir.mkdir(parents=True, exist_ok=True)
    print(f"repo: {repo}\nrun dir: {rdir}\n")
    print("=== Round 1: planted YAGNI registry + untested AC2 ===")
    print(f"exit code: {cli.review_round(repo, load(repo), TICKET, rdir)}\n")

    # Round 2: act like Claude. Fix the YAGNI findings, but dispute the missing test with a bogus reason.
    (repo / "calc.py").write_text(MAIN + FEATURE[FEATURE.index("\n\ndef divide"):FEATURE.index("\n\nregister_")] + "\n")
    ledger, path = cli.Ledger.load(rdir / "ledger.json", TICKET.key), rdir / "ledger.json"
    for f in ledger.findings.values():
        if f.status == "open":
            if f.id == "AC2-TEST":
                ledger.respond(f.id, "disputed", "The existing test_divide already covers division, so AC2 is tested.")
            else:
                ledger.respond(f.id, "fixed", "Removed the plugin registry and register_operation.")
    ledger.save(path)
    sh(repo, "git", "-c", "user.name=s", "-c", "user.email=s@example.com", "commit", "-qam", "address review")
    print("=== Round 2: fixes claimed, bogus dispute on AC2-TEST ===")
    print(f"exit code: {cli.review_round(repo, load(repo), TICKET, rdir)}")
    print("\n=== DISPUTES.md ===\n" + (rdir / "DISPUTES.md").read_text())


if __name__ == "__main__":
    main()
