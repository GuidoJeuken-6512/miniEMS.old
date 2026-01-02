# Modularizing miniems_app.py

## Goal

To divide the 3039-line `miniems_app.py` file into logical modules to improve maintainability and clarity.

## Current Structure

The file contains:

- 4 Background Workers (approx. 220 lines)

- 26 API Endpoints (approx. 1500 lines)

# Modularizing miniems_app.py (Improved)

## Goal

Refactor the large `miniems_app.py` into logical modules for maintainability, clarity, and scalability.

## Current Structure

The file contains:

- 4 Background Workers
- 26 API Endpoints
- 4 HTML Pages as Python Strings
- Helper Functions
- FastAPI App Setup and Lifespan

## Improved Modularization Plan

### 1. `workers.py` - Background Workers

**File:** `miniems/rootfs/usr/bin/workers.py`

- Encapsulate worker state in classes or use dependency injection for easier testing and lifecycle management.
- Add logging and error handling for worker failures.
- Consider using FastAPI's background task system for better integration.

### 2. `routes/` - API Routes (as a package)

**Directory:** `miniems/rootfs/usr/bin/routes/`

- Use consistent naming for route modules (e.g., `sensors.py`, `config.py`, `energy_costs.py`, `logs.py`, `health.py`).
- Use FastAPI's `APIRouter` for each group and register in `routes/__init__.py`.
- Remove duplicate endpoints and ensure consistent error handling.
- Add module-level docstrings and comments for clarity.

### 3. `pages_html.py` - HTML Pages as Python Strings

**File:** `miniems/rootfs/usr/bin/pages_html.py`

- Store each HTML page as a separate Python string variable (e.g., `MAIN_PAGE_HTML`, `CONFIG_PAGE_HTML`, etc.).
- If UI requirements grow, consider a minimal template engine (e.g., Jinja2), but for now, keep HTML as Python strings per project conventions.

### 4. `helpers.py` - Helper Functions

**File:** `miniems/rootfs/usr/bin/helpers.py`

- Split helpers by domain if the file grows (e.g., `ha_helpers.py`, `config_helpers.py`).
- Add error handling and logging.

### 5. `cache.py` - Sensor Cache

**File:** `miniems/rootfs/usr/bin/cache.py`

- Ensure robust cache invalidation and TTL logic.
- Add logging for cache hits/misses.

### 6. `config.py` - Configuration Management

**File:** `miniems/rootfs/usr/bin/config.py`

- Centralize config loading and saving.
- Use Pydantic models for validation.
- Ensure atomic file writes.

### 7. `database.py` - Database Operations

**File:** `miniems/rootfs/usr/bin/database.py`

- Handle all SQLite operations and migrations.
- Versioned schema upgrades on startup.

### 8. `tests/` - Testing

**Directory:** `miniems/rootfs/usr/bin/tests/`

- Add unit and integration tests for each module.
- Document how to run tests (pytest, coverage).

### 9. General Improvements

- Use consistent naming for modules and functions (e.g., `costs.py` for all cost-related logic).
- Add a section on error handling conventions (logging, retries, HA API failures).
- Centralize config loading (e.g., a `settings.py` or singleton config object).
- Add a `tests/` directory with example test files for each module.
- Update `README.md` and `DOCS.md` to reflect the new structure.
- Add module-level docstrings for each new file.
- Profile after refactoring to ensure no regressions (especially in cache and DB access).
- For future UI growth, consider a minimal template engine or static file serving for CSS/JS.

## New Structure of miniems_app.py

The main file is reduced to approximately 200-300 lines and now only contains:

- FastAPI app initialization
- CORS middleware
- Lifespan management (Starts/Stops Workers)
- Route Registration
- Icon Endpoint (`/icon.png`)

## Example File Structure After Modularization

```
miniems/rootfs/usr/bin/
├── miniems_app.py
├── workers.py
├── pages_html.py
├── helpers.py
├── cache.py
├── config.py
├── database.py
├── routes/
│   ├── __init__.py
│   ├── sensors.py
│   ├── config.py
│   ├── energy_costs.py
│   ├── logs.py
│   └── health.py
├── tests/
│   ├── test_workers.py
│   ├── test_routes.py
│   └── ...
```

---

**Note:**

- All HTML remains as Python strings, now stored in `pages_html.py` as separate variables.
- For any unclear or missing patterns, refer to `.github/copilot-instructions.md` and provide feedback for further improvement.
  │ ├── **init**.py (~50 lines - router registration)
  │ ├── sensors.py (~150 lines - sensor routes)
  │ ├── config.py (~200 lines - Config Routes)
  │ ├── energy_costs.py (~250 lines - Energy-Costs-Routes)
  │ ├── log

```

```
