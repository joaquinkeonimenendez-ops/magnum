# Known Issues

Last updated: 2026-01-22

## Critical Issues

### 1. Shell Injection Vulnerability
**File:** `websiteseller/ui/main_menu.py:509-512`

Uses `shell=True` with f-string paths which could allow command injection if path contains special characters.

```python
subprocess.Popen(
    f'start cmd /k "cd /d {master_dir} && codex"',
    shell=True
)
```

**Fix:** Use list-style arguments without `shell=True`.

---

### 2. Race Condition in Variant Worker
**File:** `websiteseller/workers/variant_generator.py:225`

`_current_business_type` could be `None` or changed after thread starts but before it uses the variable.

```python
def _start_worker_delayed(self, worker_id: int, delay: float):
    # ...
    variant_generation_worker(
        business_type=self._current_business_type,  # Could be None
    )
```

**Fix:** Capture business_type as a parameter in the closure.

---

### 3. Bare `except:` Clauses
**Files:**
- `websiteseller/core/app.py:193-196`
- `websiteseller/ui/main_menu.py:1086`
- `websiteseller/database/repository.py:41-42, 566-567`

Bare `except:` catches `SystemExit`, `KeyboardInterrupt`, masking real errors and preventing proper shutdown.

**Fix:** Specify exception types (e.g., `except OSError:`, `except sqlite3.OperationalError:`).

---

### 4. Orphaned Subprocesses
**Files:**
- `websiteseller/ui/main_menu.py:509-512`
- `websiteseller/ui/sales_mode.py:509-515`

Codex editor subprocesses are created with `subprocess.Popen` but never tracked or cleaned up on exit.

**Fix:** Store process references and terminate in cleanup.

---

## Medium Priority

### 5. Off-by-One Error in Queue Positioning
**File:** `websiteseller/database/repository.py:365-395`

In `move_to_queue_position()`, if `target_position` exceeds row count, `rows[target_position - 1]` raises `IndexError`.

**Fix:** Add bounds checking before array access.

---

### 6. mark_deployed() Doesn't Update Status
**File:** `websiteseller/database/repository.py:314-320`

Only sets `deployed = 1` but doesn't change the `status` field, leaving state inconsistent.

**Fix:** Add `status = 'deployed'` to the UPDATE query (or keep status as 'sold' if that's intentional).

---

### 7. Hardcoded Nano Path
**File:** `websiteseller/ui/main_menu.py:522`

```python
nano_path = r"C:\Program Files\Git\usr\bin\nano.exe"
```

Won't work on different Git installations or non-Windows systems.

**Fix:** Use `shutil.which('nano')` to find the executable.

---

### 8. Silent Migration Errors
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

### 9. Threading Event Race Condition
**File:** `websiteseller/workers/variant_generator.py:195`

`_stop_event.clear()` in `start()` could race with worker threads checking the event.

**Fix:** Use proper synchronization or restructure the start/stop logic.

---

## Low Priority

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

## Notes

- The core functionality (webhooks, payments, variant rotation) is solid
- Most issues are edge cases that rarely occur in normal operation
- Critical issues should be addressed before production use
