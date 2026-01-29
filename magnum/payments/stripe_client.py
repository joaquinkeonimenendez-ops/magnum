"""Stripe payment integration for Magnum."""

import stripe
from typing import Optional, Dict, Any
from dataclasses import dataclass


@dataclass
class PaymentLinkResult:
    """Result of creating a payment link."""
    success: bool
    payment_link: Optional[str] = None
    error: Optional[str] = None


class StripePaymentClient:
    """Handles Stripe payment link generation and management."""

    # Pricing constants
    # SETUP_FEE = 49900  # $499.00 in cents
    # MONTHLY_SUBSCRIPTION = 3999  # $39.99 in cents
    # TRIAL_DAYS = 30  # 30-day trial before subscription starts

    # Launch discount pricing - one-time payment only
    SETUP_FEE = 29900  # $299.00 in cents

    def __init__(self, api_key: str):
        """Initialize Stripe client with API key."""
        self.api_key = api_key
        stripe.api_key = api_key

    def create_payment_link(
        self,
        business_name: str,
        city: str,
        lead_id: int,
        business_type: str,
        demo_url: Optional[str] = None
    ) -> PaymentLinkResult:
        """
        Create a Stripe payment link for a business lead.

        Launch pricing: $299 one-time payment (no subscription)

        Args:
            business_name: Name of the business
            city: Business city
            lead_id: Lead ID in our database
            business_type: Type of business (e.g., 'plumber')
            demo_url: Optional demo website URL

        Returns:
            PaymentLinkResult with success status and payment link or error
        """
        try:
            # Create or retrieve products
            setup_product = self._get_or_create_product(
                name="Website Setup Fee",
                description="One-time website setup and customization"
            )

            # Subscription product commented out for launch pricing
            # subscription_product = self._get_or_create_product(
            #     name="Website Hosting & Maintenance",
            #     description="Monthly website hosting, updates, and support"
            # )

            # Create prices
            setup_price = self._get_or_create_price(
                product_id=setup_product.id,
                amount=self.SETUP_FEE,
                currency="usd",
                type="one_time"
            )

            # Subscription price commented out for launch pricing
            # subscription_price = self._get_or_create_price(
            #     product_id=subscription_product.id,
            #     amount=self.MONTHLY_SUBSCRIPTION,
            #     currency="usd",
            #     type="recurring",
            #     recurring_interval="month"
            # )

            # Create payment link - one-time payment only for launch
            payment_link = stripe.PaymentLink.create(
                line_items=[
                    {
                        "price": setup_price.id,
                        "quantity": 1,
                    },
                    # Subscription commented out for launch pricing
                    # {
                    #     "price": subscription_price.id,
                    #     "quantity": 1,
                    # },
                ],
                metadata={
                    "lead_id": str(lead_id),
                    "business_name": business_name,
                    "city": city,
                    "business_type": business_type,
                    "demo_url": demo_url or "",
                },
                custom_text={
                    "submit": {
                        "message": f"Website package for {business_name}"
                    }
                },
                after_completion={
                    "type": "hosted_confirmation",
                    "hosted_confirmation": {
                        "custom_message": f"Thank you for your purchase! Your website for {business_name} will be deployed shortly."
                    }
                },
                allow_promotion_codes=True,
                billing_address_collection="required",
                phone_number_collection={"enabled": True},
                # Subscription data commented out for launch pricing
                # subscription_data={
                #     "trial_period_days": self.TRIAL_DAYS,
                #     "description": f"Website hosting for {business_name}",
                #     "metadata": {
                #         "lead_id": str(lead_id),
                #         "business_name": business_name,
                #     }
                # }
            )

            return PaymentLinkResult(
                success=True,
                payment_link=payment_link.url
            )

        except stripe.error.StripeError as e:
            return PaymentLinkResult(
                success=False,
                error=str(e)
            )
        except Exception as e:
            return PaymentLinkResult(
                success=False,
                error=f"Unexpected error: {str(e)}"
            )

    def _get_or_create_product(self, name: str, description: str) -> stripe.Product:
        """Get existing product or create new one."""
        # Search for existing product by name
        products = stripe.Product.list(active=True, limit=100)
        for product in products.data:
            if product.name == name:
                return product

        # Create new product
        return stripe.Product.create(
            name=name,
            description=description,
            active=True
        )

    def _get_or_create_price(
        self,
        product_id: str,
        amount: int,
        currency: str,
        type: str,
        recurring_interval: Optional[str] = None
    ) -> stripe.Price:
        """Get existing price or create new one."""
        # Search for existing price
        prices = stripe.Price.list(product=product_id, active=True, limit=100)
        for price in prices.data:
            if type == "one_time":
                if price.unit_amount == amount and price.currency == currency and not price.recurring:
                    return price
            elif type == "recurring" and price.recurring:
                if (price.unit_amount == amount and
                    price.currency == currency and
                    price.recurring.interval == recurring_interval):
                    return price

        # Create new price
        price_data = {
            "product": product_id,
            "unit_amount": amount,
            "currency": currency,
        }

        if type == "recurring":
            price_data["recurring"] = {"interval": recurring_interval}

        return stripe.Price.create(**price_data)

    def get_customer_info(self, customer_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve customer information from Stripe."""
        try:
            customer = stripe.Customer.retrieve(customer_id)
            return {
                "id": customer.id,
                "email": customer.email,
                "name": customer.name,
                "phone": customer.phone,
                "created": customer.created,
            }
        except stripe.error.StripeError:
            return None

    def get_subscription_info(self, subscription_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve subscription information from Stripe."""
        try:
            subscription = stripe.Subscription.retrieve(subscription_id)
            return {
                "id": subscription.id,
                "status": subscription.status,
                "current_period_end": subscription.current_period_end,
                "cancel_at_period_end": subscription.cancel_at_period_end,
                "trial_end": subscription.trial_end,
            }
        except stripe.error.StripeError:
            return None

    def get_payment_intent_info(self, payment_intent_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve payment intent information from Stripe."""
        try:
            payment_intent = stripe.PaymentIntent.retrieve(payment_intent_id)
            return {
                "id": payment_intent.id,
                "status": payment_intent.status,
                "amount": payment_intent.amount,
                "currency": payment_intent.currency,
                "created": payment_intent.created,
            }
        except stripe.error.StripeError:
            return None
