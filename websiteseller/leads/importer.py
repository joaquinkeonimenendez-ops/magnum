"""CSV import functionality for leads."""

import csv
import uuid
from pathlib import Path
from typing import List, Tuple, Optional

from ..database.models import Lead, ImportResult
from ..database.repository import LeadRepository
from ..core.exceptions import ImportError


class CSVImporter:
    """Parse and import leads from CSV files."""

    EXPECTED_COLUMNS = [
        'city', 'business_name', 'rating', 'review_count',
        'address', 'phone', 'google_maps_url'
    ]

    def __init__(self, repository: LeadRepository):
        self.repository = repository

    def validate_file(self, file_path: str) -> Tuple[bool, str]:
        """Validate CSV file exists and has correct columns."""
        path = Path(file_path)

        if not path.exists():
            return False, f"File not found: {file_path}"

        if not path.suffix.lower() == '.csv':
            return False, f"File must be a CSV file: {file_path}"

        try:
            with open(path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                if not reader.fieldnames:
                    return False, "CSV file is empty or has no header"

                missing = set(self.EXPECTED_COLUMNS) - set(reader.fieldnames)
                if missing:
                    return False, f"Missing columns: {', '.join(missing)}"

            return True, "File is valid"
        except Exception as e:
            return False, f"Error reading file: {e}"

    def count_rows(self, file_path: str) -> int:
        """Count the number of data rows in a CSV file."""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                return sum(1 for _ in reader)
        except Exception:
            return 0

    def parse_csv(self, file_path: str) -> Tuple[List[Lead], List[str], int]:
        """
        Parse CSV file and return (leads, errors, purged_count).
        Handles:
        - "No rating" -> None
        - Empty address/phone -> None
        - Priority score calculation
        - Purges leads without phone numbers
        """
        leads = []
        errors = []
        purged = 0

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row_num, row in enumerate(reader, start=2):
                    try:
                        lead = self._parse_row(row)
                        if lead:
                            if not lead.phone:
                                purged += 1  # Skip leads without phone
                            else:
                                leads.append(lead)
                    except ValueError as e:
                        errors.append(f"Row {row_num}: {e}")
        except Exception as e:
            errors.append(f"Error reading file: {e}")

        return leads, errors, purged

    def _parse_row(self, row: dict) -> Optional[Lead]:
        """Parse a single CSV row into a Lead object."""
        business_name = row.get('business_name', '').strip()
        city = row.get('city', '').strip()

        if not business_name:
            raise ValueError("Missing business name")
        if not city:
            raise ValueError("Missing city")

        # Parse rating - handle "No rating" and empty values
        rating_str = row.get('rating', '').strip()
        rating = None
        if rating_str and rating_str.lower() != 'no rating':
            try:
                rating = float(rating_str)
            except ValueError:
                pass

        # Parse review count
        review_count_str = row.get('review_count', '0').strip()
        try:
            review_count = int(review_count_str) if review_count_str else 0
        except ValueError:
            review_count = 0

        # Parse optional fields
        address = row.get('address', '').strip() or None
        phone = row.get('phone', '').strip() or None
        google_maps_url = row.get('google_maps_url', '').strip() or None

        # Create lead with calculated priority score
        lead = Lead(
            city=city,
            business_name=business_name,
            rating=rating,
            review_count=review_count,
            address=address,
            phone=phone,
            google_maps_url=google_maps_url,
        )

        return lead

    def preview(self, file_path: str, limit: int = 5) -> List[Lead]:
        """Preview first N leads from CSV."""
        leads, _, _ = self.parse_csv(file_path)
        return leads[:limit]

    def import_file(self, file_path: str) -> ImportResult:
        """Full import workflow with deduplication."""
        # Validate file first
        valid, message = self.validate_file(file_path)
        if not valid:
            result = ImportResult()
            result.errors.append(message)
            return result

        # Generate batch ID
        batch_id = str(uuid.uuid4())

        # Parse CSV
        leads, parse_errors, purged = self.parse_csv(file_path)

        if not leads:
            result = ImportResult(batch_id=batch_id, purged=purged)
            result.errors = parse_errors
            return result

        # Bulk import with deduplication
        result = self.repository.bulk_import(leads, batch_id)
        result.purged = purged
        result.total_rows = result.imported + result.duplicates_skipped + purged
        result.errors.extend(parse_errors)

        return result


def format_import_result(result: ImportResult) -> str:
    """Format import result for display."""
    lines = [
        f"Import completed (Batch: {result.batch_id[:8]}...)",
        f"  Total rows: {result.total_rows}",
        f"  Imported:   {result.imported}",
        f"  Duplicates: {result.duplicates_skipped}",
        f"  Purged:     {result.purged}",
    ]

    if result.errors:
        lines.append(f"  Errors:     {len(result.errors)}")
        for error in result.errors[:5]:
            lines.append(f"    - {error}")
        if len(result.errors) > 5:
            lines.append(f"    ... and {len(result.errors) - 5} more errors")

    return '\n'.join(lines)
