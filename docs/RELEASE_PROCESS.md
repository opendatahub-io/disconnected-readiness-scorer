# Release Process Guide

This document outlines the step-by-step process for cutting releases, managing floating tags, and ensuring reproducible builds while maintaining ease of adoption for consumers.

## Release Process Overview

The release process is designed to balance two key requirements:
1. **Reproducibility**: Deterministic builds that consumers can rely on
2. **Ease of adoption**: Consumers get updates without manual intervention

**Changes to `config/config.yaml` do not require a release, except when the change references a rule name or schema field not yet supported by the currently-released code** — that case does need a release, of the code, before the config change reaches consumers cleanly (see below). Otherwise, `config/config.yaml` is always fetched live from `main` by the reusable workflow, for every consumer regardless of pin style — a merged exception takes effect on the very next run. A release is only needed for changes to the scorer's Python code, rule logic, workflow YAML, or `schemas/config.schema.json` — or for a config change that depends on one of those. See [VERSIONING.md](VERSIONING.md#what-pinning-does-and-does-not-cover) for details.

## Cutting a New Release

### Prerequisites
- Write access to the repository
- Understanding of semantic versioning impact
- Completed testing of changes to be released

### Step-by-Step Release Process

#### 1. Determine Version Bump Type

Review recent changes and determine the appropriate version increment:

**Version bump decision matrix:**

| Change Type | Examples | Version Bump | Consumer Impact |
|-------------|----------|--------------|-----------------|
| **Breaking** | Required input changes, behavior changes, removed features, workflow input/output changes | MAJOR (v1.0.0 → v2.0.0) | Manual update required |
| **Feature** | New optional inputs, new outputs, backward-compatible features, new rules | MINOR (v1.0.0 → v1.1.0) | Automatic via floating tags |
| **Fix** | Bug fixes, security patches, documentation, rule accuracy improvements | PATCH (v1.0.0 → v1.0.1) | Automatic via floating tags |

**Review Process:**
1. **Check recent PRs/commits** - Look at what changed since the last release
2. **Assess consumer impact** - Would existing workflows break or need changes?
3. **Choose appropriate bump** - When in doubt, prefer minor over major, patch over minor

#### 2. Trigger Release Creation

1. **Navigate to GitHub Actions**:
   - Go to repository → Actions → "Create Release" workflow

2. **Run workflow dispatch**:
   ```
   Workflow: Create Release
   Branch: main
   Inputs:
     version: v1.2.3  # New version to create
   ```

3. **Automated process executes**:
   - Validates version format (`v{major}.{minor}.{patch}`)
   - Checks tag doesn't already exist
   - Updates template on major version bumps (e.g., pinned commit → `@v1` for first release, then `@v1` → `@v2`)
   - Creates immutable semantic version tag
   - Creates/updates floating major version tag
   - Creates GitHub Release

#### 3. Verify Release Success

Check the following after release completion:

**Expected outcomes:**
- New semantic version tag exists (e.g., `v1.2.3`) - visible in GitHub repo tags
- Floating major version tag updated (e.g., `v1` → `v1.2.3`) - check GitHub repo tags  
- Template updated on major version bumps (e.g., `@v1` → `@v2` in `.github/templates/workflow.yml`)
- GitHub Release created with auto-generated release notes - visible in GitHub Releases page
- Release notes include "What's Changed" section with PR links and contributors

If any step failed, check the GitHub Actions logs for the "Create Release" workflow run.

#### 4. Post-Release Actions

1. **Update documentation** if breaking changes occurred (particularly for major versions)
2. **Monitor for issues** in the first 24-48 hours after release  
3. **Template propagation**: When the template-change trigger is enabled, major version template updates trigger PR automation:
   - Floating tag users (`@v1`) get PRs to upgrade to `@v2` 
   - Pinned users (`@v1.x.x`) get PRs to upgrade to `@v2.0.0`
   - For critical updates to existing workflows, prepare targeted PRs; manual registration scans skip repositories that already have the workflow
4. **Note**: Consumers using floating tags (`@v1`, `@v2`, etc.) will automatically receive all patch and minor updates within their major version (including bug fixes, security patches, and new features)

## Emergency Procedures and Rollback Scenarios

### When to Consider Rollback

**Critical Issues Requiring Emergency Response:**
- Security vulnerabilities introduced in latest release
- Widespread breaking changes not caught in testing
- Data corruption or loss potential
- Consumer workflow failures blocking production deployments

**Floating Tag Advantage:** Teams using floating major version tags (`@v1`, `@v2`, `@v3`, etc.) automatically receive hotfixes without manual intervention, making **forward fixes the preferred strategy** over rollbacks.

### Emergency Rollback Process

**Step 1: Assess the Issue**
```bash
# Check what changed in problematic release
git diff v1.2.2..v1.2.3

# Review issue reports and affected consumers
```

**Step 2: Choose Rollback Strategy**

**Preferred: Forward Fix (Hotfix Release)**
```bash
# Create v1.2.4 with fix, rather than rolling back v1.2.3
# This maintains forward progress and clear audit trail
```

**Automatic Fix for Floating Tag Users:** Teams using floating major version tags (e.g., `@v1`, `@v2`) will automatically get the hotfix when their respective floating tag moves. No manual action required by consumer teams.

**Automatic PRs for Pinned Users:** Teams using pinned versions (e.g., `@v1.2.3`, `@v2.1.0`) will automatically receive PRs for the fix.

**Last Resort: Emergency Floating Tag Rollback**

**CAUTION: Emergency use only - requires team lead approval**

```bash
# Point floating tag back to previous known-good version
git tag -fa v1 v1.2.2 -m "Emergency rollback: v1 -> v1.2.2 due to critical issue in v1.2.3"
git push origin v1 --force

# Document the emergency action immediately
echo "$(date): Emergency rollback: v1 → v1.2.2 due to critical issue in v1.2.3" >> ROLLBACK.log
echo "Reason: [Brief description of critical issue]" >> ROLLBACK.log
echo "Approver: [Team lead name]" >> ROLLBACK.log

# Immediately create communication plan
echo "Alert: v1 rolled back to v1.2.2 due to critical issue in v1.2.3" > ALERT.md
```

**Step 3: Post-Rollback Actions**

**Communication Strategy (varies by user type):**
- **Floating tag users (e.g., `@v1`, `@v2`)**: General incident notification only — they get fixes automatically
- **Pinned users (e.g., `@v1.2.3`, `@v2.1.0`)**: Direct notification with upgrade instructions or manual PR creation
- **Emergency rollback**: Immediate alert to all teams regardless of usage pattern

**Follow-up Actions:**
- Create hotfix for the underlying issue  
- Schedule post-incident review
- Update documentation if process gaps were identified
- Monitor consumer adoption of the fix (higher urgency for pinned users)

**Requirements for Emergency Rollback:**
- Critical security incident or widespread breaking bug
- Approval from team lead
- Immediate communication to affected teams
- Post-incident review scheduled within 48 hours

**For floating tag concepts, see [VERSIONING.md](VERSIONING.md)**

## Automated Consumer Onboarding

### How It Works

Consumer repositories are **automatically onboarded** via the `create-drs-prs.yml` workflow:

**Automated PR creation** - Workflow creates PRs in target repositories  
**Template propagation** - The push trigger for `.github/templates/workflow.yml`
is currently commented out. Manual dispatch does not update repositories that
already have the workflow.
**Manual scans currently** - The weekly schedule is commented out in
`create-drs-prs.yml`; a maintainer must dispatch the workflow to discover
newly registered repositories. Set `force_full_scan` to `true` for both the
dry run and the live run.
**Safe process** - All changes go through normal PR review


### Automated PR Strategy

**The automation uses intelligent PR creation based on your version choice:**

#### For Floating Tag Users (`@v1`, `@v2`)
**Automatic minor/patch updates** - Get fixes and features without PRs  
**PR only for major versions** - Manual review required for `v1` → `v2`  
**Reduced PR noise** - No unnecessary update notifications  

#### For Pinned Version Users (`@v1.2.3`)
**PR for all updates** - Full control over when to adopt changes  
**Explicit opt-in** - You chose manual control, so you get PRs  
**Detailed change descriptions** - Clear information about what's new  

### Manual Registration Scans

To scan newly registered repositories, first review the dry run, then create PRs:

```bash
gh workflow run create-drs-prs.yml -f force_full_scan=true -f dry_run=true
gh workflow run create-drs-prs.yml -f force_full_scan=true -f dry_run=false
```

Manual scans skip repositories that already have the workflow. Template updates
need the separate `template_change` path, whose push trigger is currently disabled.

### Alternative Security Approaches

**If your team requires stricter security controls:**

**Manual pinning** - Edit the automated PR to use specific versions:
```diff
- uses: opendatahub-io/disconnected-readiness-scorer/.github/workflows/disconnected-readiness-check.yml@v1
+ uses: opendatahub-io/disconnected-readiness-scorer/.github/workflows/disconnected-readiness-check.yml@v1.2.3
```

**Note:** Once you switch to pinned versions, you'll start receiving update PRs for all releases.

**For complete security tier documentation, see [VERSIONING.md](VERSIONING.md)**

## Troubleshooting Release Process

### Common Issues and Solutions

#### Release Workflow Fails

**Issue**: Version format validation fails
```
Invalid version format: 1.2.3
Version must be in format: v1.0.0, v1.1.0, v2.0.0
```

**Solution**: Ensure version starts with 'v' and follows semver
```bash
# Correct format
v1.2.3

# Incorrect formats
1.2.3     # Missing 'v' prefix
v1.2      # Missing patch version
v1.2.3.4  # Too many version components
```

**Issue**: Tag already exists
```
Tag v1.2.3 already exists!
Release tags are immutable. Use a different version number.
```

**Solution**: Use next available version number
```bash
# Check existing tags
git tag --list | grep "v1\."

# Use next available version
# If v1.2.3 exists, use v1.2.4 or v1.3.0 depending on change type
```

#### "Do I need to release for my config.yaml exception to take effect?"

Usually no. `config/config.yaml` is fetched live from `main` on every run of the reusable workflow, independent of any tag or SHA a consumer pins. Once your exception PR is merged to `main`, the very next run of a consumer's check picks it up — no release, no tag move. If a consumer still isn't seeing a just-merged exception, the exception itself likely doesn't match the finding (wrong `rules`/`paths`/`images`/`message`) rather than a stale release. The one exception to "no release needed": if your `config.yaml` change references a rule name or schema field the currently-released code doesn't know about yet, that combination fails hard on the next run for every consumer until a release ships the code that understands it — see [VERSIONING.md](VERSIONING.md#what-pinning-does-and-does-not-cover).

#### "How do I test an in-flight config.yaml or workflow change to this repo before merging it?"

A `config/config.yaml` content change is already tested by `readiness-summary.yml`, which runs on every pull request to this repo: it checks out your PR's own commit (code and config together) and scores real target repos with it via `run_all.py`, so a config change referencing an unsupported rule name or schema field fails that run before merge.

A change to `disconnected-readiness-check.yml`'s own orchestration logic (its steps, checkout targets, argument wiring) is not exercised by any automatic PR check, since no workflow in this repo invokes it. Use its `workflow_dispatch` trigger to run it directly against your feature branch before merging — targeting whichever repository your branch was actually pushed to (a fork if you're contributing from one, or `opendatahub-io/disconnected-readiness-scorer` if you pushed the branch there directly): a `workflow_dispatch` run reads the workflow definition from the `--ref` you give it, and that ref must exist in the `--repo` you target, so pointing at `opendatahub-io/disconnected-readiness-scorer` while your branch only exists on your fork will fail to find it:
```bash
gh workflow run disconnected-readiness-check.yml --ref <feature-branch> --repo <owner>/disconnected-readiness-scorer
gh run watch --repo <owner>/disconnected-readiness-scorer
```
This runs the workflow's own logic as it exists on your branch, fetching `config/config.yaml` from `main` exactly as a real consumer would — that fetch is not something to override for this test, since real consumers never point it anywhere else.

#### Floating Tag Update Issues

**Update Timing**: Floating tags are updated **immediately** when the release workflow completes (typically 2-3 minutes after triggering the release).

**Issue**: Consumers report old version after release  
**Cause**: Git client caching old floating tag reference

**Solution**: Consumers should refresh their git references
```bash
# For consumers experiencing issues
git fetch --tags --force
```

**GitHub Actions automatically fetches latest tags**, so most consumer workflows will get updates on their next run without manual intervention.

#### Bootstrap Process (First Release Only)

**Initial State**: Template uses pinned commit reference to avoid referencing non-existent tags  
**First Release (v1.0.0)**: Automatically updates template from pinned commit to `@v1` floating tag  
**Subsequent Releases**: Normal floating tag updates (`@v1` stays on `@v1`, major bumps update to `@v2`)

This bootstrap process ensures the template never references non-existent tags while automatically transitioning to floating tags once the repository has releases.


This comprehensive release process ensures both reproducible builds and ease of adoption while maintaining security and operational excellence.
