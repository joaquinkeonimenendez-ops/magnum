# Implementation Plan: Primary + Backup Template Rotation

## Goal

Replace the current per-demo variant rotation with a Primary + Backup architecture where:
- One active variant is used for all primary demos
- Each lead gets both a primary and backup demo (different variants)
- On sale: retire variant, delete primaries, promote backups, regenerate new backups

---

## Proposed Changes

### Phase 1: Database Schema

#### [MODIFY] [schema.py](file:///c:/projects/generatorTool/websiteseller/database/schema.py)

Add new columns to table definitions:

**`template_variants_{name}` table:**
- `queue_position INTEGER` - 1=active, 2=backup, 3+=reserve
- `retired_to_customer TEXT` - Name of customer who bought it

**`demos_{name}` table:**
- `demo_type TEXT DEFAULT 'primary'` - 'primary' or 'backup'

---

### Phase 2: Models

#### [MODIFY] [models.py](file:///c:/projects/generatorTool/websiteseller/database/models.py)

- Add `queue_position: Optional[int]` and `retired_to_customer: Optional[str]` to `TemplateVariant`
- Add `demo_type: str = 'primary'` to `Demo`
- Update `from_row()` methods for both

---

### Phase 3: Repository Layer

#### [MODIFY] [repository.py](file:///c:/projects/generatorTool/websiteseller/database/repository.py)

**TemplateVariantRepository - new methods:**
- `get_active()` - Get variant with queue_position=1
- `get_next()` - Get variant with queue_position=2
- `retire_and_shift(variant_id, customer_name)` - Retire variant, shift queue positions

**DemoRepository - new methods:**
- `get_primary_for_lead(lead_id)` - Get demo where demo_type='primary'
- `get_backup_for_lead(lead_id)` - Get demo where demo_type='backup'
- `promote_backup(lead_id)` - Change backup to primary
- `delete_primaries_by_variant(variant_id)` - Bulk delete + return affected lead_ids
- `get_leads_needing_backups()` - Leads with primary but no backup

---

### Phase 4: Demo Generation

#### [MODIFY] [demo_buffer.py](file:///c:/projects/generatorTool/websiteseller/workers/demo_buffer.py)

Rewrite `demo_buffer_worker`:
1. Get `active_variant` via `get_active()` (not `get_least_used()`)
2. Get `backup_variant` via `get_next()`
3. For each lead needing demos:
   - Scrape/enrich (same as before)
   - Build PRIMARY using active_variant
   - Build BACKUP using backup_variant (same data, different variant)

#### [MODIFY] [builder.py](file:///c:/projects/generatorTool/websiteseller/demos/builder.py)

- Add `demo_type='primary'` parameter to `build_demo()`
- Store `demo_type` in returned Demo object

---

### Phase 5: Sale Event Handler

#### [NEW] [rotation.py](file:///c:/projects/generatorTool/websiteseller/variants/rotation.py)

Create new module with `on_sale()` function:

```python
def on_sale(db, business_type, lead, builder):
    """Handle variant rotation when a lead is sold."""
    # 1. Get the sold variant from lead's primary demo
    # 2. Retire it (set status='retired', record customer name)
    # 3. Delete all primary demos using this variant
    # 4. Promote backups to primaries for affected leads
    # 5. Shift queue positions (2→1, 3→2, etc.)
    # 6. Generate new backups for leads that need them
    # 7. Queue Claude job for replacement variant
```

---

### Phase 6: UI Integration

#### [MODIFY] [sales_mode.py](file:///c:/projects/generatorTool/websiteseller/ui/sales_mode.py)

- Import and call `on_sale()` from `_handle_sold()`
- Update demo display logic to prefer primary, fallback to backup
- Show "Generating..." if neither exists

---

## Verification Plan

> [!IMPORTANT]
> No automated tests exist for the variant/demo logic. Testing will be manual.

### Manual Testing Steps

After implementation, run the app and verify:

**1. Initial Setup**
```bash
python main.py
```
- Navigate to main menu
- Confirm 5 variants exist with queue_positions 1-5

**2. Demo Generation Test**
- Import a CSV with leads
- Enter Sales Mode
- Navigate through leads
- **Verify**: Each lead has BOTH a primary and backup demo folder in `output/plumber/`
- **Verify**: Primary uses variant at queue_position=1, backup uses queue_position=2

**3. Sale Event Test**
- Mark a lead as SOLD
- **Verify**: The active variant (queue_position=1) is now retired
- **Verify**: All primary demos using that variant are deleted from disk
- **Verify**: Backup demos are promoted (demo_type changed to 'primary')
- **Verify**: New backup demos are generated
- **Verify**: Queue positions shifted (what was 2 is now 1)

**4. Rapid Sale Test**
- Sell 2 leads in quick succession
- **Verify**: System handles gracefully without errors
- **Verify**: Variant queue continues to shift

---

## Migration Notes

After schema changes, need to:
1. Add columns to existing tables (migrations in _run_migrations)
2. Set queue_position for existing variants (1, 2, 3, 4, 5)
3. Set demo_type='primary' for all existing demos
4. Generate backups for leads that only have primaries
