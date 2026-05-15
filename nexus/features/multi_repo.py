"""
nexus/features/multi_repo.py — Feature 10: Multi-Repo Intelligence

NexusOps watches an entire GitHub organization. When an incident fires,
it searches all repos for the broken dependency and opens an upstream issue
in the correct repo automatically.
"""

import os
from typing import Optional

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("MultiRepo")

# Dependency manifest filenames to search
MANIFEST_FILES = ["requirements.txt", "package.json", "go.mod",
                  "Pipfile", "pyproject.toml", "pom.xml", "build.gradle"]


def _get_github_client():
    """Return an authenticated PyGithub client or None."""
    token = settings.GITHUB_TOKEN
    if not token:
        return None
    try:
        from github import Github
        return Github(token)
    except ImportError:
        logger.warning("multi_repo_pygithub_missing")
        return None


async def find_dependency_owner(
    dependency_name: str,
    org_name: str = "",
    incident_id: str = "",
) -> dict:
    """
    Search all repos in the organization for the broken dependency.
    Returns the first upstream repo that declares it as a dependency.

    Args:
        dependency_name: e.g. "requests", "lodash", "sqlalchemy"
        org_name:        GitHub org name (defaults to owner from GITHUB_REPO)
        incident_id:     for logging only

    Returns:
        dict with repos_searched, dependency_found, upstream_repo, issue_url
    """
    with start_span("cross_repo_search") as span:
        span.set_attribute("dependency", dependency_name)
        span.set_attribute("incident_id", incident_id)

        g = _get_github_client()
        if not g:
            span.set_attribute("repos_searched", 0)
            return {"repos_searched": 0, "dependency_found": False,
                    "upstream_repo": None, "issue_opened": False}

        # Derive org from GITHUB_REPO if not provided
        if not org_name and settings.GITHUB_REPO and "/" in settings.GITHUB_REPO:
            org_name = settings.GITHUB_REPO.split("/")[0]

        repos_searched = 0
        found_repo = None

        try:
            if org_name:
                org = g.get_organization(org_name)
                repos = list(org.get_repos())
            else:
                # Fall back to just the configured repo
                repos = [g.get_repo(settings.GITHUB_REPO)]
        except Exception as e:
            logger.warning("multi_repo_org_fetch_failed", error=str(e))
            repos = []

        for repo in repos:
            repos_searched += 1
            try:
                for manifest in MANIFEST_FILES:
                    try:
                        content = repo.get_contents(manifest)
                        if hasattr(content, "decoded_content"):
                            text = content.decoded_content.decode("utf-8", errors="ignore")
                            if dependency_name.lower() in text.lower():
                                found_repo = repo
                                logger.info("multi_repo_dependency_found",
                                            dependency=dependency_name,
                                            repo=repo.full_name,
                                            manifest=manifest)
                                break
                    except Exception:
                        continue  # manifest not in this repo
                if found_repo:
                    break
            except Exception:
                continue

        span.set_attribute("repos_searched",    repos_searched)
        span.set_attribute("dependency_found",  found_repo is not None)
        span.set_attribute("upstream_repo",     found_repo.full_name if found_repo else "")

        if not found_repo:
            logger.info("multi_repo_no_match",
                        dependency=dependency_name,
                        repos_searched=repos_searched)
            return {
                "repos_searched":   repos_searched,
                "dependency_found": False,
                "upstream_repo":    None,
                "issue_opened":     False,
            }

        return {
            "repos_searched":   repos_searched,
            "dependency_found": True,
            "upstream_repo":    found_repo.full_name,
            "issue_opened":     False,
            "_repo_obj":        found_repo,  # internal, stripped before return
        }


async def open_upstream_issue(
    upstream_repo_name: str,
    dependency_name: str,
    incident_id: str,
    service: str,
    root_cause: str,
    downstream_pr_url: str = "",
) -> Optional[str]:
    """
    Open a GitHub issue in the upstream repo with full incident context.
    Returns the issue URL or None on failure.
    """
    g = _get_github_client()
    if not g or not upstream_repo_name:
        return None

    try:
        repo = g.get_repo(upstream_repo_name)
        issue = repo.create_issue(
            title=f"[NEXUS] Dependency `{dependency_name}` caused incident in `{service}`",
            body=(
                f"## Upstream Dependency Issue\n\n"
                f"**Reported by**: NEXUS Autonomous Engineering Intelligence\n"
                f"**Incident**: `{incident_id}`\n"
                f"**Downstream service**: `{service}`\n"
                f"**Broken dependency**: `{dependency_name}`\n\n"
                f"### Root Cause\n{root_cause}\n\n"
                f"### Downstream Impact\n"
                f"This dependency was the root cause of a production incident in `{service}`. "
                f"The incident has been investigated autonomously and a fix PR has been opened.\n"
                + (f"\n**Fix PR**: {downstream_pr_url}\n" if downstream_pr_url else "")
                + f"\n### Action Required\nPlease review whether `{dependency_name}` "
                  f"has any known issues or recent breaking changes that caused this behaviour.\n\n"
                  f"---\n*Auto-generated by [NexusOps](https://github.com/nexusops)*"
            ),
            labels=["bug", "incident", "nexus-auto"],
        )
        logger.info("multi_repo_issue_opened",
                    upstream_repo=upstream_repo_name,
                    issue_url=issue.html_url,
                    incident_id=incident_id)
        return issue.html_url
    except Exception as e:
        logger.error("multi_repo_issue_failed", error=str(e))
        return None


async def cross_repo_investigation(
    incident_id: str,
    service: str,
    error_type: str,
    root_cause: str,
    affected_files: list[str],
    pr_url: str = "",
) -> dict:
    """
    Full multi-repo intelligence flow.
    Extracts the likely broken dependency from the error type/root cause,
    searches the org for its owner, and opens an upstream issue.
    """
    with start_span("multi_repo_investigation") as span:
        span.set_attribute("incident_id", incident_id)
        span.set_attribute("service",     service)

        # Heuristic: extract likely dependency name from error_type
        dep_hints = []
        if "Import" in error_type or "Module" in error_type:
            # e.g. "ModuleNotFoundError: requests"
            parts = error_type.split(":")
            if len(parts) > 1:
                dep_hints.append(parts[-1].strip().split()[0])
        if root_cause:
            # Look for package names in root cause text
            import re
            candidates = re.findall(r"`([a-z][a-z0-9_\-]+)`", root_cause.lower())
            dep_hints.extend(candidates[:3])

        results = []
        for dep in dep_hints[:2]:  # check top 2 candidates
            result = await find_dependency_owner(dep, incident_id=incident_id)
            if result.get("dependency_found"):
                issue_url = await open_upstream_issue(
                    upstream_repo_name=result["upstream_repo"],
                    dependency_name=dep,
                    incident_id=incident_id,
                    service=service,
                    root_cause=root_cause,
                    downstream_pr_url=pr_url,
                )
                result["issue_url"]    = issue_url
                result["issue_opened"] = bool(issue_url)
                result.pop("_repo_obj", None)
                results.append(result)

        span.set_attribute("upstream_issues_opened",
                           sum(1 for r in results if r.get("issue_opened")))

        return {
            "dep_candidates_checked": len(dep_hints[:2]),
            "upstream_results":       results,
        }
