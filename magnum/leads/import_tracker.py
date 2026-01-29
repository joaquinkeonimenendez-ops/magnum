"""Track imported CSV files to avoid re-importing."""

import hashlib
from pathlib import Path
from typing import List, Optional
from dataclasses import dataclass
from datetime import datetime

from ..database.connection import DatabaseConnection


@dataclass
class ImportedFile:
    """Record of an imported file."""
    id: Optional[int] = None
    filename: str = ""
    file_hash: str = ""
    business_type: str = ""
    rows_imported: int = 0
    duplicates_skipped: int = 0
    imported_at: Optional[datetime] = None


@dataclass
class PendingImport:
    """A CSV file waiting to be imported."""
    path: Path
    filename: str
    file_hash: str
    size_bytes: int
    row_count: int = 0


class ImportTracker:
    """Track which CSV files have been imported."""

    def __init__(self, db: DatabaseConnection, leads_folder: Path):
        self.db = db
        self.leads_folder = leads_folder
        self.leads_folder.mkdir(parents=True, exist_ok=True)

    def _compute_file_hash(self, file_path: Path) -> str:
        """Compute MD5 hash of file contents."""
        hasher = hashlib.md5()
        with open(file_path, 'rb') as f:
            for chunk in iter(lambda: f.read(8192), b''):
                hasher.update(chunk)
        return hasher.hexdigest()

    def _count_csv_rows(self, file_path: Path) -> int:
        """Count data rows in CSV (excluding header)."""
        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                return sum(1 for _ in f) - 1  # Subtract header
        except Exception:
            return 0

    def is_imported(self, filename: str, file_hash: str) -> bool:
        """Check if a file has already been imported."""
        result = self.db.fetchone(
            "SELECT id FROM imported_files WHERE filename = ? AND file_hash = ?",
            (filename, file_hash)
        )
        return result is not None

    def record_import(
        self,
        filename: str,
        file_hash: str,
        business_type: str,
        rows_imported: int,
        duplicates_skipped: int
    ) -> None:
        """Record a successful import."""
        self.db.execute("""
            INSERT INTO imported_files
            (filename, file_hash, business_type, rows_imported, duplicates_skipped)
            VALUES (?, ?, ?, ?, ?)
        """, (filename, file_hash, business_type, rows_imported, duplicates_skipped))
        self.db.commit()

    def clear_history_for_business_type(self, business_type: str) -> None:
        """Clear import history for a business type so files can be re-imported."""
        self.db.execute(
            "DELETE FROM imported_files WHERE business_type = ?",
            (business_type,)
        )
        self.db.commit()

    def get_import_history(self, limit: int = 20) -> List[ImportedFile]:
        """Get recent import history."""
        rows = self.db.fetchall("""
            SELECT * FROM imported_files
            ORDER BY imported_at DESC
            LIMIT ?
        """, (limit,))
        return [ImportedFile(
            id=r['id'],
            filename=r['filename'],
            file_hash=r['file_hash'],
            business_type=r['business_type'],
            rows_imported=r['rows_imported'],
            duplicates_skipped=r['duplicates_skipped'],
            imported_at=r['imported_at']
        ) for r in rows]

    def scan_for_new_files(self) -> List[PendingImport]:
        """Scan leads folder for CSV files not yet imported."""
        pending = []

        if not self.leads_folder.exists():
            return pending

        for csv_file in self.leads_folder.glob("*.csv"):
            file_hash = self._compute_file_hash(csv_file)

            if not self.is_imported(csv_file.name, file_hash):
                pending.append(PendingImport(
                    path=csv_file,
                    filename=csv_file.name,
                    file_hash=file_hash,
                    size_bytes=csv_file.stat().st_size,
                    row_count=self._count_csv_rows(csv_file)
                ))

        # Sort by filename
        pending.sort(key=lambda x: x.filename)
        return pending

    def get_all_csv_files(self) -> List[Path]:
        """Get all CSV files in the leads folder."""
        if not self.leads_folder.exists():
            return []
        return sorted(self.leads_folder.glob("*.csv"))
