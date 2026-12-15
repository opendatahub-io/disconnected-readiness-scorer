"""Tests proving run_all.py's direct call to main._run() inherits config fail-hard behavior.

run_all.py bypasses main()'s CLI dispatch and its try/except entirely -- it builds its
own SimpleNamespace and calls _run() directly (see run_all.py's process_repo()). These
tests replicate that exact call shape to prove the ValueError raised by a missing
--config path still propagates out of _run() the same way it does through main()'s own
dispatch -- see RHOAIENG-79773.
"""

import io
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from main import _run
from run_all import _parse_repos_fallback, cached_repo_matches_branch, clone_repo, load_repos


def _run_all_style_args(repo_root, config_path):
    """Mirror run_all.py's process_repo() SimpleNamespace construction exactly."""
    return SimpleNamespace(
        repo_root=str(repo_root),
        rules="all",
        report="json,markdown",
        output=[str(repo_root / "report.json"), str(repo_root / "report.md")],
        operator_path=None,
        config=config_path,
        repo_config=None,
        no_production_scope=False,
        verbose=False,
        arch_analyzer="",
    )


class TestRunAllConfigFailHard:
    def test_missing_config_path_raises_through_run_all_call_shape(self, tmp_path):
        args = _run_all_style_args(tmp_path, str(tmp_path / "nope.yaml"))

        with pytest.raises(ValueError, match="Config file not found"):
            _run(
                args,
                None,
                manifest=None,
                manifest_env_vars=None,
                operator_arch_data=None,
                log_stream=io.StringIO(),
            )


def test_metering_mapping_is_included_on_v2():
    config_path = Path(__file__).resolve().parents[1] / ".github/config/repositories.yaml"
    repos = load_repos(config_path)

    metering = next(repo for repo in repos if repo["repo"] == "ai-metering-service")
    assert metering == {
        "org": "opendatahub-io",
        "repo": "ai-metering-service",
        "target_branch": "v2",
    }


def test_fallback_parser_preserves_target_branch_mapping():
    text = "included_repositories:\n  - org/plain\n  - repo: org/metering\n    target-branch: v2\n"
    assert _parse_repos_fallback(text) == {
        "included_repositories": ["org/plain", {"repo": "org/metering", "target-branch": "v2"}]
    }


def test_clone_repo_checks_out_configured_branch(monkeypatch, tmp_path):
    run = Mock(return_value=SimpleNamespace(returncode=0, stderr=""))
    monkeypatch.setattr("run_all.subprocess.run", run)

    ok, error = clone_repo("org", "metering", tmp_path / "metering", "v2")

    assert (ok, error) == (True, "")
    assert run.call_args.args[0] == [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-tags",
        "--branch",
        "v2",
        "https://github.com/org/metering.git",
        str(tmp_path / "metering"),
    ]


def test_cached_repo_only_matches_configured_branch(tmp_path):
    repo_dir = tmp_path / "metering"
    subprocess.run(["git", "init", "-b", "main", str(repo_dir)], check=True, capture_output=True)

    assert cached_repo_matches_branch(repo_dir, None)
    assert cached_repo_matches_branch(repo_dir, "main")
    assert not cached_repo_matches_branch(repo_dir, "v2")

    subprocess.run(["git", "-C", str(repo_dir), "branch", "-m", "v2"], check=True)
    assert cached_repo_matches_branch(repo_dir, "v2")
