# Modularizing miniems_app.py

## Goal

To divide the 3039-line `miniems_app.py` file into logical modules to improve maintainability and clarity.

## Current Structure

The file contains:

- 4 Background Workers (approx. 220 lines)

- 26 API Endpoints (approx. 1500 lines)

- 4 HTML Pages as Python Strings (approx. 1200 lines)

- Helper Functions (approx. 80 lines)

- FastAPI App Setup and Lifespan (approx. 40 lines)

## Planned Modules

### 1. `workers.py` - Background Workers

**File:** `miniems/rootfs/usr/bin/workers.py`

Contains all Background Workers:

- `data_collection_worker()` - Collects energy sensor data (30s interval)

- `cost_calculation_worker()` - Calculates costs from power sensors (9s interval)

- `cost_sensor_update_worker()` - Updates HA sensors (60s interval)

- `housekeeping_worker()` - Database cleanup (daily)

**Global Variables:** Worker status flags and thread references are exported as module-level variables.

### 2. `routes/` - API routes (as a package)

**Directory:** `miniems/rootfs/usr/bin/routes/`

#### `routes/__init__.py`

Registers all routers in the FastAPI app.

#### `routes/sensors.py`

API endpoints for sensors:

- `GET /api/sensors/energy`
- `GET /api/sensors/power`
- `GET /api/sensors/soc`
- `GET /api/sensors/all`
- `GET /api/sensor/{entity_id}`
- `GET /api/sensors/values`

#### `routes/config.py`

Configuration endpoints:

- `GET /api/config`
- `POST /api/config`
- `POST /api/schedule/validate`

#### `routes/energy_costs.py`

Energy cost endpoints:

- `GET /api/energy-costs/current`
- `GET /api/energy-costs/history`
- `GET /api/energy-costs/daily-history`
- `GET `/api/energy-costs/hourly-today`

- `GET /api/energy-costs/breakdown`

**Note:** Remove duplicates (lines 2832-3006 are duplicates of 2832-2950).

` ...

```
`
`/api/energy-costs/hourly-today

``
``
```

```

```

```

```

```

```

```

```

` GET /api/energy-costs/hourly-today`

`.`
`.`
`.`
`.`

#### `routes/logs.py`

Log Endpoints:

- `GET /api/logs`

#### `routes/health.py`

Health Check:

- `GET /api/health`

#### 3. `pages.py` - HTML Pages

**File:** `miniems/rootfs/usr/bin/pages.py`

Contains all HTML pages as functions that return HTML strings:

- `get_main_page()` - Main Page (`/`)

- `get_config_page()` - Configuration Page (`/config`)

- `get_logs_page()` - Logs Page (`/logs`)

- `get_energy_costs_page()` - Energy Costs Page (`/energy-costs`)

#### 4. `helpers.py` - Helper Functions

**File:** `miniems/rootfs/usr/bin/helpers.py`

Contains helper functions:

- `get_bashio_config()`
- `set_bashio_config()`
- `get_ha_api_url()`
- `get_ha_token()`

### 5. `cache.py` - Sensor Cache

**File:** `miniems/rootfs/usr/bin/cache.py`

Contains sensor cache logic:

- Cache dictionaries (`sensor_cache`, `sensor_cache_timestamp`)

- `CACHE_TTL` constant

- Cache functions for `get_sensor_values()`

## New structure of miniems_app.py

The main file is reduced to approximately 200-300 lines and now only contains:

- FastAPI app initialization
- CORS middleware
- Lifespan management (Starts/Stops Workers)

- Route Registration
- Icon Endpoint (`/icon.png`)

## Implementation Steps

1. **Extract Workers:**

- Create `workers.py` with all 4 worker functions

- Export worker status variables

- Import into `miniems_app.py`

2. **Extract Routes:**

- Create `routes/` directory with `__init__.py`

- Create separate route modules (sensors, config, energy_costs, logs, health)

- Use FastAPI Router (`APIRouter`) for each route group

- Register routers in `routes/__init__.py`

- Import and register in `miniems_app.py`

3. **Extract HTML Pages:**

- Create `pages.py` with all HTML functions

- Import into `miniems_app.py` and use it as the route handler

4. **Extract Helper Functions:**

- Create `helpers.py` with all helper functions

- Import them into `miniems_app.py` and route modules

5. **Extract Cache:**

- Create `cache.py` with cache logic

- Move cache functionality from `get_sensor_values()`

6. **Cleanup:**

- Remove duplicates (e.g., duplicate `/api/energy-costs/current` endpoints)

- Update imports in all modules

- Test all endpoints

## Advantages

- **Maintainability:** Each module has clear responsibility
- **Clearness:** The main file is reduced from 3039 lines to ~300 lines

- **Testability:** Modules can be tested individually

- **Extensibility:** New routes can be easily added will be

## File structure after modularization

```
miniems/rootfs/usr/bin/
├── miniems_app.py (~300 lines - main file)
├── workers.py (~220 lines - background workers)
├── pages.py (~1200 lines - HTML pages)
├── helpers.py (~80 lines - helper functions)
├── cache.py (~50 lines - cache logic)
├── routes/
│ ├── __init__.py (~50 lines - router registration)
│ ├── sensors.py (~150 lines - sensor routes)
│ ├── config.py (~200 lines - Config Routes)
│ ├── energy_costs.py (~250 lines - Energy-Costs-Routes)
│ ├── log
```
