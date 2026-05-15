"""
nexus/features/evidence_pdf.py — Feature 08: Playwright Evidence PDF

Generates a timestamped PDF evidence report for every incident.
Uses Playwright (async) for screenshots and reportlab for PDF assembly.

PDF structure:
  1. Cover page — incident ID, service, timestamp, severity
  2. Root cause summary + blast radius
  3. Screenshot: GitHub commit diff
  4. Screenshot: Fix PR page
  5. Screenshot: Sentry issue (if URL available)
  6. Screenshot: Jira ticket (if URL available)
  7. Resolution timeline

Saves PDF to /evidence/{incident_id}.pdf
Uploads to Slack as file attachment.
"""

import asyncio
import io
import os
import time
from pathlib import Path
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("EvidencePDF")
EVIDENCE_DIR = Path("./evidence")


def _ensure_evidence_dir():
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)


async def _take_screenshot(url: str, path: str, timeout_ms: int = 15000) -> bool:
    """Take a full-page screenshot of a URL using Playwright (async)."""
    try:
        from playwright.async_api import async_playwright
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            page    = await browser.new_page(viewport={"width": 1400, "height": 900})
            try:
                await page.goto(url, timeout=timeout_ms, wait_until="networkidle")
                await page.screenshot(path=path, full_page=True)
                logger.info("screenshot_taken", url=url, path=path)
                return True
            except Exception as e:
                logger.warning("screenshot_failed", url=url, error=str(e))
                return False
            finally:
                await browser.close()
    except ImportError:
        logger.warning("playwright_not_installed", hint="pip install playwright && playwright install chromium")
        return False
    except Exception as e:
        logger.warning("screenshot_error", error=str(e))
        return False


def _build_pdf(
    incident_id: str,
    service:     str,
    severity:    str,
    root_cause:  str,
    blast_radius: Optional[dict],
    pr_url:      str,
    commit_url:  str,
    sentry_url:  str,
    jira_url:    str,
    screenshots: dict[str, str],   # label -> file path
    timeline:    list[dict],
    output_path: str,
) -> bool:
    """Assemble the PDF using reportlab."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.lib.units import cm
        from reportlab.lib import colors
        from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer,
                                         Table, TableStyle, Image, HRFlowable,
                                         PageBreak)
        from reportlab.lib.enums import TA_CENTER, TA_LEFT

        doc  = SimpleDocTemplate(output_path, pagesize=A4,
                                  topMargin=2*cm, bottomMargin=2*cm,
                                  leftMargin=2*cm, rightMargin=2*cm)
        styles = getSampleStyleSheet()

        # Custom styles
        title_style = ParagraphStyle("title", parent=styles["Title"],
                                      fontSize=22, spaceAfter=6, textColor=colors.HexColor("#0d1929"))
        sub_style   = ParagraphStyle("sub",   parent=styles["Normal"],
                                      fontSize=12, textColor=colors.HexColor("#475569"))
        h2_style    = ParagraphStyle("h2",    parent=styles["Heading2"],
                                      fontSize=14, textColor=colors.HexColor("#0f172a"),
                                      spaceBefore=12, spaceAfter=6)
        body_style  = ParagraphStyle("body",  parent=styles["Normal"],
                                      fontSize=10, leading=14,
                                      textColor=colors.HexColor("#334155"))
        code_style  = ParagraphStyle("code",  parent=styles["Code"],
                                      fontSize=9, leading=13,
                                      textColor=colors.HexColor("#1e293b"),
                                      backColor=colors.HexColor("#f1f5f9"))
        mono_style  = ParagraphStyle("mono",  parent=styles["Normal"],
                                      fontName="Courier", fontSize=9,
                                      textColor=colors.HexColor("#475569"))

        SEV_COLORS = {
            "P0": colors.HexColor("#ef4444"),
            "P1": colors.HexColor("#f59e0b"),
            "P2": colors.HexColor("#eab308"),
            "P3": colors.HexColor("#94a3b8"),
        }
        sev_color = SEV_COLORS.get(severity, colors.HexColor("#94a3b8"))

        story = []

        # ── Cover Page ───────────────────────────────────────────────────
        story.append(Spacer(1, 2*cm))
        story.append(Paragraph("NEXUS INCIDENT EVIDENCE PACKAGE", title_style))
        story.append(HRFlowable(width="100%", thickness=2, color=colors.HexColor("#00e5ff")))
        story.append(Spacer(1, 0.5*cm))

        meta = [
            ["Incident ID",  incident_id],
            ["Service",      service],
            ["Severity",     severity],
            ["Generated",    time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime())],
            ["PR",           pr_url or "Not created"],
        ]
        meta_table = Table(meta, colWidths=[4*cm, 13*cm])
        meta_table.setStyle(TableStyle([
            ("FONTNAME",   (0, 0), (-1, -1), "Helvetica"),
            ("FONTSIZE",   (0, 0), (-1, -1), 10),
            ("FONTNAME",   (0, 0), (0, -1),  "Helvetica-Bold"),
            ("TEXTCOLOR",  (0, 0), (0, -1),  colors.HexColor("#475569")),
            ("BACKGROUND", (0, 0), (-1, 0),  colors.HexColor("#f8fafc")),
            ("ROWBACKGROUNDS", (0, 0), (-1, -1),
             [colors.HexColor("#ffffff"), colors.HexColor("#f8fafc")]),
            ("GRID",       (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
            ("TOPPADDING",    (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ("LEFTPADDING",   (0, 0), (-1, -1), 8),
        ]))

        # Severity badge cell
        sev_row = [
            ["Severity", Paragraph(f'<font color="#{sev_color.hexval()[1:]}">'
                                    f'<b>{severity}</b></font>', body_style)]
        ]
        story.append(meta_table)
        story.append(Spacer(1, 1*cm))

        # ── Root Cause ───────────────────────────────────────────────────
        story.append(Paragraph("Root Cause Summary", h2_style))
        story.append(Paragraph(root_cause or "Under investigation.", body_style))
        story.append(Spacer(1, 0.5*cm))

        # ── Blast Radius ─────────────────────────────────────────────────
        if blast_radius:
            story.append(Paragraph("Blast Radius", h2_style))
            blast_data = [
                ["Affected Services",
                 ", ".join(blast_radius.get("affected_services", []))],
                ["User Impact",
                 f"{blast_radius.get('user_impact', 0):,} users"],
                ["Revenue per Minute",
                 f"₹{blast_radius.get('revenue_per_minute', 0):.2f}"],
                ["Blast Radius Score",
                 f"{blast_radius.get('blast_radius_score', 0) * 100:.0f}%"],
            ]
            blast_table = Table(blast_data, colWidths=[5*cm, 12*cm])
            blast_table.setStyle(TableStyle([
                ("FONTNAME",   (0, 0), (-1, -1), "Helvetica"),
                ("FONTNAME",   (0, 0), (0, -1),  "Helvetica-Bold"),
                ("FONTSIZE",   (0, 0), (-1, -1), 10),
                ("GRID",       (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("TOPPADDING",    (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING",   (0, 0), (-1, -1), 8),
                ("ROWBACKGROUNDS", (0, 0), (-1, -1),
                 [colors.HexColor("#ffffff"), colors.HexColor("#f8fafc")]),
            ]))
            story.append(blast_table)
            story.append(Spacer(1, 0.5*cm))

        # ── Screenshots ──────────────────────────────────────────────────
        for label, img_path in screenshots.items():
            if not img_path or not os.path.exists(img_path):
                continue
            story.append(PageBreak())
            story.append(Paragraph(label, h2_style))
            try:
                img = Image(img_path, width=16*cm, height=10*cm, kind="proportional")
                story.append(img)
                story.append(Spacer(1, 0.3*cm))
                story.append(Paragraph(
                    f"<i>Screenshot captured at {time.strftime('%H:%M:%S UTC', time.gmtime())}</i>",
                    mono_style
                ))
            except Exception as e:
                story.append(Paragraph(f"[Screenshot unavailable: {e}]", body_style))

        # ── Timeline ─────────────────────────────────────────────────────
        if timeline:
            story.append(PageBreak())
            story.append(Paragraph("Resolution Timeline", h2_style))
            tl_data = [["Time", "Event", "Agent"]] + [
                [
                    t.get("time", ""),
                    t.get("event", ""),
                    t.get("agent", ""),
                ]
                for t in timeline
            ]
            tl_table = Table(tl_data, colWidths=[3*cm, 11*cm, 3*cm])
            tl_table.setStyle(TableStyle([
                ("FONTNAME",   (0, 0), (-1, 0),  "Helvetica-Bold"),
                ("FONTNAME",   (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE",   (0, 0), (-1, -1), 9),
                ("BACKGROUND", (0, 0), (-1, 0),  colors.HexColor("#0d1929")),
                ("TEXTCOLOR",  (0, 0), (-1, 0),  colors.white),
                ("GRID",       (0, 0), (-1, -1), 0.5, colors.HexColor("#e2e8f0")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1),
                 [colors.HexColor("#ffffff"), colors.HexColor("#f8fafc")]),
                ("TOPPADDING",    (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING",   (0, 0), (-1, -1), 6),
            ]))
            story.append(tl_table)

        doc.build(story)
        return True

    except ImportError:
        logger.warning("reportlab_not_installed", hint="pip install reportlab")
        return False
    except Exception as e:
        logger.error("pdf_build_failed", error=str(e))
        return False


async def _upload_to_slack(pdf_path: str, incident_id: str, service: str):
    """Upload the evidence PDF to Slack."""
    token   = os.getenv("SLACK_BOT_TOKEN", "")
    channel = os.getenv("SLACK_INCIDENTS_CHANNEL", "#incidents")
    if not token:
        return False
    try:
        from slack_sdk.web.async_client import AsyncWebClient
        client = AsyncWebClient(token=token)
        with open(pdf_path, "rb") as f:
            await client.files_upload_v2(
                channel=channel,
                content=f.read(),
                filename=f"nexus_evidence_{incident_id[:8]}.pdf",
                title=f"Evidence Package — {service} incident {incident_id[:8]}",
                initial_comment=f":page_facing_up: Automated evidence PDF for incident `{incident_id[:8]}`",
            )
        logger.info("evidence_pdf_uploaded", pdf_path=pdf_path)
        return True
    except Exception as e:
        logger.warning("evidence_pdf_upload_failed", error=str(e))
        return False


async def generate_evidence_pdf(
    incident_id: str,
    service:     str,
    severity:    str,
    root_cause:  str,
    blast_radius: Optional[dict] = None,
    pr_url:      str = "",
    commit_url:  str = "",
    sentry_url:  str = "",
    jira_url:    str = "",
    timeline:    Optional[list[dict]] = None,
) -> dict:
    """
    Main evidence packaging flow:
    1. Take Playwright screenshots of all available URLs
    2. Build PDF with reportlab
    3. Upload PDF to Slack

    Returns dict with pdf_path, screenshots_taken, slack_upload_success
    """
    with start_span("evidence_packaging") as span:
        span.set_attribute("incident_id", incident_id)
        span.set_attribute("service",     service)

        _ensure_evidence_dir()
        output_path = str(EVIDENCE_DIR / f"{incident_id}.pdf")

        # ── Screenshots ──────────────────────────────────────────────────
        screenshot_jobs = {}
        if commit_url:
            screenshot_jobs["GitHub Commit Diff"] = (
                commit_url,
                str(EVIDENCE_DIR / f"{incident_id}_commit.png")
            )
        if pr_url:
            screenshot_jobs["Fix Pull Request"] = (
                pr_url,
                str(EVIDENCE_DIR / f"{incident_id}_pr.png")
            )
        if sentry_url:
            screenshot_jobs["Sentry Error Timeline"] = (
                sentry_url,
                str(EVIDENCE_DIR / f"{incident_id}_sentry.png")
            )
        if jira_url:
            screenshot_jobs["Jira Ticket"] = (
                jira_url,
                str(EVIDENCE_DIR / f"{incident_id}_jira.png")
            )

        screenshots_taken = 0
        taken_screenshots: dict[str, str] = {}

        screenshot_tasks = [
            (label, url, path)
            for label, (url, path) in screenshot_jobs.items()
        ]

        results = await asyncio.gather(
            *[_take_screenshot(url, path) for _, url, path in screenshot_tasks],
            return_exceptions=True
        )
        for (label, url, path), ok in zip(screenshot_tasks, results):
            if ok is True:
                screenshots_taken += 1
                taken_screenshots[label] = path

        span.set_attribute("screenshots_taken", screenshots_taken)

        # ── PDF assembly ─────────────────────────────────────────────────
        pdf_ok = _build_pdf(
            incident_id=incident_id,
            service=service,
            severity=severity,
            root_cause=root_cause,
            blast_radius=blast_radius,
            pr_url=pr_url,
            commit_url=commit_url,
            sentry_url=sentry_url,
            jira_url=jira_url,
            screenshots=taken_screenshots,
            timeline=timeline or [],
            output_path=output_path,
        )

        span.set_attribute("pdf_path", output_path if pdf_ok else "")

        # ── Slack upload ─────────────────────────────────────────────────
        slack_ok = False
        if pdf_ok:
            slack_ok = await _upload_to_slack(output_path, incident_id, service)

        span.set_attribute("slack_upload_success", slack_ok)

        logger.info("evidence_pdf_complete",
                    incident_id=incident_id,
                    screenshots=screenshots_taken,
                    pdf_ok=pdf_ok,
                    slack_ok=slack_ok,
                    path=output_path)

        return {
            "pdf_path":           output_path if pdf_ok else None,
            "screenshots_taken":  screenshots_taken,
            "slack_upload_success": slack_ok,
        }
