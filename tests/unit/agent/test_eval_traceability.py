"""Eval runs are traceable to a commit: git state, dirty-tree refusal, report sources."""

import importlib.util
import subprocess
import sys
from pathlib import Path

import pytest

from tests.unit.agent.test_eval_runner import run_eval

REPORT = Path(__file__).parents[3] / "eval" / "report.py"
spec = importlib.util.spec_from_file_location("eval_report", REPORT)
assert spec is not None and spec.loader is not None
report = importlib.util.module_from_spec(spec)
sys.modules["eval_report"] = report
spec.loader.exec_module(report)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    def git(*args: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)

    git("init")
    (tmp_path / "code.py").write_text("x = 1\n")
    git("add", ".")
    git("commit", "-m", "first")
    return tmp_path


def test_git_state_ignores_eval_results_but_not_code(repo: Path) -> None:
    commit, dirty = run_eval.git_state(repo)
    assert len(commit) >= 7 and dirty is False

    (repo / "eval" / "results").mkdir(parents=True)
    (repo / "eval" / "results" / "run.jsonl").write_text("{}")
    assert run_eval.git_state(repo) == (commit, False)  # the next model can run

    (repo / "code.py").write_text("x = 2\n")
    assert run_eval.git_state(repo) == (commit, True)


def test_dirty_tree_is_refused_before_anything_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(run_eval, "git_state", lambda: ("abc1234", True))
    monkeypatch.setattr(run_eval, "RESULTS_DIR", tmp_path / "results")

    assert run_eval.main([]) == 2

    assert "--allow-dirty" in capsys.readouterr().err
    assert not (tmp_path / "results").exists()


def test_report_warns_only_when_the_commits_differ() -> None:
    a, b = [{"git_commit": "aaa1111", "dirty": False}], [{"git_commit": "bbb2222", "dirty": True}]

    assert report.commit_warning({("m1", "v2"): a, ("m2", "v2"): a}) == ""
    warning = report.commit_warning({("m1", "v2"): a, ("m2", "v2"): b, ("m3", "v2"): [{}]})
    assert all(text in warning for text in ("aaa1111", "bbb2222 (dirty)", "unknown"))
