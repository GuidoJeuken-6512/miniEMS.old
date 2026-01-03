Here is a concrete step-by-step plan to apply the modularization improvements from your updated document:

Modularization Implementation Plan
1. Preparation  ✅ **Done**
 Review the current miniems_app.py and identify all code sections: workers, routes, HTML strings, helpers, cache, config, DB.
 Create a backup branch or copy of the current codebase.
2. Extract Background Workers  ✅ **Done**
 Create miniems/rootfs/usr/bin/workers.py.
 Move all background worker functions and their state to this file.
 Refactor to use classes or dependency injection if possible.
 Add logging and error handling to each worker.
3. Extract API Routes  ⬜
 Create miniems/rootfs/usr/bin/routes/ directory.
 For each route group, create a module: sensors.py, config.py, energy_costs.py, logs.py, health.py.
 Move route logic to these modules, using FastAPI’s APIRouter.
 Register all routers in routes/__init__.py.
 Remove duplicate endpoints and ensure consistent error handling.
4. Extract HTML Pages  ⬜
 Create miniems/rootfs/usr/bin/pages_html.py.
 Move each HTML page to a separate Python string variable (e.g., MAIN_PAGE_HTML, CONFIG_PAGE_HTML, etc.).
 Import these variables in the relevant route handlers.
5. Extract Helper Functions  ⬜
 Create miniems/rootfs/usr/bin/helpers.py.
 Move all helper functions here.
 If helpers grow, split by domain (e.g., ha_helpers.py, config_helpers.py).
 Add error handling and logging.
6. Extract Cache Logic  ⬜
 Create miniems/rootfs/usr/bin/cache.py.
 Move sensor cache logic and constants here.
 Add logging for cache hits/misses and ensure robust TTL logic.
7. Centralize Configuration  ⬜
 Refactor config.py to centralize config loading and saving.
 Use Pydantic models for validation.
 Ensure atomic file writes.
8. Database Operations  ⬜
 Refactor database.py to handle all SQLite operations and migrations.
 Ensure versioned schema upgrades on startup.
9. Main App Refactor  ⬜
 Refactor miniems_app.py to only contain:
 FastAPI app initialization
 CORS middleware
 Lifespan management (start/stop workers)
 Route registration
 Icon endpoint
10. Testing & Documentation  ⬜
 Create miniems/rootfs/usr/bin/tests/ directory.
 Add unit and integration tests for each module.
 Document how to run tests (pytest, coverage).
 Update README.md and DOCS.md to reflect the new structure.
 Add module-level docstrings for each new file.
11. Performance & Profiling  ⬜
 Profile the refactored codebase to ensure no performance regressions.
 Optimize any slow modules (especially cache and DB access).
12. Future-Proofing  ⬜
 For future UI growth, consider a minimal template engine or static file serving for CSS/JS.
 Regularly review and refactor helpers and cache modules as the project evolves.