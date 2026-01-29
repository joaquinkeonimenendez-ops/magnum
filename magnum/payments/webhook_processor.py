"""Webhook processor that updates database based on Stripe webhook events."""

import logging
from typing import Dict, Any
from ..database.connection import DatabaseConnection
from ..database.repository import LeadRepository

logger = logging.getLogger(__name__)


class WebhookProcessor:
    """Processes Stripe webhook events and updates the database."""

    def __init__(self, db: DatabaseConnection, business_type: str):
        """
        Initialize webhook processor.

        Args:
            db: Database connection
            business_type: Business type to process webhooks for
        """
        self.db = db
        self.business_type = business_type
        self.lead_repo = LeadRepository(db, business_type)

    def process_webhook_event(self, event_data: Dict[str, Any]) -> None:
        """
        Process a webhook event and update the database accordingly.

        Args:
            event_data: Processed webhook event data from StripeWebhookHandler
        """
        event_type = event_data.get('event_type')

        if not event_type:
            logger.warning("Received webhook event with no event_type")
            return

        # Map event types to handler methods
        handlers = {
            'checkout_completed': self._handle_checkout_completed,
            'payment_succeeded': self._handle_payment_succeeded,
            'payment_failed': self._handle_payment_failed,
            'subscription_created': self._handle_subscription_created,
            'subscription_updated': self._handle_subscription_updated,
            'subscription_deleted': self._handle_subscription_deleted,
            'invoice_paid': self._handle_invoice_paid,
            'invoice_payment_failed': self._handle_invoice_payment_failed,
            'customer_created': self._handle_customer_created,
        }

        handler = handlers.get(event_type)
        if handler:
            try:
                handler(event_data)
            except Exception as e:
                logger.error(f"Error processing webhook event {event_type}: {e}")
        else:
            logger.debug(f"No handler for event type: {event_type}")

    def _get_lead_from_event(self, event_data: Dict[str, Any]):
        """Get lead from event data using various identifiers."""
        # Try to get lead by ID from metadata
        lead_id = event_data.get('lead_id')
        if lead_id:
            try:
                return self.lead_repo.get_by_id(int(lead_id))
            except (ValueError, TypeError):
                pass

        # Try to get lead by customer ID
        customer_id = event_data.get('customer_id')
        if customer_id:
            return self.lead_repo.get_lead_by_customer_id(customer_id)

        # Try to get lead by subscription ID
        subscription_id = event_data.get('subscription_id')
        if subscription_id:
            return self.lead_repo.get_lead_by_subscription_id(subscription_id)

        # Try to get lead by payment link URL (standard or discount)
        payment_link_url = event_data.get('payment_link_url')
        if payment_link_url:
            return self.lead_repo.get_lead_by_payment_link(payment_link_url)

        return None

    def _handle_checkout_completed(self, event_data: Dict[str, Any]) -> None:
        """Handle checkout session completion."""
        logger.info(f"Processing checkout_completed: lead_id={event_data.get('lead_id')}, customer_id={event_data.get('customer_id')}, business_type={self.business_type}")
        lead = self._get_lead_from_event(event_data)
        if not lead:
            logger.warning(f"Could not find lead for checkout_completed event: lead_id={event_data.get('lead_id')}, customer_id={event_data.get('customer_id')}")
            return

        customer_id = event_data.get('customer_id')
        subscription_id = event_data.get('subscription_id')

        logger.info(f"Checkout completed for lead {lead.id}: {lead.business_name}")

        # Set setup_fee_paid=True here because payment_intent.succeeded fires
        # before the customer is linked, so it can't find the lead to update
        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            customer_id=customer_id,
            subscription_id=subscription_id,
            setup_fee_paid=True
        )

    def _handle_payment_succeeded(self, event_data: Dict[str, Any]) -> None:
        """Handle successful setup fee payment."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            # This often fires before checkout.session.completed links the customer
            logger.debug(f"Could not find lead for payment_succeeded event (may be linked later)")
            return

        logger.info(f"Setup fee paid for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            setup_fee_paid=True,
            last_payment_failed=False
        )

    def _handle_payment_failed(self, event_data: Dict[str, Any]) -> None:
        """Handle failed payment."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            logger.warning(f"Could not find lead for payment_failed event")
            return

        logger.warning(f"Payment failed for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            last_payment_failed=True
        )

    def _handle_subscription_created(self, event_data: Dict[str, Any]) -> None:
        """Handle subscription creation."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            # This often fires before checkout.session.completed links the customer
            logger.debug(f"Could not find lead for subscription_created event (may be linked later)")
            return

        subscription_id = event_data.get('subscription_id')
        subscription_status = event_data.get('subscription_status')

        logger.info(f"Subscription created for lead {lead.id}: {lead.business_name}, status: {subscription_status}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            subscription_id=subscription_id,
            subscription_status=subscription_status
        )

    def _handle_subscription_updated(self, event_data: Dict[str, Any]) -> None:
        """Handle subscription status update."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            logger.warning(f"Could not find lead for subscription_updated event")
            return

        subscription_status = event_data.get('subscription_status')

        logger.info(f"Subscription updated for lead {lead.id}: {lead.business_name}, status: {subscription_status}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            subscription_status=subscription_status
        )

    def _handle_subscription_deleted(self, event_data: Dict[str, Any]) -> None:
        """Handle subscription cancellation."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            logger.warning(f"Could not find lead for subscription_deleted event")
            return

        logger.info(f"Subscription canceled for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            subscription_status='canceled'
        )

    def _handle_invoice_paid(self, event_data: Dict[str, Any]) -> None:
        """Handle successful invoice payment (setup fee or monthly)."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            # May fire before checkout.session.completed links the customer
            logger.debug(f"Could not find lead for invoice_paid event (may be linked later)")
            return

        logger.info(f"Invoice paid for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_last_payment_date(lead.id)
        # Don't override subscription_status here - let subscription_created/updated
        # handle the actual status. invoice_paid fires for setup fee too while trialing.
        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            last_payment_failed=False
        )

    def _handle_invoice_payment_failed(self, event_data: Dict[str, Any]) -> None:
        """Handle failed monthly payment."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            logger.warning(f"Could not find lead for invoice_payment_failed event")
            return

        subscription_status = event_data.get('subscription_status', 'past_due')

        logger.warning(f"Invoice payment failed for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            subscription_status=subscription_status,
            last_payment_failed=True
        )

    def _handle_customer_created(self, event_data: Dict[str, Any]) -> None:
        """Handle customer creation."""
        lead = self._get_lead_from_event(event_data)
        if not lead:
            # This always fires before checkout.session.completed links the customer
            logger.debug(f"Could not find lead for customer_created event (will be linked by checkout.session.completed)")
            return

        customer_id = event_data.get('stripe_customer_id')

        logger.info(f"Customer created for lead {lead.id}: {lead.business_name}")

        self.lead_repo.update_payment_status(
            lead_id=lead.id,
            customer_id=customer_id
        )
