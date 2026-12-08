import subprocess
from pathlib import Path

import pytest


def sh(cwd: Path, *cmd: str) -> str:
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A git repo on branch feature/PROJ-1-thing with one commit ahead of main."""
    r = tmp_path / "app"
    r.mkdir()
    sh(r, "git", "init", "-q", "-b", "main")
    sh(r, "git", "config", "user.email", "t@example.com")
    sh(r, "git", "config", "user.name", "t")
    (r / ".honest.toml").write_text('[evidence]\ntest = "true"\n')
    (r / "app.py").write_text("x = 1\n")
    sh(r, "git", "add", ".")
    sh(r, "git", "commit", "-qm", "init")
    sh(r, "git", "checkout", "-qb", "feature/PROJ-1-thing")
    (r / "app.py").write_text("x = 2\n")
    sh(r, "git", "commit", "-qam", "change")
    monkeypatch.setenv("HONEST_HOME", str(tmp_path / "honest-home"))
    return r
