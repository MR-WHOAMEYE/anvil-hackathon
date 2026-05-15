"""
NEXUS Screenshot Tools — Playwright Browser Automation

Takes full-page screenshots of GitHub PRs using headless Chromium.
"""

import os
import tempfile
from typing import Optional

from nexus.tracing.structured_logger import get_logger

logger = get_logger("ScreenshotTools")


class ScreenshotTools:
    """Playwright-based browser screenshot capture for GitHub PR pages."""

    @staticmethod
    async def capture_screenshot(url: str, incident_id: str, output_dir: str = None) -> Optional[str]:
        """
        Capture a full-page screenshot of a URL.

        Args:
            url: URL to screenshot (e.g., GitHub PR URL)
            incident_id: Incident UUID for unique filename
            output_dir: Output directory (defaults to temp dir)

        Returns:
            Absolute path to the saved screenshot PNG, or None if failed
        """
        if not url:
            logger.warning("screenshot_skipped", reason="no_url")
            return None

        try:
            from playwright.async_api import async_playwright
        except ImportError:
            logger.warning("screenshot_skipped", reason="playwright_not_installed")
            return None

        if output_dir:
            os.makedirs(output_dir, exist_ok=True)
        else:
            output_dir = tempfile.gettempdir()

        screenshot_path = os.path.join(output_dir, f"nexus_pr_{incident_id[:8]}.png")

        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(headless=True)
                context = await browser.new_context(viewport={"width": 1280, "height": 900})
                page = await context.new_page()
                await page.goto(url, wait_until="networkidle", timeout=30000)
                await page.wait_for_timeout(2000)
                await page.screenshot(path=screenshot_path, full_page=True, type="png")
                await browser.close()

            logger.info("screenshot_captured", url=url[:100], path=screenshot_path)
            return screenshot_path
        except Exception as e:
            logger.error("screenshot_failed", url=url[:100], error=str(e))
            return None
