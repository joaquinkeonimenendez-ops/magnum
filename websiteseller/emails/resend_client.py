"""Resend email integration for WebsiteSeller."""

import resend
import logging
from typing import Optional, List, Dict, Any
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

    def __init__(self, api_key: str):
        """
        Initialize Resend client with API key.

        Args:
            api_key: Resend API key (starts with 're_')
        """
        self.api_key = api_key
        resend.api_key = api_key

    def send_email(
        self,
        to: str | List[str],
        subject: str,
        html: Optional[str] = None,
        text: Optional[str] = None,
        from_email: Optional[str] = None,
        reply_to: Optional[str] = None,
        cc: Optional[List[str]] = None,
        bcc: Optional[List[str]] = None,
        tags: Optional[List[Dict[str, str]]] = None,
    ) -> EmailResult:
        """
        Send an email via Resend.

        Args:
            to: Recipient email address(es)
            subject: Email subject line
            html: HTML content of the email
            text: Plain text content of the email
            from_email: Sender email (defaults to DEFAULT_FROM)
            reply_to: Reply-to email address
            cc: CC recipient email addresses
            bcc: BCC recipient email addresses
            tags: List of tag dicts with 'name' and 'value' keys

        Returns:
            EmailResult with success status and email ID or error
        """
        try:
            params: Dict[str, Any] = {
                "from": from_email or self.DEFAULT_FROM,
                "to": to if isinstance(to, list) else [to],
                "subject": subject,
            }

            if html:
                params["html"] = html
            if text:
                params["text"] = text
            if reply_to:
                params["reply_to"] = reply_to
            if cc:
                params["cc"] = cc
            if bcc:
                params["bcc"] = bcc
            if tags:
                params["tags"] = tags

            response = resend.Emails.send(params)

            return EmailResult(
                success=True,
                email_id=response.get("id")
            )

        except resend.exceptions.ResendError as e:
            logger.error(f"Resend API error: {e}")
            return EmailResult(
                success=False,
                error=str(e)
            )
        except Exception as e:
            logger.error(f"Unexpected error sending email: {e}")
            return EmailResult(
                success=False,
                error=f"Unexpected error: {str(e)}"
            )

    def send_welcome_email(
        self,
        to: str,
        business_name: str,
        demo_url: Optional[str] = None,
    ) -> EmailResult:
        """
        Send a welcome email to a new lead.

        Args:
            to: Recipient email address
            business_name: Name of the business
            demo_url: URL to the demo website

        Returns:
            EmailResult with success status
        """
        subject = f"Your Website Preview for {business_name}"

        html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <h1 style="color: #333;">Welcome, {business_name}!</h1>
            <p>We've created a custom website preview just for you.</p>
            {"<p><a href='" + demo_url + "' style='background-color: #007bff; color: white; padding: 12px 24px; text-decoration: none; border-radius: 4px; display: inline-block;'>View Your Website</a></p>" if demo_url else ""}
            <p>If you have any questions, just reply to this email.</p>
            <p>Best regards,<br>The WebsiteSeller Team</p>
        </div>
        """

        return self.send_email(
            to=to,
            subject=subject,
            html=html,
            tags=[{"name": "type", "value": "welcome"}]
        )

    def send_payment_confirmation(
        self,
        to: str,
        business_name: str,
        amount: str,
    ) -> EmailResult:
        """
        Send a payment confirmation email.

        Args:
            to: Recipient email address
            business_name: Name of the business
            amount: Payment amount (formatted string, e.g., "$499.00")

        Returns:
            EmailResult with success status
        """
        subject = f"Payment Confirmed - {business_name} Website"

        html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <h1 style="color: #28a745;">Payment Confirmed!</h1>
            <p>Thank you for your payment of <strong>{amount}</strong> for {business_name}.</p>
            <p>Your website is now being set up. We'll notify you once it's live!</p>
            <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
            <p style="color: #666; font-size: 14px;">
                If you have any questions, just reply to this email.
            </p>
        </div>
        """

        return self.send_email(
            to=to,
            subject=subject,
            html=html,
            tags=[{"name": "type", "value": "payment_confirmation"}]
        )

    def send_website_live(
        self,
        to: str,
        business_name: str,
        website_url: str,
    ) -> EmailResult:
        """
        Send notification that the website is live.

        Args:
            to: Recipient email address
            business_name: Name of the business
            website_url: URL of the live website

        Returns:
            EmailResult with success status
        """
        subject = f"Your Website is Live! - {business_name}"

        html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <h1 style="color: #28a745;">Your Website is Live!</h1>
            <p>Great news! The website for <strong>{business_name}</strong> is now live and ready for customers.</p>
            <p>
                <a href="{website_url}" style="background-color: #28a745; color: white; padding: 12px 24px; text-decoration: none; border-radius: 4px; display: inline-block;">
                    Visit Your Website
                </a>
            </p>
            <p style="margin-top: 20px;">Your website URL: <a href="{website_url}">{website_url}</a></p>
            <hr style="border: none; border-top: 1px solid #eee; margin: 20px 0;">
            <p style="color: #666; font-size: 14px;">
                Need changes? Just reply to this email and let us know.
            </p>
        </div>
        """

        return self.send_email(
            to=to,
            subject=subject,
            html=html,
            tags=[{"name": "type", "value": "website_live"}]
        )

    def send_follow_up(
        self,
        to: str,
        business_name: str,
        demo_url: Optional[str] = None,
    ) -> EmailResult:
        """
        Send a follow-up email to a lead.

        Args:
            to: Recipient email address
            business_name: Name of the business
            demo_url: URL to the demo website

        Returns:
            EmailResult with success status
        """
        subject = f"Following Up - {business_name} Website"

        html = f"""
        <div style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto;">
            <h1 style="color: #333;">Hi there!</h1>
            <p>I wanted to follow up on the website preview we created for <strong>{business_name}</strong>.</p>
            {"<p>You can still view it here: <a href='" + demo_url + "'>" + demo_url + "</a></p>" if demo_url else ""}
            <p>Do you have any questions or would you like any changes to the design?</p>
            <p>Best regards,<br>The WebsiteSeller Team</p>
        </div>
        """

        return self.send_email(
            to=to,
            subject=subject,
            html=html,
            tags=[{"name": "type", "value": "follow_up"}]
        )
