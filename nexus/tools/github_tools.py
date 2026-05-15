"""
NEXUS GitHub Tools — PR Creation, Branch Management, File Operations

Handles all GitHub interactions: creating branches, committing file changes,
opening pull requests, fetching file content, and running git blame.
All operations are idempotent — safe to call twice.
"""

import base64
from typing import List, Dict, Any, Optional

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger

# Lazy import — PyGithub may not be installed in test environments
try:
    from github import Github, GithubException
    _github_available = True
except ImportError:
    _github_available = False
    Github = None
    GithubException = Exception

logger = get_logger("GitHubTools")


class GitHubTools:
    """
    GitHub operations manager for the NEXUS Fix Agent.

    Provides idempotent methods for branch creation, file commits,
    PR opening, git blame, and file content fetching.

    All operations check for existing resources before creating new ones.
    """

    def __init__(self):
        self._client = None
        self._repo = None
        self._initialized = False

    def _ensure_client(self):
        """Lazily initialize GitHub client."""
        if self._initialized:
            return
        try:
            if settings.GITHUB_TOKEN:
                self._client = Github(settings.GITHUB_TOKEN)
                if settings.GITHUB_REPO:
                    self._repo = self._client.get_repo(settings.GITHUB_REPO)
                self._initialized = True
                logger.info("github_client_initialized", repo=settings.GITHUB_REPO)
            else:
                logger.warning("github_skipped", reason="no_token")
        except GithubException as e:
            logger.error("github_init_failed", error=str(e))

    @property
    def is_available(self) -> bool:
        """Check if GitHub client is properly initialized."""
        self._ensure_client()
        return self._client is not None and self._repo is not None

    async def get_file_content(self, file_path: str, ref: str = "main") -> Optional[str]:
        """
        Fetch the full content of a file from the repository.

        Args:
            file_path: Path to the file within the repo
            ref: Branch or commit ref (default: 'main')

        Returns:
            File content as string, or None if not found
        """
        if not self.is_available:
            logger.warning("github_unavailable", action="get_file_content_skipped")
            return None

        try:
            content = self._repo.get_contents(file_path, ref=ref)
            if isinstance(content, list):
                logger.warning("path_is_directory", path=file_path)
                return None
            decoded = base64.b64decode(content.content).decode("utf-8")
            logger.info("file_fetched", path=file_path, size=len(decoded))
            return decoded
        except GithubException as e:
            logger.error("file_fetch_failed", path=file_path, error=str(e))
            return None

    async def get_git_blame(self, file_path: str) -> Optional[str]:
        """
        Fetch git blame information for a file.

        Uses the GitHub API to get commit history for the file,
        simulating git blame output.

        Args:
            file_path: Path to the file within the repo

        Returns:
            Formatted blame string showing recent commits, or None
        """
        if not self.is_available:
            return None

        try:
            commits = self._repo.get_commits(path=file_path)
            blame_lines = []
            for commit in commits[:10]:
                blame_lines.append(
                    f"{commit.sha[:7]} ({commit.commit.author.name}, "
                    f"{commit.commit.author.date.isoformat()}) — {commit.commit.message.split(chr(10))[0]}"
                )
            result = "\n".join(blame_lines)
            logger.info("git_blame_fetched", path=file_path, commits=len(blame_lines))
            return result
        except GithubException as e:
            logger.error("git_blame_failed", path=file_path, error=str(e))
            return None

    async def get_recent_deploys(self, limit: int = 5) -> List[Dict[str, Any]]:
        """
        Fetch recent deploy timestamps from GitHub releases.

        Args:
            limit: Maximum number of releases to fetch

        Returns:
            List of dicts with tag, date, and author info
        """
        if not self.is_available:
            return []

        try:
            releases = list(self._repo.get_releases()[:limit])
            deploys = []
            for release in releases:
                deploys.append({
                    "tag": release.tag_name,
                    "date": release.published_at.isoformat() if release.published_at else "",
                    "author": release.author.login if release.author else "unknown",
                    "title": release.title or release.tag_name
                })
            logger.info("deploys_fetched", count=len(deploys))
            return deploys
        except GithubException as e:
            logger.error("deploys_fetch_failed", error=str(e))
            return []

    async def create_branch(self, branch_name: str, base_branch: str = "main") -> bool:
        """
        Create a new branch. Idempotent — skips if branch already exists.

        Args:
            branch_name: Name of the new branch (e.g., 'nexus/fix-abc123')
            base_branch: Base branch to create from (default: 'main')

        Returns:
            True if branch was created or already exists
        """
        if not self.is_available:
            return False

        try:
            # Check if branch already exists
            try:
                self._repo.get_branch(branch_name)
                logger.info("branch_exists", branch=branch_name, action="skipped")
                return True
            except GithubException:
                pass

            # Create branch from base
            base_ref = self._repo.get_branch(base_branch)
            self._repo.create_git_ref(
                ref=f"refs/heads/{branch_name}",
                sha=base_ref.commit.sha
            )
            logger.info("branch_created", branch=branch_name, base=base_branch)
            return True
        except GithubException as e:
            logger.error("branch_creation_failed", branch=branch_name, error=str(e))
            return False

    async def commit_file(
        self,
        branch_name: str,
        file_path: str,
        new_content: str,
        commit_message: str
    ) -> bool:
        """
        Commit a file change to a branch.

        Args:
            branch_name: Target branch
            file_path: Path to the file within the repo
            new_content: Complete new file content
            commit_message: Git commit message

        Returns:
            True if commit succeeded
        """
        if not self.is_available:
            return False

        try:
            # Get current file SHA for update
            try:
                current = self._repo.get_contents(file_path, ref=branch_name)
                file_sha = current.sha
            except GithubException:
                file_sha = None

            if file_sha:
                self._repo.update_file(
                    path=file_path,
                    message=commit_message,
                    content=new_content,
                    sha=file_sha,
                    branch=branch_name
                )
            else:
                self._repo.create_file(
                    path=file_path,
                    message=commit_message,
                    content=new_content,
                    branch=branch_name
                )

            logger.info("file_committed", path=file_path, branch=branch_name)
            return True
        except GithubException as e:
            logger.error("commit_failed", path=file_path, error=str(e))
            return False

    async def open_pull_request(
        self,
        branch_name: str,
        title: str,
        body: str,
        base_branch: str = "main"
    ) -> Optional[str]:
        """
        Open a pull request. Idempotent — returns existing PR URL if one exists.

        Args:
            branch_name: Head branch with changes
            title: PR title
            body: PR body in markdown
            base_branch: Target branch (default: 'main')

        Returns:
            PR URL string, or None if failed
        """
        if not self.is_available:
            return None

        try:
            # Check for existing open PR with same head branch
            existing_prs = self._repo.get_pulls(
                state="open",
                head=f"{self._repo.owner.login}:{branch_name}"
            )
            for pr in existing_prs:
                logger.info("pr_exists", pr_url=pr.html_url, action="skipped")
                return pr.html_url

            # Create new PR
            pr = self._repo.create_pull(
                title=title,
                body=body,
                head=branch_name,
                base=base_branch
            )
            logger.info("pr_created", pr_url=pr.html_url, number=pr.number)
            return pr.html_url
        except GithubException as e:
            logger.error("pr_creation_failed", branch=branch_name, error=str(e))
            return None

    async def create_fix_pr(
        self,
        incident_id: str,
        hypothesis: str,
        confidence: float,
        root_cause_category: str,
        affected_files: List[str],
        file_changes: Dict[str, str],
        research_sources: List[str] = None,
        source_url: str = ""
    ) -> Dict[str, Any]:
        """
        Complete PR creation workflow: branch → commit all files → open PR.

        Args:
            incident_id: Incident UUID for branch naming
            hypothesis: Root cause hypothesis for PR body
            confidence: Confidence score
            root_cause_category: Root cause category
            affected_files: List of file paths being changed
            file_changes: Dict mapping file_path → new_content
            research_sources: List of evidence source URLs
            source_url: Original incident source URL

        Returns:
            Dict with pr_url, branch_name, files_changed
        """
        branch_name = f"nexus/fix-{incident_id[:12]}"

        # Step 1: Create branch
        branch_created = await self.create_branch(branch_name)
        if not branch_created:
            return {"pr_url": None, "branch_name": branch_name, "files_changed": 0}

        # Step 2: Commit each changed file
        files_committed = 0
        for file_path, new_content in file_changes.items():
            commit_msg = f"[NEXUS] Auto-fix: {root_cause_category} | incident {incident_id[:8]}"
            success = await self.commit_file(branch_name, file_path, new_content, commit_msg)
            if success:
                files_committed += 1

        # Step 3: Build PR body
        affected_list = "\n".join(f"- `{f}`" for f in affected_files)
        sources_list = "\n".join(f"- [{url}]({url})" for url in (research_sources or []))

        pr_body = f"""## Root Cause
{hypothesis}

## Confidence Score
{confidence * 100:.0f}% (threshold: 82%)

## Root Cause Category
{root_cause_category}

## Affected Files
{affected_list}

## Evidence Sources
{sources_list if sources_list else "N/A"}

## Linked Issue
{source_url if source_url else "N/A"}

---
*This PR was opened autonomously by NEXUS. Human review recommended before merging.*
"""

        # Step 4: Open PR
        pr_title = f"[NEXUS] Fix: {hypothesis[:80]}"
        pr_url = await self.open_pull_request(branch_name, pr_title, pr_body)

        return {
            "pr_url": pr_url,
            "branch_name": branch_name,
            "files_changed": files_committed
        }
