"""Per-repo settings from .honest.toml. Claude must not edit this file: the gate fails if it changes."""
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_NAME = ".honest.toml"


@dataclass
class Config:
    base: str = "main"
    max_rounds: int = 3
    max_diff_lines: int = 800
    test_patterns: list[str] = field(default_factory=lambda: [
        "test_", "_test.", ".test.", ".spec.", "Test.java", "Tests.java", "/tests/", "/test/", "__tests__/",
    ])
    evidence: dict[str, str] = field(default_factory=dict)  # name -> shell command, run in order
    screenshots: str = ""  # command that writes PNGs into $HONEST_SCREENSHOT_DIR
    command_timeout: int = 1800
    jira_base_url: str = ""
    jira_ac_field: str = ""
    ollama_url: str = "http://localhost:11434"
    num_ctx: int = 32768
    models: dict[str, str] = field(default_factory=lambda: {
        "requirements": "gpt-oss:20b",
        "quality": "gpt-oss:20b",
        "design": "gemma4:12b",
    })

    def is_test_file(self, path: str) -> bool:
        p = "/" + path
        return any(pat in p for pat in self.test_patterns)


def load(repo: Path) -> Config:
    path = repo / CONFIG_NAME
    if not path.exists():
        raise SystemExit(f"No {CONFIG_NAME} in {repo}. Copy examples/.honest.toml and set your evidence commands.")
    raw = tomllib.loads(path.read_text())
    cfg = Config()
    for key in ("base", "max_rounds", "max_diff_lines", "test_patterns", "command_timeout"):
        if key in raw:
            setattr(cfg, key, raw[key])
    ev = dict(raw.get("evidence", {}))
    cfg.screenshots = ev.pop("screenshots", "")
    cfg.evidence = ev
    if not cfg.evidence:
        raise SystemExit(f"{CONFIG_NAME}: [evidence] needs at least one command, e.g. test = \"npm test\"")
    jira = raw.get("jira", {})
    cfg.jira_base_url = (os.environ.get("JIRA_BASE_URL") or jira.get("base_url", "")).rstrip("/")
    cfg.jira_ac_field = jira.get("ac_field", "")
    ollama = raw.get("ollama", {})
    cfg.ollama_url = ollama.get("url", cfg.ollama_url)
    cfg.num_ctx = ollama.get("num_ctx", cfg.num_ctx)
    cfg.models.update(raw.get("models", {}))
    return cfg
