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


@dataclass
class PaymentLinksResult:
    """Result of creating both standard and discount payment links."""
    success: bool
    standard_link: Optional[str] = None
    discount_link: Optional[str] = None
    error: Optional[str] = None


class StripePaymentClient:
    """Handles Stripe payment link generation and management."""

    # Pricing constants
    SETUP_FEE_STANDARD = 39900  # $399.00 in cents
    SETUP_FEE_DISCOUNT = 24900  # $249.00 in cents (negotiation)
    MONTHLY_SUBSCRIPTION = 2999  # $29.99 in cents
    TRIAL_DAYS = 30  # 30-day trial before subscription starts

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
        demo_url: Optional[str] = None,
        setup_fee_cents: Optional[int] = None,
        pricing_tier: str = "standard",
    ) -> PaymentLinkResult:
        """
        Create a Stripe payment link for a business lead.

        Pricing: setup fee + $29.99/month (30-day trial)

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

            subscription_product = self._get_or_create_product(
                name="Website Hosting & Maintenance",
                description="Monthly website hosting, updates, and support"
            )

            # Create prices
            setup_amount = setup_fee_cents if setup_fee_cents is not None else self.SETUP_FEE_STANDARD
            setup_price = self._get_or_create_price(
                product_id=setup_product.id,
                amount=setup_amount,
                currency="usd",
                type="one_time"
            )

            subscription_price = self._get_or_create_price(
                product_id=subscription_product.id,
                amount=self.MONTHLY_SUBSCRIPTION,
                currency="usd",
                type="recurring",
                recurring_interval="month"
            )

            # Create payment link for setup + subscription
            payment_link = stripe.PaymentLink.create(
                line_items=[
                    {
                        "price": setup_price.id,
                        "quantity": 1,
                    },
                    {
                        "price": subscription_price.id,
                        "quantity": 1,
                    },
                ],
                metadata={
                    "lead_id": str(lead_id),
                    "business_name": business_name,
                    "city": city,
                    "business_type": business_type,
                    "demo_url": demo_url or "",
                    "pricing_tier": pricing_tier,
                    "setup_fee_cents": str(setup_amount),
                },
                custom_text={
                    "submit": {
                        "message": f"Website package for {business_name}"
                    },
                    "terms_of_service_acceptance": {
                        "message": "By completing this purchase, you agree to our [Terms of Service](https://web-demos.pages.dev/terms). Setup fees are non-refundable once work begins. Monthly hosting and maintenance is billed automatically and may be canceled at any time."
                    }
                },
                consent_collection={
                    "terms_of_service": "required"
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
                subscription_data={
                    "trial_period_days": self.TRIAL_DAYS,
                    "description": f"Website hosting for {business_name}",
                    "metadata": {
                        "lead_id": str(lead_id),
                        "business_name": business_name,
                        "pricing_tier": pricing_tier,
                    }
                }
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

    def create_payment_links(
        self,
        business_name: str,
        city: str,
        lead_id: int,
        business_type: str,
        demo_url: Optional[str] = None
    ) -> PaymentLinksResult:
        """Create both standard and discount payment links."""
        standard = self.create_payment_link(
            business_name=business_name,
            city=city,
            lead_id=lead_id,
            business_type=business_type,
            demo_url=demo_url,
            setup_fee_cents=self.SETUP_FEE_STANDARD,
            pricing_tier="standard",
        )
        if not standard.success or not standard.payment_link:
            return PaymentLinksResult(success=False, error=standard.error or "Failed to create standard payment link")

        discount = self.create_payment_link(
            business_name=business_name,
            city=city,
            lead_id=lead_id,
            business_type=business_type,
            demo_url=demo_url,
            setup_fee_cents=self.SETUP_FEE_DISCOUNT,
            pricing_tier="discount",
        )
        if not discount.success or not discount.payment_link:
            return PaymentLinksResult(success=False, error=discount.error or "Failed to create discount payment link")

        return PaymentLinksResult(
            success=True,
            standard_link=standard.payment_link,
            discount_link=discount.payment_link,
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
