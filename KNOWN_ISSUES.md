# Known Issues

Last updated: 2026-01-22

## Critical Issues

### ~~1. Shell Injection Vulnerability~~ ✅ FIXED
**Status:** Resolved 2026-01-22

All Codex/editor subprocess calls now use list-style arguments without `shell=True`:
- `websiteseller/ui/main_menu.py`
- `websiteseller/ui/sales_mode.py`
- `websiteseller/core/setup.py`

---

### 2. Bare `except:` Clauses
**Files:**
- `websiteseller/core/app.py:193-196`
- `websiteseller/ui/main_menu.py:1086`
- `websiteseller/database/repository.py:41-42, 566-567`

Bare `except:` catches `SystemExit`, `KeyboardInterrupt`, masking real errors and preventing proper shutdown.

**Fix:** Specify exception types (e.g., `except OSError:`, `except sqlite3.OperationalError:`).

---

### ~~3. Orphaned Subprocesses~~ ✅ FIXED
**Status:** Resolved 2026-01-22

Codex editor subprocesses are now tracked in `_spawned_processes` list and cleaned up on exit:
- `websiteseller/ui/main_menu.py` - tracks processes, cleanup on menu exit
- `websiteseller/ui/sales_mode.py` - SalesMode and FollowUpMode both track and cleanup

---

## Medium Priority

### 4. Off-by-One Error in Queue Positioning
**File:** `websiteseller/database/repository.py:365-395`

In `move_to_queue_position()`, if `target_position` exceeds row count, `rows[target_position - 1]` raises `IndexError`.

**Fix:** Add bounds checking before array access.

---

### 5. mark_deployed() Doesn't Update Status
**File:** `websiteseller/database/repository.py:314-320`

Only sets `deployed = 1` but doesn't change the `status` field, leaving state inconsistent.

**Fix:** Add `status = 'deployed'` to the UPDATE query (or keep status as 'sold' if that's intentional).

---

### 6. Hardcoded Nano Path
**File:** `websiteseller/ui/main_menu.py:522`

```python
nano_path = r"C:\Program Files\Git\usr\bin\nano.exe"
```

Won't work on different Git installations or non-Windows systems.

**Fix:** Use `shutil.which('nano')` to find the executable.

---

### 7. Silent Migration Errors
**File:** `websiteseller/database/repository.py:41-42, 566-567`

```python
try:
    self.db.execute(f"ALTER TABLE {self.table} ADD COLUMN ...")
except:
    pass  # Column already exists
```

Could hide permission issues, corrupted database, or schema problems.

**Fix:** Catch `sqlite3.OperationalError` and check for "duplicate column name" specifically.

---

## Low Priority

### ~~8. Race Condition: Stale Variant in Demo Buffer Worker~~ ✅ FIXED
**Status:** Resolved 2026-01-22

**File:** `websiteseller/workers/demo_buffer.py`

The demo buffer worker would fetch the active variant at the start of a loop iteration, then potentially take 30+ seconds for enrichment. If a sale happened during this time, the worker would still use the stale variant reference to create demos, resulting in demos using retired variants.

**Fix:** Added re-validation before creating demos - the worker now checks that the variant is still the active one before creating a demo. If the variant has changed (due to a sale), the worker skips and lets the next iteration pick up the correct variant.

---

### ~~9. Variant Rotation Affected Sold Demos~~ ✅ FIXED
**Status:** Resolved 2026-01-22

**File:** `websiteseller/variants/rotation.py`

When a sale triggered variant rotation, the code would delete ALL primary demos including those belonging to already-sold leads. This caused sold customers' demo sites to be rotated to a different variant, which is undesirable - sold sites should keep their original design.

**Fix:** Modified the rotation logic to join with the leads table and exclude demos where `lead.status = 'sold'`. Now only non-sold leads' demos are rotated.

---

### 10. TOCTOU Race in Demo URL Polling
**File:** `websiteseller/ui/sales_mode.py:110-137`

Between checking if `demo_url` exists and using it, another thread could change it. Unlikely to cause issues in practice.

---

### 11. No Backups if No Next Variant
**File:** `websiteseller/variants/rotation.py:143`

If no next variant is available during rotation, backups won't be generated, leaving leads without backup demos.

---

### 12. Duplicate Variant Numbering Regex
**Files:** `websiteseller/core/app.py:490-509`, `websiteseller/ui/sales_mode.py:253-278`

Same regex pattern duplicated:
```python
match = re.search(r'variant_(\d+)', v['variant_name'])
```

**Fix:** Extract to a utility function.

---

### 13. Missing Type Hints
**File:** `websiteseller/database/repository.py`

Many methods lack proper return type hints (e.g., `count_by_status() -> dict` should be `dict[str, int]`).

---

### 14. Silent Errors in Bulk Import
**File:** `websiteseller/database/repository.py:472-487`

Non-duplicate exceptions are added to errors list but not logged, reducing visibility.

---

## Summary

- **1 Critical** - Bare excepts (4 fixed: shell injection, orphaned subprocesses, variant race condition, sold demo rotation)
- **4 Medium** - Off-by-one, hardcoded paths, silent errors
- **5 Low** - Code quality, edge cases

## Notes

- The core functionality (webhooks, payments, variant rotation) is solid
- Most issues are edge cases that rarely occur in normal operation
- ~~Critical issues should be addressed before production use~~
- Shell injection, orphaned subprocess, variant race condition, and sold demo rotation issues have been resolved
