"""
nexus/features/voice_briefing.py — Feature 09: Voice Incident Briefing (Twilio)

Calls the on-call engineer via Twilio Voice API for P1 incidents.
Reads a 30-second autonomous briefing with the full incident summary.
"""

import os
from typing import Optional

from nexus.tracing.structured_logger import get_logger
from nexus.tracing.omium_wrapper import start_span

logger = get_logger("VoiceBriefing")

TWIML_TEMPLATE = """\
<?xml version="1.0" encoding="UTF-8"?>
<Response>
  <Pause length="1"/>
  <Say voice="Polly.Matthew" rate="90%">
    This is NexusOps, your autonomous engineering intelligence platform.
    A {severity} incident has been detected in {service}.
    Root cause: {root_cause}.
    Blast radius: {blast_radius_services} downstream services are affected,
    impacting approximately {user_impact} users.
    Estimated revenue impact: {revenue_per_minute} rupees per minute.
    A fix pull request has been opened. The link has been sent to Slack.
    Please review immediately. This call was generated autonomously by NexusOps.
  </Say>
  <Pause length="1"/>
</Response>
"""


async def make_voice_briefing(
    incident_id: str,
    severity: str,
    service: str,
    root_cause: str,
    blast_radius: Optional[dict] = None,
    pr_url: str = "",
) -> dict:
    """
    Place a Twilio voice call to the on-call engineer with incident briefing.
    Only fires for severity P0 or P1.
    Returns dict with call_sid and status.
    """
    if severity not in ("P0", "P1"):
        return {"skipped": True, "reason": f"severity {severity} does not trigger voice call"}

    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    auth_token  = os.getenv("TWILIO_AUTH_TOKEN", "")
    from_number = os.getenv("TWILIO_FROM_NUMBER", "")
    to_number   = os.getenv("ONCALL_PHONE_NUMBER", "")

    if not all([account_sid, auth_token, from_number, to_number]):
        logger.warning("voice_briefing_skipped", reason="twilio_credentials_missing",
                       incident_id=incident_id)
        return {"skipped": True, "reason": "twilio_not_configured"}

    blast = blast_radius or {}
    twiml = TWIML_TEMPLATE.format(
        severity=severity,
        service=service,
        root_cause=(root_cause or "Unknown")[:150],
        blast_radius_services=len(blast.get("affected_services", [])),
        user_impact=f"{blast.get('user_impact', 0):,}",
        revenue_per_minute=f"{blast.get('revenue_per_minute', 0):.2f}",
    )

    with start_span("voice_briefing") as span:
        span.set_attribute("severity",    severity)
        span.set_attribute("incident_id", incident_id)
        span.set_attribute("to_number",   to_number[-4:].rjust(len(to_number), "*"))

        try:
            from twilio.rest import Client as TwilioClient  # type: ignore
            client = TwilioClient(account_sid, auth_token)

            call = client.calls.create(
                twiml=twiml,
                to=to_number,
                from_=from_number,
            )

            span.set_attribute("call_sid",    call.sid)
            span.set_attribute("call_status", call.status)

            logger.info("voice_briefing_placed",
                        incident_id=incident_id,
                        call_sid=call.sid,
                        call_status=call.status,
                        to_number=to_number[-4:])

            return {"call_sid": call.sid, "status": call.status}

        except ImportError:
            logger.warning("voice_briefing_skipped", reason="twilio_not_installed")
            return {"skipped": True, "reason": "pip install twilio"}
        except Exception as e:
            span.set_attribute("error", str(e))
            logger.error("voice_briefing_failed", error=str(e), incident_id=incident_id)
            return {"error": str(e)}
