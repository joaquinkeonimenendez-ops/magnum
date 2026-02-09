"""Data models for Magnum."""

from dataclasses import dataclass, field
from datetime import datetime, date
from enum import Enum
from typing import Optional, List, Dict, Any
import math
import json


class LeadStatus(Enum):
    """Possible statuses for a lead."""
    NEW = "new"
    SOLD = "sold"
    IGNORED = "ignored"
    FOLLOW_UP = "follow_up"
    REJECTED = "rejected"


class VariantStatus(Enum):
    """Possible statuses for a template variant."""
    AVAILABLE = "available"
    IN_USE = "in_use"
    RETIRED = "retired"


class GenerationStatus(Enum):
    """Possible statuses for a generation job."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"


class DemoStatus(Enum):
    """Possible statuses for a demo."""
    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    ASSIGNED = "assigned"
    DEPLOYED = "deployed"
    ARCHIVED = "archived"


class InteractionType(Enum):
    """Types of interactions logged."""
    STATUS_CHANGE = "status_change"
    CALL = "call"
    EMAIL = "email"
    NOTE = "note"
    DEMO_VIEWED = "demo_viewed"


@dataclass
class Lead:
    """Represents a business lead."""
    id: Optional[int] = None
    city: str = ""
    business_name: str = ""
    rating: Optional[float] = None
    review_count: int = 0
    address: Optional[str] = None
    phone: Optional[str] = None
    google_maps_url: Optional[str] = None
    priority_score: float = 0.0
    status: LeadStatus = LeadStatus.NEW
    status_updated_at: Optional[datetime] = None
    follow_up_date: Optional[date] = None
    follow_up_notes: Optional[str] = None
    demo_id: Optional[int] = None
    demo_url: Optional[str] = None
    is_enriched: bool = False
    enriched_at: Optional[datetime] = None
    ignore_count: int = 0
    ignore_history: List[str] = field(default_factory=list)
    import_batch_id: Optional[str] = None
    stripe_payment_link: Optional[str] = None
    stripe_payment_link_discount: Optional[str] = None
    stripe_customer_id: Optional[str] = None
    stripe_subscription_id: Optional[str] = None
    setup_fee_paid: bool = False
    setup_fee_paid_at: Optional[datetime] = None
    subscription_status: Optional[str] = None
    subscription_start_date: Optional[datetime] = None
    last_payment_date: Optional[datetime] = None
    last_payment_failed: bool = False
    deployed: bool = False
    deployed_at: Optional[datetime] = None
    is_active: bool = True
    website_checked: bool = False
    business_type_checked: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @staticmethod
    def calculate_priority_score(rating: Optional[float], review_count: int) -> float:
        """Calculate priority score: rating * log10(review_count + 1)."""
        if rating is None or rating == 0:
            return 0.0
        return rating * math.log10(review_count + 1)

    def __post_init__(self):
        if self.priority_score == 0.0 and self.rating is not None:
            self.priority_score = self.calculate_priority_score(
                self.rating, self.review_count
            )

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'Lead':
        """Create Lead from database row dict."""
        return cls(
            id=row.get('id'),
            city=row.get('city', ''),
            business_name=row.get('business_name', ''),
            rating=row.get('rating'),
            review_count=row.get('review_count', 0),
            address=row.get('address'),
            phone=row.get('phone'),
            google_maps_url=row.get('google_maps_url'),
            priority_score=row.get('priority_score', 0.0),
            status=LeadStatus(row.get('status', 'new')),
            status_updated_at=row.get('status_updated_at'),
            follow_up_date=row.get('follow_up_date'),
            follow_up_notes=row.get('follow_up_notes'),
            demo_id=row.get('demo_id'),
            demo_url=row.get('demo_url'),
            is_enriched=bool(row.get('is_enriched', 0)),
            enriched_at=row.get('enriched_at'),
            ignore_count=row.get('ignore_count', 0),
            ignore_history=json.loads(row.get('ignore_history') or '[]'),
            import_batch_id=row.get('import_batch_id'),
            stripe_payment_link=row.get('stripe_payment_link'),
            stripe_payment_link_discount=row.get('stripe_payment_link_discount'),
            stripe_customer_id=row.get('stripe_customer_id'),
            stripe_subscription_id=row.get('stripe_subscription_id'),
            setup_fee_paid=bool(row.get('setup_fee_paid', 0)),
            setup_fee_paid_at=row.get('setup_fee_paid_at'),
            subscription_status=row.get('subscription_status'),
            subscription_start_date=row.get('subscription_start_date'),
            last_payment_date=row.get('last_payment_date'),
            last_payment_failed=bool(row.get('last_payment_failed', 0)),
            deployed=bool(row.get('deployed', 0)),
            deployed_at=row.get('deployed_at'),
            is_active=bool(row.get('is_active', 1)),
            website_checked=bool(row.get('website_checked', 0)),
            business_type_checked=bool(row.get('business_type_checked', 0)),
            created_at=row.get('created_at'),
            updated_at=row.get('updated_at'),
        )


@dataclass
class Interaction:
    """Represents an interaction with a lead."""
    id: Optional[int] = None
    lead_id: int = 0
    interaction_type: InteractionType = InteractionType.NOTE
    old_value: Optional[str] = None
    new_value: Optional[str] = None
    notes: Optional[str] = None
    created_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'Interaction':
        """Create Interaction from database row dict."""
        return cls(
            id=row.get('id'),
            lead_id=row.get('lead_id', 0),
            interaction_type=InteractionType(row.get('interaction_type', 'note')),
            old_value=row.get('old_value'),
            new_value=row.get('new_value'),
            notes=row.get('notes'),
            created_at=row.get('created_at'),
        )


@dataclass
class TemplateVariant:
    """Represents a website template variant."""
    id: Optional[int] = None
    variant_name: str = ""
    folder_path: str = ""
    style_description: Optional[str] = None
    color_scheme: Optional[Dict[str, str]] = None
    times_used: int = 0
    last_used_at: Optional[datetime] = None
    status: VariantStatus = VariantStatus.AVAILABLE
    assigned_demo_id: Optional[int] = None
    retired_at: Optional[datetime] = None
    queue_position: Optional[int] = None
    retired_to_customer: Optional[str] = None
    created_at: Optional[datetime] = None

    @property
    def is_available(self) -> bool:
        """Backwards compatibility property."""
        return self.status == VariantStatus.AVAILABLE

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'TemplateVariant':
        """Create TemplateVariant from database row dict."""
        color_scheme = row.get('color_scheme')
        if color_scheme and isinstance(color_scheme, str):
            color_scheme = json.loads(color_scheme)

        # Handle both old (is_available) and new (status) schema
        status_str = row.get('status')
        if status_str:
            status = VariantStatus(status_str)
        elif 'is_available' in row:
            status = VariantStatus.AVAILABLE if row.get('is_available', 1) else VariantStatus.IN_USE
        else:
            status = VariantStatus.AVAILABLE

        return cls(
            id=row.get('id'),
            variant_name=row.get('variant_name', ''),
            folder_path=row.get('folder_path', ''),
            style_description=row.get('style_description'),
            color_scheme=color_scheme,
            times_used=row.get('times_used', 0),
            last_used_at=row.get('last_used_at'),
            status=status,
            assigned_demo_id=row.get('assigned_demo_id'),
            retired_at=row.get('retired_at'),
            queue_position=row.get('queue_position'),
            retired_to_customer=row.get('retired_to_customer'),
            created_at=row.get('created_at'),
        )


@dataclass
class Photo:
    """Represents a business photo."""
    id: Optional[int] = None
    lead_id: int = 0
    photo_url: Optional[str] = None
    local_path: str = ""
    photo_type: str = "general"
    is_primary: bool = False
    downloaded_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'Photo':
        """Create Photo from database row dict."""
        return cls(
            id=row.get('id'),
            lead_id=row.get('lead_id', 0),
            photo_url=row.get('photo_url'),
            local_path=row.get('local_path', ''),
            photo_type=row.get('photo_type', 'general'),
            is_primary=bool(row.get('is_primary', 0)),
            downloaded_at=row.get('downloaded_at'),
        )


@dataclass
class Demo:
    """Represents a generated demo website."""
    id: Optional[int] = None
    lead_id: Optional[int] = None
    template_variant_id: int = 0
    slug: str = ""
    output_folder: str = ""
    local_url: Optional[str] = None
    public_url: Optional[str] = None
    status: DemoStatus = DemoStatus.PENDING
    is_buffer_item: bool = False
    buffer_position: Optional[int] = None
    demo_type: str = 'primary'
    created_at: Optional[datetime] = None
    assigned_at: Optional[datetime] = None
    synced_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'Demo':
        """Create Demo from database row dict."""
        return cls(
            id=row.get('id'),
            lead_id=row.get('lead_id'),
            template_variant_id=row.get('template_variant_id', 0),
            slug=row.get('slug', ''),
            output_folder=row.get('output_folder', ''),
            local_url=row.get('local_url'),
            public_url=row.get('public_url'),
            status=DemoStatus(row.get('status', 'pending')),
            is_buffer_item=bool(row.get('is_buffer_item', 0)),
            buffer_position=row.get('buffer_position'),
            demo_type=row.get('demo_type', 'primary'),
            created_at=row.get('created_at'),
            assigned_at=row.get('assigned_at'),
            synced_at=row.get('synced_at'),
        )


@dataclass
class EnrichedData:
    """Enriched business data from Google Maps."""
    id: Optional[int] = None
    lead_id: int = 0
    hours_json: Optional[Dict[str, str]] = None
    is_24_7: bool = False
    website: Optional[str] = None
    description: Optional[str] = None
    categories: Optional[List[str]] = None
    attributes: Optional[Dict[str, Any]] = None
    photo_count: int = 0
    reviews: Optional[List[Dict[str, Any]]] = None  # List of {name, rating, text}
    qualification_web_results: Optional[List[Dict[str, str]]] = None  # List of {title, url} for human review
    scraped_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'EnrichedData':
        """Create EnrichedData from database row dict."""
        from ..enrichment.scraper import is_24_7 as compute_is_24_7

        hours = row.get('hours_json')
        if hours and isinstance(hours, str):
            hours = json.loads(hours)
        categories = row.get('categories')
        if categories and isinstance(categories, str):
            categories = json.loads(categories)
        attributes = row.get('attributes')
        if attributes and isinstance(attributes, str):
            attributes = json.loads(attributes)
        reviews = row.get('reviews')
        if reviews and isinstance(reviews, str):
            reviews = json.loads(reviews)
        qualification_web_results = row.get('qualification_web_results')
        if qualification_web_results and isinstance(qualification_web_results, str):
            qualification_web_results = json.loads(qualification_web_results)

        # Compute is_24_7 from hours data (handles legacy data where field wasn't set)
        is_24_7_value = bool(row.get('is_24_7', 0)) or compute_is_24_7(hours)

        return cls(
            id=row.get('id'),
            lead_id=row.get('lead_id', 0),
            hours_json=hours,
            is_24_7=is_24_7_value,
            website=row.get('website'),
            description=row.get('description'),
            categories=categories,
            attributes=attributes,
            photo_count=row.get('photo_count', 0),
            reviews=reviews,
            qualification_web_results=qualification_web_results,
            scraped_at=row.get('scraped_at'),
        )


@dataclass
class BusinessType:
    """Represents a business type configuration."""
    id: Optional[int] = None
    name: str = ""
    display_name: str = ""
    template_folder: str = ""
    demo_buffer_size: int = 10
    template_buffer_size: int = 5
    created_at: Optional[datetime] = None
    is_active: bool = True

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'BusinessType':
        """Create BusinessType from database row dict."""
        return cls(
            id=row.get('id'),
            name=row.get('name', ''),
            display_name=row.get('display_name', ''),
            template_folder=row.get('template_folder', ''),
            demo_buffer_size=row.get('demo_buffer_size', 10),
            template_buffer_size=row.get('template_buffer_size', 5),
            created_at=row.get('created_at'),
            is_active=bool(row.get('is_active', 1)),
        )


@dataclass
class ImportResult:
    """Result of a CSV import operation."""
    total_rows: int = 0
    imported: int = 0
    duplicates_skipped: int = 0
    purged: int = 0
    errors: List[str] = field(default_factory=list)
    batch_id: str = ""


@dataclass
class VariantGenerationJob:
    """Represents a job in the variant generation queue."""
    id: Optional[int] = None
    business_type: str = ""
    variant_name: str = ""
    style_index: int = 0
    status: GenerationStatus = GenerationStatus.PENDING
    attempts: int = 0
    error_message: Optional[str] = None
    claimed_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: Optional[datetime] = None

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'VariantGenerationJob':
        """Create VariantGenerationJob from database row dict."""
        return cls(
            id=row.get('id'),
            business_type=row.get('business_type', ''),
            variant_name=row.get('variant_name', ''),
            style_index=row.get('style_index', 0),
            status=GenerationStatus(row.get('status', 'pending')),
            attempts=row.get('attempts', 0),
            error_message=row.get('error_message'),
            claimed_at=row.get('claimed_at'),
            completed_at=row.get('completed_at'),
            created_at=row.get('created_at'),
        )


@dataclass
class BusinessTypeSetupStatus:
    """Tracks setup progress for a business type."""
    id: Optional[int] = None
    business_type: str = ""
    master_template_generated: bool = False
    master_template_path: Optional[str] = None
    variants_queued: int = 0
    variants_completed: int = 0
    is_ready_for_sales: bool = False
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    @property
    def generation_progress(self) -> float:
        """Get generation progress as a percentage (0-100)."""
        if self.variants_queued == 0:
            return 0.0
        return (self.variants_completed / self.variants_queued) * 100

    @classmethod
    def from_row(cls, row: Dict[str, Any]) -> 'BusinessTypeSetupStatus':
        """Create BusinessTypeSetupStatus from database row dict."""
        return cls(
            id=row.get('id'),
            business_type=row.get('business_type', ''),
            master_template_generated=bool(row.get('master_template_generated', 0)),
            master_template_path=row.get('master_template_path'),
            variants_queued=row.get('variants_queued', 0),
            variants_completed=row.get('variants_completed', 0),
            is_ready_for_sales=bool(row.get('is_ready_for_sales', 0)),
            created_at=row.get('created_at'),
            updated_at=row.get('updated_at'),
        )
