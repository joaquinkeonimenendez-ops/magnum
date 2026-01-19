"""Database schema management for WebsiteSeller."""

from typing import List
from .connection import DatabaseConnection


class SchemaManager:
    """Manages database schema creation and migrations."""

    # Default business types to create on first run
    DEFAULT_BUSINESS_TYPES = [
        ('plumber', 'Plumber'),
        ('electrician', 'Electrician'),
        ('hvac', 'HVAC'),
        ('landscaper', 'Landscaper'),
        ('roofer', 'Roofer'),
        ('general_contractor', 'General Contractor'),
    ]

    def __init__(self, db: DatabaseConnection):
        self.db = db

    def initialize(self) -> None:
        """Initialize database with all required tables."""
        self._create_global_tables()
        self._create_default_business_types()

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
                    variant_name TEXT NOT NULL,
                    folder_path TEXT NOT NULL,
                    style_description TEXT,
                    color_scheme TEXT,
                    times_used INTEGER DEFAULT 0,
                    last_used_at TIMESTAMP,
                    is_available INTEGER DEFAULT 1,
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
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    assigned_at TIMESTAMP,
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
                    website TEXT,
                    description TEXT,
                    categories TEXT,
                    attributes TEXT,
                    photo_count INTEGER DEFAULT 0,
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
            # Unique constraint on lead_id (only when not null - buffer demos have null lead_id)
            conn.execute(f"""
                CREATE UNIQUE INDEX IF NOT EXISTS idx_demos_{name}_lead_unique
                ON demos_{name}(lead_id) WHERE lead_id IS NOT NULL
            """)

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
