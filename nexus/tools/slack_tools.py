"""
NEXUS Slack Tools — Block Kit Messaging + File Upload

Posts structured incident notifications to Slack with Block Kit formatting,
and uploads PR screenshots as file attachments.
"""

from typing import Optional, Dict, Any

from nexus.config import settings
from nexus.tracing.structured_logger import get_logger

logger = get_logger("SlackTools")

SEVERITY_EMOJI = {"P0": "🔴", "P1": "🟠", "P2": "🟡", "P3": "⚪"}


class SlackTools:
    """Slack integration for incident notifications and PR screenshot uploads."""

    def __init__(self):
        self._client = None
        self._available = False

    def _ensure_client(self):
        if self._client is not None:
            return
        try:
            if settings.SLACK_BOT_TOKEN:
                from slack_sdk import WebClient
                self._client = WebClient(token=settings.SLACK_BOT_TOKEN)
                self._available = True
                logger.info("slack_initialized")
            else:
                logger.warning("slack_skipped", reason="no_token")
        except ImportError:
            logger.warning("slack_skipped", reason="library_not_installed")
        except Exception as e:
            logger.error("slack_init_failed", error=str(e))

    @property
    def is_available(self) -> bool:
        self._ensure_client()
        return self._available

    def _build_incident_blocks(
        self, incident_id: str, severity: str, hypothesis: str,
        confidence: float, root_cause_category: str, action: str, pr_url: str = ""
    ) -> list:
        """Build Block Kit payload for incident notification."""
        emoji = SEVERITY_EMOJI.get(severity, "⚪")
        blocks = [
            {
                "type": "header",
                "text": {
                    "type": "plain_text",
                    "text": f"{emoji} [{severity}] Incident {incident_id[:8]}"
                }
            },
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": f"*Root Cause:*\n{hypothesis}"
                }
            },
            {
                "type": "context",
                "elements": [
                    {"type": "mrkdwn", "text": f"*Confidence:* {confidence * 100:.0f}%"},
                    {"type": "mrkdwn", "text": f"*Category:* {root_cause_category}"},
                    {"type": "mrkdwn", "text": f"*Action:* {action}"},
                ]
            }
        ]

        if pr_url:
            blocks.append({
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "text": {"type": "plain_text", "text": "View PR"},
                        "style": "primary",
                        "url": pr_url
                    }
                ]
            })

        return blocks

    async def post_incident_message(
        self, incident_id: str, severity: str, hypothesis: str,
        confidence: float, root_cause_category: str, action: str,
        pr_url: str = "", channel: str = None
    ) -> Optional[str]:
        """
        Post a Block Kit incident notification to Slack.

        Args:
            incident_id: Incident UUID
            severity: P0-P3
            hypothesis: Root cause hypothesis
            confidence: Confidence score (0.0-1.0)
            root_cause_category: Root cause category
            action: Action taken
            pr_url: GitHub PR URL
            channel: Override channel (defaults to config)

        Returns:
            Slack message timestamp (ts) for threading, or None
        """
        if not self.is_available:
            return None

        try:
            channel = channel or settings.SLACK_INCIDENTS_CHANNEL
            blocks = self._build_incident_blocks(
                incident_id, severity, hypothesis, confidence,
                root_cause_category, action, pr_url
            )

            response = self._client.chat_postMessage(
                channel=channel,
                blocks=blocks,
                text=f"[{severity}] Incident {incident_id[:8]}: {hypothesis[:100]}"
            )

            ts = response.get("ts", "")
            logger.info("slack_message_posted", channel=channel, ts=ts)
            return ts
        except Exception as e:
            logger.error("slack_post_failed", error=str(e))
            return None

    async def upload_screenshot(
        self, screenshot_path: str, incident_id: str,
        pr_url: str = "", channel: str = None
    ) -> bool:
        """
        Upload PR screenshot to Slack channel.

        Args:
            screenshot_path: Local file path to the screenshot PNG
            incident_id: Incident UUID
            pr_url: PR URL for comment text
            channel: Override channel

        Returns:
            True if upload succeeded
        """
        if not self.is_available or not screenshot_path:
            return False

        try:
            channel = channel or settings.SLACK_INCIDENTS_CHANNEL
            self._client.files_upload_v2(
                channel=channel,
                file=screenshot_path,
                initial_comment=f"PR screenshot: {pr_url}" if pr_url else "PR screenshot",
                filename=f"nexus_pr_{incident_id[:8]}.png"
            )
            logger.info("screenshot_uploaded", channel=channel)
            return True
        except Exception as e:
            logger.error("screenshot_upload_failed", error=str(e))
            return False

    async def post_escalation_message(
        self, incident_id: str, confidence: float,
        loop_count: int, investigation_json: str, channel: str = None
    ) -> Optional[str]:
        """
        Post human escalation message when confidence is below threshold.

        Args:
            incident_id: Incident UUID
            confidence: Final confidence score
            loop_count: Number of reasoning passes completed
            investigation_json: Full investigation result as JSON string
            channel: Override channel

        Returns:
            Slack message timestamp, or None
        """
        if not self.is_available:
            return None

        try:
            channel = channel or settings.SLACK_INCIDENTS_CHANNEL
            text = (
                f"⚠️ Human review required — NEXUS reached only "
                f"{confidence * 100:.0f}% confidence after {loop_count} "
                f"reasoning passes. Full investigation context attached."
            )

            response = self._client.chat_postMessage(
                channel=channel,
                text=text,
                attachments=[{
                    "color": "#FF9800",
                    "title": "Full Investigation Context",
                    "text": investigation_json[:3000]
                }]
            )
            ts = response.get("ts", "")
            logger.info("escalation_posted", channel=channel, ts=ts)
            return ts
        except Exception as e:
            logger.error("escalation_post_failed", error=str(e))
            return None
