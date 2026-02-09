"""Database schema management for Magnum."""

from typing import List
from .connection import DatabaseConnection


class SchemaManager:
    """Manages database schema creation and migrations."""

    # Variant status values
    VARIANT_STATUS_AVAILABLE = 'available'
    VARIANT_STATUS_IN_USE = 'in_use'
    VARIANT_STATUS_RETIRED = 'retired'

    # Default business types to create on first run
    # Empty - users create their own with AI template generation
    DEFAULT_BUSINESS_TYPES = []

    def __init__(self, db: DatabaseConnection):
        self.db = db

    def initialize(self) -> None:
        """Initialize database with all required tables."""
        self._create_global_tables()
        self._create_default_business_types()
        self._migrate_template_variants()
        self._migrate_payment_columns()
        self._migrate_is_24_7_column()
        self._migrate_is_active_column()
        self._migrate_qualification_web_results_column()
        self._migrate_website_checked_column()
        self._migrate_business_type_checked_column()
        self._dedupe_and_add_unique_constraint()
        self._cleanup_failed_queue_jobs()
        self._auto_assign_queue_positions()

    def _create_global_tables(self) -> None:
        """Create global tables (not per business type)."""
        with self.db.transaction() as conn:
            # Config table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS config (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    description TEXT,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Imported files tracking
            conn.execute("""
                CREATE TABLE IF NOT EXISTS imported_files (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    filename TEXT NOT NULL,
                    file_hash TEXT NOT NULL,
                    business_type TEXT NOT NULL,
                    rows_imported INTEGER DEFAULT 0,
                    duplicates_skipped INTEGER DEFAULT 0,
                    imported_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(filename, file_hash)
                )
            """)

            # Business types table
            conn.execute("""
                CREATE TABLE IF NOT EXISTS business_types (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT UNIQUE NOT NULL,
                    display_name TEXT NOT NULL,
                    template_folder TEXT NOT NULL,
                    demo_buffer_size INTEGER DEFAULT 10,
                    template_buffer_size INTEGER DEFAULT 5,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    is_active INTEGER DEFAULT 1
                )
            """)

            # Variant generation queue - tracks AI generation jobs
            conn.execute("""
                CREATE TABLE IF NOT EXISTS variant_generation_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    business_type TEXT NOT NULL,
                    variant_name TEXT NOT NULL,
                    style_index INTEGER NOT NULL,
                    status TEXT DEFAULT 'pending' CHECK(
                        status IN ('pending', 'in_progress', 'completed', 'failed')
                    ),
                    attempts INTEGER DEFAULT 0,
                    error_message TEXT,
                    claimed_at TIMESTAMP,
                    completed_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Index for efficient job claiming
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_variant_queue_status
                ON variant_generation_queue(status, created_at)
            """)

            # Business type setup status - tracks master template and variant generation progress
            conn.execute("""
                CREATE TABLE IF NOT EXISTS business_type_setup_status (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    business_type TEXT UNIQUE NOT NULL,
                    master_template_generated INTEGER DEFAULT 0,
                    master_template_path TEXT,
                    variants_queued INTEGER DEFAULT 0,
                    variants_completed INTEGER DEFAULT 0,
                    is_ready_for_sales INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Demo slugs - global slug registry for flat URL structure
            conn.execute("""
                CREATE TABLE IF NOT EXISTS demo_slugs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT UNIQUE NOT NULL,
                    business_type TEXT NOT NULL,
                    lead_id INTEGER,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

    def _create_default_business_types(self) -> None:
        """Create default business types if they don't exist."""
        for name, display_name in self.DEFAULT_BUSINESS_TYPES:
            existing = self.db.fetchone(
                "SELECT id FROM business_types WHERE name = ?",
                (name,)
            )
            if not existing:
                self.create_business_type(name, display_name)

    def create_business_type(self, name: str, display_name: str) -> None:
        """Create a new business type with all its tables."""
        with self.db.transaction() as conn:
            # Insert into business_types table
            conn.execute("""
                INSERT OR IGNORE INTO business_types (name, display_name, template_folder)
                VALUES (?, ?, ?)
            """, (name, display_name, name))

            # Create leads table for this business type
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS leads_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    city TEXT NOT NULL,
                    business_name TEXT NOT NULL,
                    rating REAL,
                    review_count INTEGER DEFAULT 0,
                    address TEXT,
                    phone TEXT,
                    google_maps_url TEXT,
                    priority_score REAL NOT NULL,
                    status TEXT DEFAULT 'new' CHECK(
                        status IN ('new', 'sold', 'ignored', 'follow_up', 'rejected')
                    ),
                    status_updated_at TIMESTAMP,
                    follow_up_date DATE,
                    follow_up_notes TEXT,
                    demo_id INTEGER,
                    demo_url TEXT,
                    is_enriched INTEGER DEFAULT 0,
                    enriched_at TIMESTAMP,
                    ignore_count INTEGER DEFAULT 0,
                    ignore_history TEXT,
                    import_batch_id TEXT,
                    stripe_payment_link TEXT,
                    stripe_payment_link_discount TEXT,
                    stripe_customer_id TEXT,
                    stripe_subscription_id TEXT,
                    setup_fee_paid INTEGER DEFAULT 0,
                    setup_fee_paid_at TIMESTAMP,
                    subscription_status TEXT,
                    subscription_start_date TIMESTAMP,
                    last_payment_date TIMESTAMP,
                    last_payment_failed INTEGER DEFAULT 0,
                    deployed INTEGER DEFAULT 0,
                    deployed_at TIMESTAMP,
                    is_active INTEGER DEFAULT 1,
                    website_checked INTEGER DEFAULT 0,
                    business_type_checked INTEGER DEFAULT 0,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    UNIQUE(business_name, city)
                )
            """)

            # Create interactions table
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS interactions_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id INTEGER NOT NULL,
                    interaction_type TEXT NOT NULL CHECK(
                        interaction_type IN ('status_change', 'call', 'email', 'note', 'demo_viewed')
                    ),
                    old_value TEXT,
                    new_value TEXT,
                    notes TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (lead_id) REFERENCES leads_{name}(id)
                )
            """)

            # Create template variants table
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS template_variants_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    variant_name TEXT NOT NULL UNIQUE,
                    folder_path TEXT NOT NULL,
                    style_description TEXT,
                    color_scheme TEXT,
                    times_used INTEGER DEFAULT 0,
                    last_used_at TIMESTAMP,
                    status TEXT DEFAULT 'available' CHECK(
                        status IN ('available', 'in_use', 'retired')
                    ),
                    assigned_demo_id INTEGER,
                    retired_at TIMESTAMP,
                    queue_position INTEGER,
                    retired_to_customer TEXT,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
            """)

            # Create photos table
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS photos_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id INTEGER NOT NULL,
                    photo_url TEXT,
                    local_path TEXT NOT NULL,
                    photo_type TEXT DEFAULT 'general' CHECK(
                        photo_type IN ('general', 'storefront', 'interior', 'work_sample', 'team')
                    ),
                    is_primary INTEGER DEFAULT 0,
                    downloaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (lead_id) REFERENCES leads_{name}(id)
                )
            """)

            # Create demos table
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS demos_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id INTEGER,
                    template_variant_id INTEGER NOT NULL,
                    slug TEXT UNIQUE NOT NULL,
                    output_folder TEXT NOT NULL,
                    local_url TEXT,
                    public_url TEXT,
                    status TEXT DEFAULT 'pending' CHECK(
                        status IN ('pending', 'generating', 'ready', 'assigned', 'deployed', 'archived')
                    ),
                    is_buffer_item INTEGER DEFAULT 0,
                    buffer_position INTEGER,
                    demo_type TEXT DEFAULT 'primary',
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    assigned_at TIMESTAMP,
                    synced_at TIMESTAMP,
                    FOREIGN KEY (lead_id) REFERENCES leads_{name}(id),
                    FOREIGN KEY (template_variant_id) REFERENCES template_variants_{name}(id)
                )
            """)

            # Create enriched data table
            conn.execute(f"""
                CREATE TABLE IF NOT EXISTS enriched_data_{name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    lead_id INTEGER UNIQUE NOT NULL,
                    hours_json TEXT,
                    is_24_7 INTEGER DEFAULT 0,
                    website TEXT,
                    description TEXT,
                    categories TEXT,
                    attributes TEXT,
                    photo_count INTEGER DEFAULT 0,
                    reviews TEXT,
                    qualification_web_results TEXT,
                    scraped_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (lead_id) REFERENCES leads_{name}(id)
                )
            """)

            # Create indexes for performance
            conn.execute(f"""
                CREATE INDEX IF NOT EXISTS idx_leads_{name}_status
                ON leads_{name}(status)
            """)
            conn.execute(f"""
                CREATE INDEX IF NOT EXISTS idx_leads_{name}_priority
                ON leads_{name}(priority_score DESC)
            """)
            conn.execute(f"""
                CREATE INDEX IF NOT EXISTS idx_leads_{name}_follow_up
                ON leads_{name}(follow_up_date) WHERE status = 'follow_up'
            """)
            conn.execute(f"""
                CREATE INDEX IF NOT EXISTS idx_demos_{name}_buffer
                ON demos_{name}(buffer_position) WHERE is_buffer_item = 1 AND status = 'ready'
            """)
            # Unique constraint on lead_id + demo_type (allows primary + backup per lead)
            conn.execute(f"""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_demos_{name}_lead_type_unique
                ON demos_{name}(lead_id, demo_type) WHERE lead_id IS NOT NULL
            """)

    def _migrate_template_variants(self) -> None:
        """Migrate existing template_variants tables to new schema."""
        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            table = f"template_variants_{bt['name']}"

            # Check if table exists
            if not self.table_exists(table):
                continue

            # Get table info to check columns
            columns = self.db.fetchall(f"PRAGMA table_info({table})")
            column_names = {col['name'] for col in columns}

            # Migration: is_available -> status
            if 'is_available' in column_names and 'status' not in column_names:
                try:
                    # Add new columns
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN status TEXT DEFAULT 'available'")
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN assigned_demo_id INTEGER")
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN retired_at TIMESTAMP")

                    # Migrate data: is_available=1 -> status='available', is_available=0 -> status='in_use'
                    self.db.execute(f"""
                        UPDATE {table}
                        SET status = CASE WHEN is_available = 1 THEN 'available' ELSE 'in_use' END
                    """)
                    self.db.commit()
                except Exception:
                    pass  # Migration already done or table doesn't exist

            # Add new columns if missing
            if 'status' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN status TEXT DEFAULT 'available'")
                    self.db.commit()
                except Exception:
                    pass

            if 'assigned_demo_id' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN assigned_demo_id INTEGER")
                    self.db.commit()
                except Exception:
                    pass

            if 'retired_at' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN retired_at TIMESTAMP")
                    self.db.commit()
                except Exception:
                    pass

            if 'queue_position' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN queue_position INTEGER")
                    self.db.commit()
                except Exception:
                    pass

            if 'retired_to_customer' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN retired_to_customer TEXT")
                    self.db.commit()
                except Exception:
                    pass

            # Migrate demos table
            demos_table = f"demos_{bt['name']}"
            if not self.table_exists(demos_table):
                continue

            demos_columns = self.db.fetchall(f"PRAGMA table_info({demos_table})")
            demos_column_names = {col['name'] for col in demos_columns}

            if 'demo_type' not in demos_column_names:
                try:
                    self.db.execute(f"ALTER TABLE {demos_table} ADD COLUMN demo_type TEXT DEFAULT 'primary'")
                    self.db.commit()
                except Exception:
                    pass

    def _migrate_payment_columns(self) -> None:
        """Add payment tracking columns to existing leads tables."""
        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            leads_table = f"leads_{business_type}"

            # Check if table exists
            if not self.table_exists(leads_table):
                continue

            # Get table info to check columns
            columns = self.db.fetchall(f"PRAGMA table_info({leads_table})")
            column_names = {col['name'] for col in columns}

            # Add payment columns if missing
            payment_columns = [
                ("stripe_payment_link", "TEXT"),
                ("stripe_payment_link_discount", "TEXT"),
                ("stripe_customer_id", "TEXT"),
                ("stripe_subscription_id", "TEXT"),
                ("setup_fee_paid", "INTEGER DEFAULT 0"),
                ("setup_fee_paid_at", "TIMESTAMP"),
                ("subscription_status", "TEXT"),
                ("subscription_start_date", "TIMESTAMP"),
                ("last_payment_date", "TIMESTAMP"),
                ("last_payment_failed", "INTEGER DEFAULT 0"),
                ("deployed", "INTEGER DEFAULT 0"),
                ("deployed_at", "TIMESTAMP"),
            ]

            for col_name, col_type in payment_columns:
                if col_name not in column_names:
                    try:
                        self.db.execute(f"ALTER TABLE {leads_table} ADD COLUMN {col_name} {col_type}")
                        self.db.commit()
                    except Exception:
                        pass  # Column already exists or error

    def _migrate_is_24_7_column(self) -> None:
        """Add is_24_7 column to existing enriched_data tables and backfill from hours."""
        import json
        from ..enrichment.scraper import is_24_7

        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            enriched_table = f"enriched_data_{business_type}"

            # Check if table exists
            if not self.table_exists(enriched_table):
                continue

            # Get table info to check columns
            columns = self.db.fetchall(f"PRAGMA table_info({enriched_table})")
            column_names = {col['name'] for col in columns}

            # Add is_24_7 column if missing
            if 'is_24_7' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {enriched_table} ADD COLUMN is_24_7 INTEGER DEFAULT 0")
                    self.db.commit()
                except Exception:
                    pass  # Column already exists or error

            # Backfill is_24_7 from hours_json for any rows where is_24_7=0 but hours indicate 24/7
            try:
                rows = self.db.fetchall(f"SELECT id, hours_json FROM {enriched_table} WHERE hours_json IS NOT NULL AND is_24_7 = 0")
                for row in rows:
                    hours = json.loads(row['hours_json']) if row['hours_json'] else None
                    if is_24_7(hours):
                        self.db.execute(f"UPDATE {enriched_table} SET is_24_7 = 1 WHERE id = ?", (row['id'],))
                self.db.commit()
            except Exception:
                pass  # Backfill failed, not critical

    def _migrate_is_active_column(self) -> None:
        """Add is_active column to existing leads tables."""
        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            leads_table = f"leads_{business_type}"

            # Check if table exists
            if not self.table_exists(leads_table):
                continue

            # Get table info to check columns
            columns = self.db.fetchall(f"PRAGMA table_info({leads_table})")
            column_names = {col['name'] for col in columns}

            # Add is_active column if missing
            if 'is_active' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {leads_table} ADD COLUMN is_active INTEGER DEFAULT 1")
                    self.db.commit()
                except Exception:
                    pass  # Column already exists or error

    def _migrate_qualification_web_results_column(self) -> None:
        """Add qualification_web_results column to existing enriched_data tables."""
        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            enriched_table = f"enriched_data_{business_type}"

            # Check if table exists
            if not self.table_exists(enriched_table):
                continue

            # Get table info to check columns
            columns = self.db.fetchall(f"PRAGMA table_info({enriched_table})")
            column_names = {col['name'] for col in columns}

            # Add qualification_web_results column if missing
            if 'qualification_web_results' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {enriched_table} ADD COLUMN qualification_web_results TEXT")
                    self.db.commit()
                except Exception:
                    pass  # Column already exists or error

    def _migrate_website_checked_column(self) -> None:
        """Add website_checked column to existing leads tables."""
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            leads_table = f"leads_{bt['name']}"

            if not self.table_exists(leads_table):
                continue

            columns = self.db.fetchall(f"PRAGMA table_info({leads_table})")
            column_names = {col['name'] for col in columns}

            if 'website_checked' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {leads_table} ADD COLUMN website_checked INTEGER DEFAULT 0")
                    self.db.commit()
                except Exception:
                    pass

    def _migrate_business_type_checked_column(self) -> None:
        """Add business_type_checked column to existing leads tables."""
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            leads_table = f"leads_{bt['name']}"

            if not self.table_exists(leads_table):
                continue

            columns = self.db.fetchall(f"PRAGMA table_info({leads_table})")
            column_names = {col['name'] for col in columns}

            if 'business_type_checked' not in column_names:
                try:
                    self.db.execute(f"ALTER TABLE {leads_table} ADD COLUMN business_type_checked INTEGER DEFAULT 0")
                    self.db.commit()
                except Exception:
                    pass

    def get_business_types(self) -> List[dict]:
        """Get all registered business types."""
        return self.db.fetchall(
            "SELECT * FROM business_types WHERE is_active = 1 ORDER BY display_name"
        )

    def get_business_type(self, name: str) -> dict:
        """Get a specific business type by name."""
        return self.db.fetchone(
            "SELECT * FROM business_types WHERE name = ?",
            (name,)
        )

    def remove_business_type(self, name: str) -> None:
        """Remove a business type and all its associated tables."""
        with self.db.transaction() as conn:
            # Drop all associated tables
            conn.execute(f"DROP TABLE IF EXISTS enriched_data_{name}")
            conn.execute(f"DROP TABLE IF EXISTS photos_{name}")
            conn.execute(f"DROP TABLE IF EXISTS demos_{name}")
            conn.execute(f"DROP TABLE IF EXISTS template_variants_{name}")
            conn.execute(f"DROP TABLE IF EXISTS interactions_{name}")
            conn.execute(f"DROP TABLE IF EXISTS leads_{name}")

            # Remove from business_types table
            conn.execute("DELETE FROM business_types WHERE name = ?", (name,))

    def table_exists(self, table_name: str) -> bool:
        """Check if a table exists."""
        result = self.db.fetchone(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,)
        )
        return result is not None

    def _dedupe_and_add_unique_constraint(self) -> None:
        """
        Remove duplicate variant entries and add unique constraint.
        Keeps the oldest entry for each variant_name.
        """
        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            table = f"template_variants_{business_type}"

            if not self.table_exists(table):
                continue

            # Find and remove duplicates (keep oldest - lowest id)
            duplicates = self.db.fetchall(f"""
                SELECT variant_name, MIN(id) as keep_id, COUNT(*) as cnt
                FROM {table}
                GROUP BY variant_name
                HAVING COUNT(*) > 1
            """)

            for dup in duplicates:
                # Delete all but the one with lowest id
                self.db.execute(f"""
                    DELETE FROM {table}
                    WHERE variant_name = ? AND id != ?
                """, (dup['variant_name'], dup['keep_id']))
                self.db.commit()

            # Try to create unique index (if not exists)
            try:
                self.db.execute(f"""
                    CREATE UNIQUE INDEX IF NOT EXISTS idx_{table}_variant_name_unique
                    ON {table}(variant_name)
                """)
                self.db.commit()
            except Exception:
                pass  # Index may already exist or constraint violation

    def _cleanup_failed_queue_jobs(self) -> None:
        """Delete failed and cancelled jobs from the variant generation queue on startup."""
        if not self.table_exists('variant_generation_queue'):
            return
        self.db.execute("""
            DELETE FROM variant_generation_queue
            WHERE status IN ('failed', 'cancelled')
        """)
        self.db.commit()

    def _auto_assign_queue_positions(self) -> None:
        """
        Automatically assign queue positions to variants.
        Available variants get sequential positions 1, 2, 3... based on variant number order.
        E.g., if variant_1 is retired and we have variant_2, 3, 4, 5:
        - variant_2 gets position 1
        - variant_3 gets position 2
        - variant_4 gets position 3
        - variant_5 gets position 4
        Runs on every startup to handle sales and new variants.
        """
        import re

        # Get all business types
        business_types = self.db.fetchall(
            "SELECT name FROM business_types WHERE is_active = 1"
        )

        for bt in business_types:
            business_type = bt['name']
            variants_table = f"template_variants_{business_type}"
            demos_table = f"demos_{business_type}"

            # Check if tables exist
            if not self.table_exists(variants_table):
                continue

            # Get all available variants
            variants = self.db.fetchall(f"""
                SELECT id, variant_name
                FROM {variants_table}
                WHERE status = 'available'
            """)

            # Extract numbers and sort by variant number
            variant_list = []
            for variant in variants:
                match = re.search(r'variant_(\d+)', variant['variant_name'])
                if match:
                    num = int(match.group(1))
                    variant_list.append((num, variant['id']))

            # Sort by variant number (lowest first)
            variant_list.sort()

            # Assign sequential queue positions starting from 1
            for queue_pos, (variant_num, variant_id) in enumerate(variant_list, start=1):
                self.db.execute(f"""
                    UPDATE {variants_table}
                    SET queue_position = ?
                    WHERE id = ?
                """, (queue_pos, variant_id))

            self.db.commit()

            # Set demo_type='primary' for any demos that don't have it set
            if self.table_exists(demos_table):
                self.db.execute(f"""
                    UPDATE {demos_table}
                    SET demo_type = 'primary'
                    WHERE demo_type IS NULL OR demo_type = ''
                """)
                self.db.commit()
