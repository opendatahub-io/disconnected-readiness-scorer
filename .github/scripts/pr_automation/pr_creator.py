#!/usr/bin/env python3
"""
PR Creation for DRS PR Automation

Handles PR creation for disconnected readiness workflows including
new workflow creation and enhancement of existing workflows.
"""

import re
from dataclasses import dataclass

from .config import AutomationConfig
from .github_client import GitHubClient
from .utils import retry_github_operation
from .workflows import (
    DEFAULT_WORKFLOW_PATH,
    SimpleWorkflowManager,
    TemplateRenderer,
    UpdateResult,
    detect_workflow_path,
)


def _extract_version_ref(content: str) -> str:
    """Extract version reference from workflow content (e.g., @v1, @v1.2.3)."""
    match = re.search(r"uses:.*@(v[0-9]+(?:\.[0-9]+\.[0-9]+)?)", content)
    return match.group(1) if match else ""


@dataclass
class PRCreationResult:
    """Result of PR creation operation"""

    success: bool
    action: str  # 'created', 'skipped', 'simulated', 'error'
    reason: str
    pr_url: str = ""
    pr_number: int = 0


class PRCreator:
    """Handles PR creation for disconnected readiness workflows."""

    def __init__(
        self,
        config: AutomationConfig,
        template_renderer: TemplateRenderer,
        github_client: GitHubClient,
    ):
        self.config = config
        self.template_renderer = template_renderer
        self.github_client = github_client

        # Initialize simple workflow management
        self.workflow_manager = SimpleWorkflowManager()

    def _ensure_clean_branch(self, repo, branch_name: str, base_branch: str) -> bool:
        """
        Ensure clean branch: delete if exists, then create fresh.
        Simple idempotent operation.

        Returns True on success, False on failure.
        """
        try:
            # Get base SHA for the new branch
            source = repo.get_branch(base_branch)
            base_sha = source.commit.sha

            # Explicitly close any open PRs from this branch before deletion
            # to avoid a race where GitHub hasn't processed the auto-closure
            # by the time we create a new PR from the same branch name.
            try:
                open_prs = list(
                    repo.get_pulls(state="open", head=f"{repo.owner.login}:{branch_name}")
                )
                for pr in open_prs:
                    pr.edit(state="closed")
                    print(f"    Closed existing PR #{pr.number} from branch '{branch_name}'")
            except Exception as e:
                print(f"    Warning: could not close existing PRs: {e}")

            # Check if branch exists and delete it
            try:
                ref = repo.get_git_ref(f"heads/{branch_name}")
                ref.delete()
                print(f"    Deleted existing branch '{branch_name}'")
            except Exception as e:
                print(f"    Warning: could not delete branch (may not exist): {e}")

            # Create fresh branch
            repo.create_git_ref(f"refs/heads/{branch_name}", base_sha)
            print(f"    Created fresh branch '{branch_name}' from {base_branch}")
            return True

        except Exception as e:
            print(f"    Failed to ensure clean branch '{branch_name}': {e}")
            return False

    def create_disconnected_readiness_pr(
        self,
        repo,
        branch_name_suffix: str = "",
        dry_run: bool = False,
        trigger_reason: str = "manual",
        repo_overrides: dict | None = None,
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Create or update a PR in a repository for disconnected readiness workflow."""

        try:
            # Check if workflow already exists (with retry)
            existing_path = None
            existing_file = None
            existing_content = None

            def _detect_workflow():
                return detect_workflow_path(repo, ref=target_branch)

            existing_path, existing_file = retry_github_operation(_detect_workflow)
            if existing_file:
                existing_content = existing_file.decoded_content.decode("utf-8")

            if existing_file and existing_content:
                # Workflow exists - check if it needs updates
                return self._handle_existing_workflow(
                    repo,
                    existing_path,
                    existing_file,
                    existing_content,
                    branch_name_suffix,
                    dry_run,
                    trigger_reason,
                    repo_overrides,
                    target_branch,
                )
            # No existing workflow - create new one
            return self._create_new_workflow(
                repo, branch_name_suffix, dry_run, repo_overrides, target_branch
            )

        except Exception as e:
            return PRCreationResult(success=False, action="error", reason=str(e))

    def _handle_existing_workflow(
        self,
        repo,
        existing_path: str,
        existing_file,
        existing_content: str,
        branch_name_suffix: str,
        dry_run: bool,
        trigger_reason: str = "manual",
        repo_overrides: dict | None = None,
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Handle updates to existing workflow while preserving team customizations."""

        # Generate latest template for comparison
        template_content = self.template_renderer.render_workflow_template(
            target_branch=target_branch
        )

        # Use simple approach: only touch 'with' section, preserve everything else
        try:
            updated_content, update_workflow_result = self.workflow_manager.update_workflow_safe(
                existing_content,
                template_content,
                trigger_reason,
                repo_overrides,
                target_branch,
            )
        except Exception as e:
            return PRCreationResult(
                success=False, action="error", reason=f"Failed to analyze workflow updates: {e}"
            )

        if not update_workflow_result.needs_update and trigger_reason != "template_change":
            return PRCreationResult(
                success=True,
                action="skipped",
                reason="Workflow already up to date",
            )

        # For template changes, create enhancement PR even if no technical updates needed
        if not update_workflow_result.needs_update and trigger_reason == "template_change":
            return PRCreationResult(
                success=True,
                action="skipped",
                reason="Template change: workflow already uses latest template structure",
            )

        if dry_run:
            update_details = []
            if update_workflow_result.structure_updated:
                update_details.append("structure update")
            if update_workflow_result.new_parameters:
                update_details.append(
                    f"{len(update_workflow_result.new_parameters)} new parameters: {', '.join(update_workflow_result.new_parameters)}"
                )
            if update_workflow_result.removed_parameters:
                update_details.append(
                    f"{len(update_workflow_result.removed_parameters)} deprecated parameters removed: {', '.join(update_workflow_result.removed_parameters)}"
                )

            return PRCreationResult(
                success=True,
                action="simulated",
                reason=f"Would enhance workflow: {', '.join(update_details)}",
            )

        # Extract version refs for PR body generation
        current_ref = _extract_version_ref(existing_content)
        template_ref = _extract_version_ref(template_content)

        # Create enhancement PR
        return self._create_enhancement_pr(
            repo,
            existing_path,
            existing_file,
            updated_content,
            update_workflow_result,
            branch_name_suffix,
            current_ref,
            template_ref,
            target_branch,
        )

    def _create_new_workflow(
        self,
        repo,
        branch_name_suffix: str,
        dry_run: bool,
        repo_overrides: dict | None = None,
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Create a new workflow from template."""

        # Generate workflow content from template, applying per-repo overrides
        workflow_content = self.template_renderer.render_workflow_template(
            repo_overrides, target_branch
        )

        if dry_run:
            return PRCreationResult(
                success=True,
                action="simulated",
                reason="Would create new workflow with all default rules",
            )

        # Create branch and PR
        return self._create_workflow_pr(
            repo,
            workflow_content,
            "Add disconnected readiness workflow",
            self._generate_new_workflow_pr_body(),
            branch_name_suffix,
            target_branch,
        )

    def _create_enhancement_pr(
        self,
        repo,
        existing_path: str,
        existing_file,
        enhanced_content: str,
        update_workflow_result: UpdateResult,
        branch_name_suffix: str,
        current_ref: str = "",
        template_ref: str = "",
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Create PR for workflow enhancements."""

        pr_title = "Update DRS workflow with new changes"
        pr_body = self._generate_enhanced_pr_body(update_workflow_result, current_ref, template_ref)

        return self._update_workflow_pr(
            repo,
            existing_path,
            existing_file,
            enhanced_content,
            pr_title,
            pr_body,
            branch_name_suffix,
            target_branch,
        )

    def _create_workflow_pr(
        self,
        repo,
        workflow_content: str,
        pr_title: str,
        pr_body: str,
        branch_name_suffix: str,
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Create a new workflow file and PR."""

        try:
            base_branch = target_branch or repo.default_branch

            # Use fixed branch name
            branch_name = "drs-workflow-add"
            if branch_name_suffix:
                branch_name += f"-{branch_name_suffix}"

            # Ensure clean branch (delete/recreate)
            if not self._ensure_clean_branch(repo, branch_name, base_branch):
                return PRCreationResult(
                    success=False,
                    action="error",
                    reason=f"Failed to create clean branch: {branch_name}",
                )

            # Create workflow file
            def _create_workflow_file():
                repo.create_file(
                    DEFAULT_WORKFLOW_PATH,
                    "Add disconnected readiness workflow",
                    workflow_content,
                    branch=branch_name,
                )

            retry_github_operation(_create_workflow_file)

            # Create PR (with retry)
            def _create_pull_request():
                return repo.create_pull(
                    title=pr_title, body=pr_body, head=branch_name, base=base_branch
                )

            pr = retry_github_operation(_create_pull_request)

            return PRCreationResult(
                success=True,
                action="created",
                reason="PR created successfully",
                pr_url=pr.html_url,
                pr_number=pr.number,
            )

        except Exception as e:
            return PRCreationResult(
                success=False, action="error", reason=f"Failed to create PR: {e}"
            )

    def _update_workflow_pr(
        self,
        repo,
        existing_path: str,
        existing_file,
        updated_content: str,
        pr_title: str,
        pr_body: str,
        branch_name_suffix: str,
        target_branch: str | None = None,
    ) -> PRCreationResult:
        """Update existing workflow file and create PR."""

        try:
            base_branch = target_branch or repo.default_branch

            # Use fixed branch name for updates
            branch_name = "drs-workflow-update"
            if branch_name_suffix:
                branch_name += f"-{branch_name_suffix}"

            # Ensure clean branch (delete/recreate)
            if not self._ensure_clean_branch(repo, branch_name, base_branch):
                return PRCreationResult(
                    success=False,
                    action="error",
                    reason=f"Failed to create clean branch: {branch_name}",
                )

            # Update workflow file at its existing path (preserves .yml/.yaml extension)
            def _update_workflow_file():
                repo.update_file(
                    existing_path,
                    "Update disconnected readiness workflow (preserves customizations)",
                    updated_content,
                    existing_file.sha,
                    branch=branch_name,
                )

            retry_github_operation(_update_workflow_file)

            # Create PR (with retry)
            def _create_pull_request():
                return repo.create_pull(
                    title=pr_title, body=pr_body, head=branch_name, base=base_branch
                )

            pr = retry_github_operation(_create_pull_request)

            return PRCreationResult(
                success=True,
                action="updated",
                reason="Enhancement PR created successfully",
                pr_url=pr.html_url,
                pr_number=pr.number,
            )

        except Exception as e:
            return PRCreationResult(
                success=False, action="error", reason=f"Failed to create enhancement PR: {e}"
            )

    def _generate_new_workflow_pr_body(self) -> str:
        """Generate PR body for new workflow creation."""
        return """This PR adds a disconnected readiness check workflow to ensure this repository is compatible with air-gapped OpenShift deployments.

**Rules applied:** all default rules (empty = all)

**What this does:**
- Runs on every pull request
- Checks for disconnected readiness issues
- Reports findings as PR comments if issues are found

**You can customize the rules** by editing the `rules` parameter in the workflow file after this PR is merged.

**Generated automatically by:** [disconnected-readiness-scorer](https://github.com/opendatahub-io/disconnected-readiness-scorer)
"""

    def _generate_enhanced_pr_body(
        self, update_workflow_result: UpdateResult, current_ref: str = "", template_ref: str = ""
    ) -> str:
        """Generate complete enhancement PR body including workflow updates."""
        return self.workflow_manager.generate_enhancement_pr_body(
            update_workflow_result, current_ref, template_ref
        )
