"""Resend email integration for WebsiteSeller."""

import resend
import logging
from typing import Optional
from dataclasses import dataclass

logger = logging.getLogger(__name__)


@dataclass
class EmailResult:
    """Result of sending an email."""
    success: bool
    email_id: Optional[str] = None
    error: Optional[str] = None


class ResendEmailClient:
    """Handles email sending via Resend API."""

    DEFAULT_FROM = "onboarding@resend.dev"

    def __init__(self, api_key: str, from_email: Optional[str] = None):
        """
        Initialize Resend client with API key.

        Args:
            api_key: Resend API key (starts with 're_')
            from_email: Default sender email address
        """
        self.api_key = api_key
        self.from_email = from_email or self.DEFAULT_FROM
        resend.api_key = api_key

    def send(
        self,
        to: str,
        reply_to: str,
        subject: str,
        message: str,
        business_name: str,
    ) -> EmailResult:
        """
        Send an email.

        Args:
            to: Recipient email address
            reply_to: Reply-to email address
            subject: Email subject line
            message: Email message (HTML supported)
            business_name: Name of the business (for email styling)

        Returns:
            EmailResult with success status and email ID or error
        """
        try:
            html = f"""
            <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
                <h2 style="color: #333;">{business_name}</h2>
                <div style="margin: 20px 0;">
                    {message}
                </div>
            </div>
            """

            response = resend.Emails.send({
                "from": self.from_email,
                "to": [to],
                "reply_to": reply_to,
                "subject": subject,
                "html": html,
            })

            logger.info(f"Email sent to {to}: {response.get('id')}")
            return EmailResult(
                success=True,
                email_id=response.get("id")
            )

        except Exception as e:
            logger.error(f"Failed to send email to {to}: {e}")
            return EmailResult(
                success=False,
                error=str(e)
            )
