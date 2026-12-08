"""Run the repo's own build/lint/test commands. Only what the pipeline runs counts, never what Claude reports."""
import os
import subprocess
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .config import Config


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout


def head_sha(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def is_clean(repo: Path) -> bool:
    return git(repo, "status", "--porcelain") == ""


def diff(repo: Path, base: str) -> str:
    return git(repo, "diff", "--unified=5", f"{base}...HEAD")


def changed_files(repo: Path, base: str) -> list[str]:
    return [p for p in git(repo, "diff", "--name-only", f"{base}...HEAD").splitlines() if p]


@dataclass
class Step:
    name: str
    command: str
    exit_code: int
    seconds: float
    log: str
    tail: str


@dataclass
class Evidence:
    sha: str
    steps: list[Step] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.steps) and all(s.exit_code == 0 for s in self.steps)

    def summary(self) -> str:
        lines = [f"Evidence for commit {self.sha[:10]}:"]
        for s in self.steps:
            lines.append(f"- {s.name}: `{s.command}` exit={s.exit_code} ({s.seconds:.0f}s)")
        if self.screenshots:
            lines.append(f"- screenshots: {', '.join(Path(p).name for p in self.screenshots)}")
        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {**asdict(self), "passed": self.passed}


def _run(name: str, cmd: str, repo: Path, out_dir: Path, timeout: int, env: dict) -> Step:
    log = out_dir / f"{name}.log"
    start = time.time()
    try:
        proc = subprocess.run(cmd, shell=True, cwd=repo, env=env, capture_output=True, text=True, timeout=timeout)
        code, output = proc.returncode, proc.stdout + proc.stderr
    except subprocess.TimeoutExpired as e:
        code, output = 124, f"{e.stdout or ''}{e.stderr or ''}\nTIMED OUT after {timeout}s"
    log.write_text(output)
    tail = "\n".join(output.splitlines()[-60:])
    return Step(name, cmd, code, time.time() - start, str(log), tail)


def collect(repo: Path, cfg: Config, out_dir: Path, needs_screenshots: bool) -> Evidence:
    out_dir.mkdir(parents=True, exist_ok=True)
    ev = Evidence(head_sha(repo))
    env = dict(os.environ)
    for name, cmd in cfg.evidence.items():
        step = _run(name, cmd, repo, out_dir, cfg.command_timeout, env)
        ev.steps.append(step)
        if step.exit_code != 0:
            return ev  # stop at the first failure: later steps are meaningless
    if needs_screenshots:
        shots = out_dir / "screenshots"
        shots.mkdir(exist_ok=True)
        if not cfg.screenshots:
            ev.steps.append(Step("screenshots", "", 1, 0, "", "Ticket has designs but [evidence].screenshots is not set."))
            return ev
        step = _run("screenshots", cfg.screenshots, repo, out_dir, cfg.command_timeout,
                    {**env, "HONEST_SCREENSHOT_DIR": str(shots)})
        ev.screenshots = sorted(str(p) for p in shots.glob("*.png"))
        if step.exit_code == 0 and not ev.screenshots:
            step.exit_code, step.tail = 1, f"Command succeeded but wrote no PNGs to {shots}"
        ev.steps.append(step)
    # Commands must not modify the tree, or the evidence no longer matches the commit.
    if changed := git(repo, "status", "--porcelain", "--untracked-files=no"):
        ev.steps.append(Step("clean-tree", "git status --porcelain", 1, 0, "",
                             "Evidence commands changed tracked files:\n" + changed))
    return ev
