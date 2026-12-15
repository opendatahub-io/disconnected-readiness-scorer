#!/usr/bin/env python3
"""
Workflow Operations for DRS PR Automation

All workflow-related functionality including detection, template rendering,
and workflow management.
"""

import io
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

from github import GithubException, UnknownObjectException
from ruamel.yaml import YAML

from .config import AutomationConfig
from .utils import (
    ALREADY_HAS_WORKFLOW,
    ARCHIVED_REPOSITORY,
    READY_FOR_WORKFLOW,
    retry_github_operation,
)

WORKFLOW_BASE_PATH = ".github/workflows/disconnected-readiness"
WORKFLOW_EXTENSIONS = (".yml", ".yaml")
DEFAULT_WORKFLOW_PATH = f"{WORKFLOW_BASE_PATH}.yml"


def automation_branch_name(
    base_name: str, target_branch: str | None = None, branch_name_suffix: str = ""
) -> str:
    """Keep automation branches for different PR targets independent."""
    branch_name = f"{base_name}-{target_branch}" if target_branch else base_name
    if branch_name_suffix:
        branch_name += f"-{branch_name_suffix}"
    return branch_name


def detect_workflow_path(repo, ref: str | None = None) -> tuple[str | None, object | None]:
    """Try both .yml and .yaml extensions, return (path, file_object) or (None, None)."""
    for ext in WORKFLOW_EXTENSIONS:
        path = f"{WORKFLOW_BASE_PATH}{ext}"
        try:
            file_obj = repo.get_contents(path, ref=ref) if ref else repo.get_contents(path)
            return path, file_obj
        except UnknownObjectException:
            continue
    return None, None


@dataclass
class UpdateResult:
    """Result of workflow update analysis."""

    needs_update: bool = False
    structure_updated: bool = False
    new_parameters: list[str] = None
    removed_parameters: list[str] = None

    def __post_init__(self):
        if self.new_parameters is None:
            self.new_parameters = []
        if self.removed_parameters is None:
            self.removed_parameters = []


class WorkflowDetector:
    """Handles workflow detection and repository processing decisions."""

    def has_disconnected_workflow(self, repo, target_branch: str | None = None) -> tuple[bool, str]:
        """Check if repository already has disconnected readiness workflow or pending PR."""
        path, _ = detect_workflow_path(repo, ref=target_branch)
        if path:
            return True, "Workflow file exists"

        # Include legacy heads so an existing PR targeting this branch is still detected.
        base_names = ["drs-workflow-add", "drs-workflow-update", "drs-template-update"]
        suffixes = ["", "-scheduled", "-template_change"]
        fixed_branches = {
            automation_branch_name(base, target_branch, suffix)
            for base in base_names
            for suffix in suffixes
        }
        if target_branch:
            fixed_branches.update(
                automation_branch_name(base, None, suffix)
                for base in base_names
                for suffix in suffixes
            )

        try:
            base_branch = target_branch or repo.default_branch
            open_prs = retry_github_operation(
                lambda: list(repo.get_pulls(state="open", base=base_branch))
            )
            for pr in open_prs:
                head_repo = getattr(pr.head, "repo", None)
                if (
                    pr.base.ref == base_branch
                    and pr.head.ref in fixed_branches
                    and head_repo is not None
                    and head_repo.full_name == repo.full_name
                ):
                    return True, f"Open PR already exists: #{pr.number} - {pr.title}"
        except GithubException as e:
            print(f"    Warning: Error checking pending workflow PRs: {e}")

        return False, "No workflow found"

    def should_process_repository(self, repo, target_branch: str | None = None) -> tuple[bool, str]:
        """Determine if repository should be processed."""
        # Check if already has workflow
        has_workflow, workflow_reason = self.has_disconnected_workflow(repo, target_branch)
        if has_workflow:
            return False, f"{ALREADY_HAS_WORKFLOW}: {workflow_reason}"

        # Check if archived
        if repo.archived:
            return False, ARCHIVED_REPOSITORY

        return True, READY_FOR_WORKFLOW


class TemplateRenderer:
    """Handles workflow template rendering."""

    def __init__(self, config: AutomationConfig):
        self.config = config

    def render_workflow_template(
        self, repo_overrides: dict | None = None, target_branch: str | None = None
    ) -> str:
        """Render workflow template with per-repo inputs and optional PR target branch."""
        template_path = self.config.get_workflow_template_path()

        with open(template_path) as f:
            content = f.read()

        if not repo_overrides and not target_branch:
            return content

        yaml = YAML()
        yaml.preserve_quotes = True
        yaml.width = 4096
        data = yaml.load(content)
        if target_branch:
            data["on"]["pull_request"]["branches"] = [target_branch]
        with_section = data["jobs"]["check"].get("with", {})
        for param_name, value in (repo_overrides or {}).items():
            with_section[param_name] = value
        data["jobs"]["check"]["with"] = with_section

        output = io.StringIO()
        yaml.dump(data, output)
        return output.getvalue()


class SimpleWorkflowManager:
    """Simple workflow management with addition-only principle."""

    def _should_propagate_update(
        self, current_uses: str, template_uses: str, trigger_reason: str | None = None
    ) -> tuple[bool, str]:
        """
        Decide if update should propagate based on current usage pattern.

        Strategy:
        1. Floating tag users (@v1) - only get PRs for major version changes (@v1 → @v2)
           Minor/patch updates flow automatically via floating tags
        2. Pinned users (@v1.2.3) - get PRs for any version update since they opted into manual control
        3. Manual override always works regardless of version patterns
        """
        if trigger_reason is None:
            trigger_reason = os.getenv("TRIGGER_REASON", "unknown")

        # Extract reference patterns
        current_ref_match = re.search(r"@(v[0-9]+(?:\.[0-9]+\.[0-9]+)?)", current_uses)
        template_ref_match = re.search(r"@(v[0-9]+(?:\.[0-9]+\.[0-9]+)?)", template_uses)

        if not current_ref_match or not template_ref_match:
            return False, "Could not parse version references"

        current_ref = current_ref_match.group(1)  # e.g., "v1" or "v1.2.3"
        template_ref = template_ref_match.group(1)  # e.g., "v2" or "v2.0.0"

        # Determine if current usage is floating tag or pinned version
        is_floating_tag = "." not in current_ref  # v1 vs v1.2.3
        is_pinned_version = "." in current_ref

        # Parse major versions
        current_major = int(current_ref.split(".")[0][1:])  # Extract major number from v1.2.3 or v1
        template_major = int(
            template_ref.split(".")[0][1:]
        )  # Extract major number from v2.0.0 or v2

        is_major_version_change = current_major != template_major

        # Decision logic based on trigger and reference patterns
        if trigger_reason == "template_change":
            # Template file changed - always propagate
            return True, "Template file updated - propagating to all repositories"

        if trigger_reason == "manual":
            # Manual execution - always propagate for review
            return True, f"Manual execution - updating {current_ref} → {template_ref}"

        if trigger_reason == "scheduled":
            # Smart PR strategy based on usage pattern
            if is_floating_tag:
                # Floating tag users only get PRs for major version changes
                if is_major_version_change:
                    return (
                        True,
                        f"Scheduled: Major version update {current_ref} → {template_ref} (manual action required)",
                    )
                return (
                    False,
                    f"Scheduled: Minor/patch updates flow automatically via floating tag {current_ref}",
                )

            if is_pinned_version:
                # Pinned users get PRs for any version change since they chose manual control
                if current_ref != template_ref:
                    return (
                        True,
                        f"Scheduled: Version update available {current_ref} → {template_ref} (pinned version user)",
                    )
                return False, f"Scheduled: Already at latest version {current_ref}"

        # Default: fail closed for unrecognized trigger reasons (CWE-754)
        return (
            False,
            f"Unknown trigger reason '{trigger_reason}' - refusing update to prevent misconfiguration. Valid triggers: template_change, scheduled, manual",
        )

    def update_workflow_safe(
        self,
        existing_content: str,
        template_content: str,
        trigger_reason: str | None = None,
        repo_overrides: dict | None = None,
        target_branch: str | None = None,
    ) -> tuple[str, UpdateResult]:
        """
        Update workflow safely with simple rules:
        1. Always update 'uses' path to mimic what is present in the template
        2. Only ADD missing 'with' parameters, never replace existing
        3. Preserve everything else (name, triggers, job structure)
        """
        try:
            # Create YAML instance that preserves formatting and comments
            yaml = YAML()
            yaml.preserve_quotes = True
            yaml.width = 4096  # Prevent line wrapping

            existing = yaml.load(existing_content)
            template = yaml.load(template_content)

            result = UpdateResult()
            if target_branch:
                triggers = existing.get("on")
                if isinstance(triggers, str):
                    triggers = {triggers: None}
                    existing["on"] = triggers
                elif isinstance(triggers, list):
                    triggers = dict.fromkeys(triggers)
                    existing["on"] = triggers
                elif triggers is None:
                    triggers = {}
                    existing["on"] = triggers
                elif not isinstance(triggers, Mapping):
                    raise ValueError("Workflow 'on' must be an event, list, or mapping")

                pull_request = triggers.get("pull_request")
                if pull_request is None:
                    pull_request = {}
                    triggers["pull_request"] = pull_request
                elif not isinstance(pull_request, Mapping):
                    raise ValueError("Workflow pull_request trigger must be a mapping or null")

                if (
                    pull_request.get("branches") != [target_branch]
                    or "branches-ignore" in pull_request
                ):
                    pull_request.pop("branches-ignore", None)
                    pull_request["branches"] = [target_branch]
                    result.structure_updated = True
                    result.needs_update = True

            current_uses = existing["jobs"]["check"].get("uses", "")
            template_uses = template["jobs"]["check"]["uses"]

            # Central Authority Logic: Determine if propagation should happen
            should_propagate, propagation_reason = self._should_propagate_update(
                current_uses, template_uses, trigger_reason
            )

            # Apply per-repo overrides regardless of propagation decision —
            # these are config-driven, not version-gated.
            existing_with = existing["jobs"]["check"].get("with", {})
            if repo_overrides:
                for param_name, value in repo_overrides.items():
                    if param_name not in existing_with:
                        existing_with[param_name] = value
                        result.new_parameters.append(param_name)
                        result.needs_update = True

            if not should_propagate:
                print(f"    Skipping propagation: {propagation_reason}")
                if result.needs_update:
                    existing["jobs"]["check"]["with"] = existing_with
                    output_buffer = io.StringIO()
                    yaml.dump(existing, output_buffer)
                    return output_buffer.getvalue(), result
                return existing_content, result

            if current_uses != template_uses:
                existing["jobs"]["check"]["uses"] = template_uses
                result.structure_updated = True
                result.needs_update = True
                print(f"    Propagating update: {current_uses} → {template_uses}")
                print(f"    Reason: {propagation_reason}")

            # 'with' section: ADD missing parameters, REMOVE deprecated ones, preserve team customizations
            template_with = template["jobs"]["check"]["with"]

            # Dynamic comparison approach: template defines what should exist
            template_params = set(template_with.keys())
            existing_params = set(existing_with.keys())

            # Add missing parameters (in template but not in existing)
            missing_params = template_params - existing_params
            for param_name in missing_params:
                existing_with[param_name] = template_with[param_name]
                result.new_parameters.append(param_name)
                result.needs_update = True

            # Remove deprecated parameters (in existing but not in template),
            # but keep params set via per-repo overrides.
            override_params = set(repo_overrides.keys()) if repo_overrides else set()
            deprecated_params = existing_params - template_params - override_params
            for param_name in deprecated_params:
                del existing_with[param_name]
                result.removed_parameters.append(param_name)
                result.needs_update = True

            # Update the workflow structure with the modified 'with' section
            existing["jobs"]["check"]["with"] = existing_with

            # Generate updated content using string buffer to maintain formatting
            output_buffer = io.StringIO()
            yaml.dump(existing, output_buffer)
            updated_content = output_buffer.getvalue()
            return updated_content, result

        except Exception as e:
            raise Exception(f"Failed to update workflow: {e}") from e

    def generate_enhancement_pr_body(
        self, result: UpdateResult, current_ref: str = "", template_ref: str = ""
    ) -> str:
        """Generate PR body explaining what changed, tailored to the update type."""

        # Determine update type based on version patterns
        is_floating_tag = current_ref and "." not in current_ref.replace("@", "")
        is_major_version_change = (
            current_ref and template_ref and current_ref.split(".")[0] != template_ref.split(".")[0]
        )

        if is_floating_tag and is_major_version_change:
            # Major version update for floating tag users
            body = f"**Major Version Update Available: {current_ref} → {template_ref}**\n\n"
        elif current_ref and template_ref and not is_floating_tag:
            # Updates for pinned version users (only when refs are available)
            body = f"**Tool Update Available: {current_ref} → {template_ref}**\n\n"
            body += "Please merge this to get the latest updates.\n\n"
        else:
            # Template changes or other updates (fallback when refs are missing)
            body = "**DRS Workflow Enhancement**\n\n"
            body += (
                "This PR enhances your DRS workflow while preserving all your customizations.\n\n"
            )
        if result.structure_updated:
            if current_ref and template_ref:
                body += f"- Updated reusable workflow: `{current_ref}` → `{template_ref}`\n"
            else:
                body += "- Updated reusable workflow path to latest version\n"
            body += "\n"

        if result.new_parameters:
            body += "**New Parameters Added**\n"
            for param in result.new_parameters:
                body += f"- `{param}`\n"
            body += "\n"

        if result.removed_parameters:
            body += "**Deprecated Parameters Removed**\n"
            for param in result.removed_parameters:
                body += f"- `{param}`\n"
            body += "\n"

        body += "**Generated by:** [DRS Automation](https://github.com/opendatahub-io/disconnected-readiness-scorer)"

        return body
