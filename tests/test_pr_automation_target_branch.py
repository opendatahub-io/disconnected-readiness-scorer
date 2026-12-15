"""Branch selection for generated disconnected readiness workflow PRs."""

import io
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from github import UnknownObjectException
from ruamel.yaml import YAML

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github" / "scripts"))

from pr_automation.config import AutomationConfig  # noqa: E402
from pr_automation.pr_creator import PRCreator  # noqa: E402
from pr_automation.repositories import RepositoryClassifier  # noqa: E402
from pr_automation.workflows import (  # noqa: E402
    SimpleWorkflowManager,
    TemplateRenderer,
    WorkflowDetector,
)


def missing_file(*args, **kwargs):
    raise UnknownObjectException(404, {"message": "Not Found"})


def test_metering_config_selects_v2_without_workflow_input():
    config = AutomationConfig()
    repo_config = config.load_repo_configs()["opendatahub-io/ai-metering-service"]
    assert repo_config["target-branch"] == "v2"

    content = TemplateRenderer(config).render_workflow_template(target_branch="v2")
    workflow = YAML(typ="safe").load(content)
    assert workflow["on"]["pull_request"]["branches"] == ["v2"]
    assert "target-branch" not in workflow["jobs"]["check"]["with"]


def test_repos_without_branch_override_keep_template_defaults():
    content = TemplateRenderer(AutomationConfig()).render_workflow_template()
    workflow = YAML(typ="safe").load(content)
    assert workflow["on"]["pull_request"]["branches"] == ["main", "master"]


def test_classifier_checks_workflow_on_v2():
    repo = Mock(full_name="opendatahub-io/ai-metering-service", archived=False)
    repo.get_contents.return_value = SimpleNamespace(decoded_content=b"existing")
    classifier = RepositoryClassifier(
        {repo.full_name}, WorkflowDetector(), {repo.full_name: {"target-branch": "v2"}}
    )

    result = classifier.classify_repository(repo)

    assert result.should_process is False
    repo.get_contents.assert_called_once_with(
        ".github/workflows/disconnected-readiness.yml", ref="v2"
    )


def test_generated_pr_uses_v2_as_base_and_source():
    repo = Mock(full_name="opendatahub-io/ai-metering-service", default_branch="main")
    repo.get_contents.side_effect = missing_file
    repo.get_branch.return_value.commit.sha = "v2-commit-sha"
    repo.get_git_ref.side_effect = missing_file
    repo.get_pulls.return_value = []
    repo.owner.login = "opendatahub-io"
    repo.create_pull.return_value = SimpleNamespace(html_url="https://example.com/pr/1", number=1)
    config = AutomationConfig()
    creator = PRCreator(config, TemplateRenderer(config), Mock())

    result = creator.create_disconnected_readiness_pr(repo, target_branch="v2")

    assert result.success is True
    repo.get_branch.assert_called_once_with("v2")
    repo.create_git_ref.assert_called_once_with("refs/heads/drs-workflow-add-v2", "v2-commit-sha")
    assert repo.create_pull.call_args.kwargs["base"] == "v2"
    workflow = YAML(typ="safe").load(repo.create_file.call_args.args[2])
    assert workflow["on"]["pull_request"]["branches"] == ["v2"]


def test_existing_workflow_update_uses_v2():
    config = AutomationConfig()
    creator = PRCreator(config, TemplateRenderer(config), Mock())
    existing = creator.template_renderer.render_workflow_template()
    repo = Mock(full_name="opendatahub-io/ai-metering-service", default_branch="main")
    repo.get_contents.return_value = SimpleNamespace(decoded_content=existing.encode(), sha="sha")
    repo.get_branch.return_value.commit.sha = "v2-commit-sha"
    repo.get_git_ref.side_effect = missing_file
    repo.get_pulls.return_value = []
    repo.owner.login = "opendatahub-io"
    repo.create_pull.return_value = SimpleNamespace(html_url="https://example.com/pr/2", number=2)

    result = creator.create_disconnected_readiness_pr(repo, target_branch="v2")

    assert result.success is True
    repo.get_branch.assert_called_once_with("v2")
    repo.create_git_ref.assert_called_once_with(
        "refs/heads/drs-workflow-update-v2", "v2-commit-sha"
    )
    assert repo.create_pull.call_args.kwargs["base"] == "v2"
    workflow = YAML(typ="safe").load(repo.update_file.call_args.args[2])
    assert workflow["on"]["pull_request"]["branches"] == ["v2"]


@pytest.mark.parametrize(
    "triggers",
    [
        "pull_request",
        ["push", "pull_request"],
        {"push": {"branches": ["main"]}, "pull_request": None},
        {
            "push": {"branches": ["main"]},
            "pull_request": {
                "branches-ignore": ["release/**"],
                "paths": ["src/**"],
                "types": ["opened"],
            },
        },
    ],
)
def test_existing_workflow_branch_override_normalizes_triggers(triggers):
    renderer = TemplateRenderer(AutomationConfig())
    yaml = YAML()
    existing = yaml.load(renderer.render_workflow_template())
    existing["on"] = triggers
    buffer = io.StringIO()
    yaml.dump(existing, buffer)

    updated, result = SimpleWorkflowManager().update_workflow_safe(
        buffer.getvalue(), renderer.render_workflow_template(), target_branch="v2"
    )

    assert result.needs_update is True
    parsed = YAML(typ="safe").load(updated)
    assert parsed["on"]["pull_request"]["branches"] == ["v2"]
    assert "branches-ignore" not in parsed["on"]["pull_request"]
    if isinstance(triggers, list) or isinstance(triggers, dict) and "push" in triggers:
        assert "push" in parsed["on"]
    if isinstance(triggers, dict) and isinstance(triggers.get("pull_request"), dict):
        assert parsed["on"]["pull_request"]["paths"] == ["src/**"]
        assert parsed["on"]["pull_request"]["types"] == ["opened"]


def test_v2_pr_creation_does_not_reset_main_pr_head():
    repo = Mock(full_name="opendatahub-io/ai-metering-service", default_branch="main")
    repo.owner.login = "opendatahub-io"
    repo.get_contents.side_effect = missing_file
    repo.get_branch.return_value.commit.sha = "v2-commit-sha"
    main_ref = Mock()

    def get_ref(ref):
        if ref == "heads/drs-workflow-add":
            return main_ref
        return missing_file()

    repo.get_git_ref.side_effect = get_ref
    main_pr = Mock()
    main_pr.base.ref = "main"
    repo.get_pulls.side_effect = lambda *, state, head: (
        [main_pr] if head.endswith(":drs-workflow-add") else []
    )
    repo.create_pull.return_value = SimpleNamespace(html_url="https://example.com/pr/2", number=2)
    config = AutomationConfig()

    result = PRCreator(config, TemplateRenderer(config), Mock()).create_disconnected_readiness_pr(
        repo, target_branch="v2"
    )

    assert result.success is True
    repo.get_git_ref.assert_called_once_with("heads/drs-workflow-add-v2")
    main_ref.delete.assert_not_called()
    main_pr.edit.assert_not_called()
    assert repo.create_pull.call_args.kwargs["base"] == "v2"


def test_v2_pending_pr_detection_ignores_main_pr_and_finds_v2_pr():
    repo = Mock(full_name="opendatahub-io/ai-metering-service", default_branch="main")
    repo.get_contents.side_effect = missing_file
    main_pr = SimpleNamespace(
        base=SimpleNamespace(ref="main"),
        head=SimpleNamespace(
            ref="drs-workflow-add", repo=SimpleNamespace(full_name=repo.full_name)
        ),
        number=1,
        title="Main PR",
    )
    v2_pr = SimpleNamespace(
        base=SimpleNamespace(ref="v2"),
        head=SimpleNamespace(
            ref="drs-workflow-add-v2", repo=SimpleNamespace(full_name=repo.full_name)
        ),
        number=2,
        title="V2 PR",
    )
    repo.get_pulls.return_value = [main_pr, v2_pr]

    found, reason = WorkflowDetector().has_disconnected_workflow(repo, target_branch="v2")

    assert found is True
    assert "#2" in reason
    repo.get_pulls.assert_called_with(state="open", base="v2")

    repo.get_pulls.return_value = [main_pr]
    found, _ = WorkflowDetector().has_disconnected_workflow(repo, target_branch="v2")
    assert found is False

    v2_pr.head.ref = "drs-workflow-add"
    repo.get_pulls.return_value = [v2_pr]
    found, reason = WorkflowDetector().has_disconnected_workflow(repo, target_branch="v2")
    assert found is True
    assert "#2" in reason
