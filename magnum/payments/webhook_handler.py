"""Stripe webhook handler for real-time payment tracking."""

import stripe
from typing import Optional, Dict, Any, Callable
from datetime import datetime
import logging

logger = logging.getLogger(__name__)


class StripeWebhookHandler:
    """Handles Stripe webhook events for payment tracking."""

    def __init__(self, webhook_secret: str, on_payment_success: Optional[Callable] = None):
        """
        Initialize webhook handler.

        Args:
            webhook_secret: Stripe webhook signing secret
            on_payment_success: Optional callback for successful payments
        """
        self.webhook_secret = webhook_secret
        self.on_payment_success = on_payment_success

    def verify_signature(self, payload: bytes, sig_header: str) -> Optional[stripe.Event]:
        """
        Verify webhook signature and construct event.

        Args:
            payload: Raw request body
            sig_header: Stripe-Signature header value

        Returns:
            Verified Stripe Event or None if verification fails
        """
        try:
            event = stripe.Webhook.construct_event(
                payload, sig_header, self.webhook_secret
            )
            return event
        except ValueError:
            logger.error("Invalid payload")
            return None
        except stripe.error.SignatureVerificationError:
            logger.error("Invalid signature")
            return None

    def handle_event(self, event: stripe.Event) -> Dict[str, Any]:
        """
        Process a verified webhook event.

        Returns:
            Dict with event processing results
        """
        event_type = event['type']
        event_data = event['data']['object']

        logger.info(f"Processing webhook event: {event_type}")

        # Map event types to handlers
        handlers = {
            # Setup fee payment events
            'checkout.session.completed': self._handle_checkout_completed,
            'payment_intent.succeeded': self._handle_payment_succeeded,
            'payment_intent.payment_failed': self._handle_payment_failed,

            # Subscription events
            'customer.subscription.created': self._handle_subscription_created,
            'customer.subscription.updated': self._handle_subscription_updated,
            'customer.subscription.deleted': self._handle_subscription_deleted,
            'customer.subscription.trial_will_end': self._handle_trial_ending,

            # Invoice events (monthly payments)
            'invoice.paid': self._handle_invoice_paid,
            'invoice.payment_failed': self._handle_invoice_payment_failed,
            'invoice.payment_action_required': self._handle_payment_action_required,

            # Customer events
            'customer.created': self._handle_customer_created,
            'customer.updated': self._handle_customer_updated,
        }

        handler = handlers.get(event_type)
        if handler:
            return handler(event_data, event)
        else:
            logger.info(f"Unhandled event type: {event_type}")
            return {"status": "unhandled", "event_type": event_type}

    def _handle_checkout_completed(self, session: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle successful checkout session completion."""
        customer_id = session.get('customer')
        subscription_id = session.get('subscription')
        metadata = session.get('metadata', {})
        payment_link_id = session.get('payment_link')
        payment_link_url = None

        # If no metadata, try to get it from the payment link
        if payment_link_id:
            try:
                payment_link = stripe.PaymentLink.retrieve(payment_link_id)
                payment_link_url = payment_link.url
                # Stripe objects need .metadata attribute access, not .get()
                if not metadata.get('lead_id'):
                    metadata = dict(payment_link.metadata) if payment_link.metadata else {}
                    logger.info(f"Retrieved metadata from payment link: {metadata}")
            except Exception as e:
                logger.error(f"Failed to fetch payment link metadata: {e}")

        logger.info(f"Checkout completed for customer {customer_id}, lead_id: {metadata.get('lead_id')}, metadata: {metadata}")

        return {
            "status": "success",
            "event_type": "checkout_completed",
            "customer_id": customer_id,
            "subscription_id": subscription_id,
            "lead_id": metadata.get('lead_id'),
            "metadata": metadata,
            "payment_link_id": payment_link_id,
            "payment_link_url": payment_link_url,
            "pricing_tier": metadata.get('pricing_tier'),
        }

    def _handle_payment_succeeded(self, payment_intent: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle successful payment."""
        customer_id = payment_intent.get('customer')
        amount = payment_intent.get('amount')
        metadata = payment_intent.get('metadata', {})

        logger.info(f"Payment succeeded: ${amount/100:.2f} for customer {customer_id}")

        # Call success callback if provided
        if self.on_payment_success:
            try:
                self.on_payment_success(payment_intent)
            except Exception as e:
                logger.error(f"Error in payment success callback: {e}")

        return {
            "status": "success",
            "event_type": "payment_succeeded",
            "customer_id": customer_id,
            "amount": amount,
            "lead_id": metadata.get('lead_id'),
            "setup_fee_paid": True,
            "setup_fee_paid_at": datetime.utcnow().isoformat(),
        }

    def _handle_payment_failed(self, payment_intent: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle failed payment."""
        customer_id = payment_intent.get('customer')
        amount = payment_intent.get('amount')
        last_payment_error = payment_intent.get('last_payment_error', {})

        logger.warning(f"Payment failed: ${amount/100:.2f} for customer {customer_id}")

        return {
            "status": "failed",
            "event_type": "payment_failed",
            "customer_id": customer_id,
            "amount": amount,
            "last_payment_failed": True,
            "error": last_payment_error.get('message', 'Unknown error'),
        }

    def _handle_subscription_created(self, subscription: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle subscription creation."""
        subscription_id = subscription['id']
        customer_id = subscription.get('customer')
        status = subscription.get('status')
        trial_end = subscription.get('trial_end')
        metadata = subscription.get('metadata', {})

        logger.info(f"Subscription created: {subscription_id} for customer {customer_id}")

        return {
            "status": "success",
            "event_type": "subscription_created",
            "subscription_id": subscription_id,
            "customer_id": customer_id,
            "subscription_status": status,
            "trial_end": trial_end,
            "lead_id": metadata.get('lead_id'),
        }

    def _handle_subscription_updated(self, subscription: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle subscription update."""
        subscription_id = subscription['id']
        customer_id = subscription.get('customer')
        status = subscription.get('status')
        metadata = subscription.get('metadata', {})

        logger.info(f"Subscription updated: {subscription_id}, status: {status}")

        return {
            "status": "success",
            "event_type": "subscription_updated",
            "subscription_id": subscription_id,
            "customer_id": customer_id,
            "subscription_status": status,
            "lead_id": metadata.get('lead_id'),
        }

    def _handle_subscription_deleted(self, subscription: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle subscription cancellation."""
        subscription_id = subscription['id']
        customer_id = subscription.get('customer')
        metadata = subscription.get('metadata', {})

        logger.info(f"Subscription deleted: {subscription_id}")

        return {
            "status": "success",
            "event_type": "subscription_deleted",
            "subscription_id": subscription_id,
            "customer_id": customer_id,
            "subscription_status": "canceled",
            "lead_id": metadata.get('lead_id'),
        }

    def _handle_trial_ending(self, subscription: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle trial ending notification."""
        subscription_id = subscription['id']
        customer_id = subscription.get('customer')
        trial_end = subscription.get('trial_end')

        logger.info(f"Trial ending for subscription {subscription_id}")

        return {
            "status": "success",
            "event_type": "trial_ending",
            "subscription_id": subscription_id,
            "customer_id": customer_id,
            "trial_end": trial_end,
        }

    def _handle_invoice_paid(self, invoice: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle successful invoice payment (monthly subscription)."""
        invoice_id = invoice['id']
        customer_id = invoice.get('customer')
        subscription_id = invoice.get('subscription')
        amount_paid = invoice.get('amount_paid')

        logger.info(f"Invoice paid: {invoice_id}, ${amount_paid/100:.2f}")

        return {
            "status": "success",
            "event_type": "invoice_paid",
            "invoice_id": invoice_id,
            "customer_id": customer_id,
            "subscription_id": subscription_id,
            "amount": amount_paid,
            "last_payment_date": datetime.utcnow().isoformat(),
            "last_payment_failed": False,
        }

    def _handle_invoice_payment_failed(self, invoice: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle failed invoice payment."""
        invoice_id = invoice['id']
        customer_id = invoice.get('customer')
        subscription_id = invoice.get('subscription')
        amount_due = invoice.get('amount_due')

        logger.warning(f"Invoice payment failed: {invoice_id}, ${amount_due/100:.2f}")

        return {
            "status": "failed",
            "event_type": "invoice_payment_failed",
            "invoice_id": invoice_id,
            "customer_id": customer_id,
            "subscription_id": subscription_id,
            "amount": amount_due,
            "last_payment_failed": True,
            "subscription_status": "past_due",
        }

    def _handle_payment_action_required(self, invoice: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle payment requiring additional action (e.g., 3D Secure)."""
        invoice_id = invoice['id']
        customer_id = invoice.get('customer')

        logger.info(f"Payment action required for invoice {invoice_id}")

        return {
            "status": "action_required",
            "event_type": "payment_action_required",
            "invoice_id": invoice_id,
            "customer_id": customer_id,
        }

    def _handle_customer_created(self, customer: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle customer creation."""
        customer_id = customer['id']
        email = customer.get('email')
        metadata = customer.get('metadata', {})

        logger.info(f"Customer created: {customer_id}, email: {email}")

        return {
            "status": "success",
            "event_type": "customer_created",
            "customer_id": customer_id,
            "stripe_customer_id": customer_id,
            "email": email,
            "lead_id": metadata.get('lead_id'),
        }

    def _handle_customer_updated(self, customer: Dict, event: stripe.Event) -> Dict[str, Any]:
        """Handle customer update."""
        customer_id = customer['id']

        logger.info(f"Customer updated: {customer_id}")

        return {
            "status": "success",
            "event_type": "customer_updated",
            "customer_id": customer_id,
        }
