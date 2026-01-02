#!/usr/bin/env python3
"""
miniEMS FastAPI Application
Energy Management System with Home Assistant integration
"""

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from contextlib import asynccontextmanager
import os
import datetime
import json
import threading
import time
import subprocess

# Import modules
from config import SensorConfig, load_config, save_config
from database import init_database, save_energy_reading, cleanup_old_data
# calculate_daily_energy_flow removed - energy flow diagrams are no longer used
from ha_integration import (
    get_sensor_value, get_sensors_from_ha, delete_cost_sensors_from_ha, update_cost_sensors
)
# cost_calculation import removed - cost calculations are no longer used
from utils import validate_schedule_coverage, get_normalized_energy_sensor_value
from const import (
    VERSION, INGRESS_PORT, LOG_FILE_PATH, DEFAULT_UPDATE_INTERVAL,
    SECONDS_PER_DAY, HOUSEKEEPING_INTERVAL_SECONDS, HOUSEKEEPING_ERROR_RETRY_SECONDS,
    DEFAULT_CHART_HEIGHT, MIN_UPDATE_INTERVAL, MAX_DATA_RETENTION_DAYS, DEFAULT_FEED_IN_TARIFF,
    DEFAULT_COST_CALCULATION_INTERVAL,
    MIN_HOUR, MAX_HOUR, MIN_MINUTE, MAX_MINUTE,
    DEFAULT_BATTERY_STRATEGY_TYPE, DEFAULT_PRICE_THRESHOLD, DEFAULT_DATA_RETENTION_DAYS
)

# Background task for data collection
data_collection_running = False
data_collection_thread = None
cost_calculation_running = False
cost_calculation_thread = None
cost_sensor_update_running = False
cost_sensor_update_thread = None
housekeeping_running = False
housekeeping_thread = None

# Cache for sensor values to improve performance
sensor_cache = {}
sensor_cache_timestamp = {}
CACHE_TTL = 2  # Cache time-to-live in seconds

# sensor_update_worker removed - cost sensors are no longer used


def data_collection_worker():
    """Background worker to collect and save energy data (kWh, cumulative)"""
    global data_collection_running
    while data_collection_running:
        try:
            config = load_config()

            # Get current energy sensor values (kWh, cumulative)
            grid_import_energy_kwh = None
            grid_export_energy_kwh = None
            battery_charge_energy_kwh = None
            battery_discharge_energy_kwh = None
            pv_energy_kwh = None
            house_energy_kwh = None
            electricity_price = None
            battery_soc = None

            if config.grid_import_energy_sensor:
                grid_import_data = get_sensor_value(config.grid_import_energy_sensor)
                grid_import_energy_kwh = get_normalized_energy_sensor_value(config.grid_import_energy_sensor, grid_import_data)

            if config.grid_export_energy_sensor:
                grid_export_data = get_sensor_value(config.grid_export_energy_sensor)
                grid_export_energy_kwh = get_normalized_energy_sensor_value(config.grid_export_energy_sensor, grid_export_data)

            if config.battery_charge_energy_sensor:
                battery_charge_data = get_sensor_value(config.battery_charge_energy_sensor)
                battery_charge_energy_kwh = get_normalized_energy_sensor_value(config.battery_charge_energy_sensor, battery_charge_data)

            if config.battery_discharge_energy_sensor:
                battery_discharge_data = get_sensor_value(config.battery_discharge_energy_sensor)
                battery_discharge_energy_kwh = get_normalized_energy_sensor_value(config.battery_discharge_energy_sensor, battery_discharge_data)

            if config.pv_energy_sensor:
                pv_data = get_sensor_value(config.pv_energy_sensor)
                pv_energy_kwh = get_normalized_energy_sensor_value(config.pv_energy_sensor, pv_data)

            if config.house_energy_sensor:
                house_data = get_sensor_value(config.house_energy_sensor)
                house_energy_kwh = get_normalized_energy_sensor_value(config.house_energy_sensor, house_data)

            inverter_verluste_energy_kwh = None
            if config.inverter_verluste_energy_sensor:
                inverter_verluste_data = get_sensor_value(config.inverter_verluste_energy_sensor)
                inverter_verluste_energy_kwh = get_normalized_energy_sensor_value(config.inverter_verluste_energy_sensor, inverter_verluste_data)

            # Note: grid_power_w and electricity_price are now read in cost_calculation_worker (9s interval)
            # They are still saved here for database records, but cost calculation happens separately
            grid_power_w = None
            if config.grid_power_sensor:
                power_data = get_sensor_value(config.grid_power_sensor)
                if power_data.get("available"):
                    try:
                        grid_power_w = float(power_data.get("state", 0))
                    except (ValueError, TypeError):
                        pass

            if config.electricity_price_sensor:
                price_data = get_sensor_value(config.electricity_price_sensor)
                if price_data.get("available"):
                    try:
                        electricity_price = float(price_data.get("state", 0))
                    except (ValueError, TypeError):
                        pass

            if config.battery_soc_sensor:
                soc_data = get_sensor_value(config.battery_soc_sensor)
                if soc_data.get("available"):
                    try:
                        battery_soc = float(soc_data.get("state", 0))
                    except (ValueError, TypeError):
                        pass

            # Save to database (energy sensors only, 30s interval)
            save_energy_reading(grid_import_energy_kwh, grid_export_energy_kwh, battery_charge_energy_kwh,
                               battery_discharge_energy_kwh, pv_energy_kwh, house_energy_kwh,
                               inverter_verluste_energy_kwh, electricity_price, battery_soc, grid_power_w)

            # Note: Cost calculation is now done in separate cost_calculation_worker (9s interval)

            # Wait for next interval
            interval = config.update_interval if config.update_interval > 0 else DEFAULT_UPDATE_INTERVAL
            for _ in range(interval):
                if not data_collection_running:
                    break
                threading.Event().wait(1)
        except Exception as e:
            print(f"Error in data collection worker: {e}")
            threading.Event().wait(10)  # Wait 10 seconds on error


def cost_calculation_worker():
    """Background worker to calculate costs from power and price sensors (9s interval)"""
    global cost_calculation_running
    while cost_calculation_running:
        try:
            config = load_config()
            print(f"Cost calculation worker: Config loaded - load_power_sensor='{config.load_power_sensor}', pv_power_sensor='{config.pv_power_sensor}', grid_power_sensor='{config.grid_power_sensor}'")

            # Read power and price sensors (fast update for precise cost calculation)
            grid_power_w = None
            load_power_w = None
            pv_power_w = None
            electricity_price = None

            if config.grid_power_sensor:
                power_data = get_sensor_value(config.grid_power_sensor)
                if power_data.get("available"):
                    try:
                        grid_power_w = float(power_data.get("state", 0))
                        print(f"Cost calculation worker: Grid power = {grid_power_w}W")
                    except (ValueError, TypeError) as e:
                        print(f"Cost calculation worker: Error reading grid_power_sensor: {e}")
                else:
                    print(f"Cost calculation worker: Grid power sensor not available: {config.grid_power_sensor}")
            else:
                print("Cost calculation worker: grid_power_sensor not configured")

            if config.load_power_sensor:
                load_data = get_sensor_value(config.load_power_sensor)
                if load_data.get("available"):
                    try:
                        load_power_w = float(load_data.get("state", 0))
                        print(f"Cost calculation worker: Load power = {load_power_w}W")
                    except (ValueError, TypeError) as e:
                        print(f"Cost calculation worker: Error reading load_power_sensor: {e}")
                else:
                    print(f"Cost calculation worker: Load power sensor not available: {config.load_power_sensor}")
            else:
                print("Cost calculation worker: load_power_sensor not configured")

            if config.pv_power_sensor:
                pv_data = get_sensor_value(config.pv_power_sensor)
                if pv_data.get("available"):
                    try:
                        pv_power_w = float(pv_data.get("state", 0))
                        print(f"Cost calculation worker: PV power = {pv_power_w}W")
                    except (ValueError, TypeError) as e:
                        print(f"Cost calculation worker: Error reading pv_power_sensor: {e}")
                else:
                    print(f"Cost calculation worker: PV power sensor not available: {config.pv_power_sensor}")
            else:
                print("Cost calculation worker: pv_power_sensor not configured")

            if config.electricity_price_sensor:
                price_data = get_sensor_value(config.electricity_price_sensor)
                if price_data.get("available"):
                    try:
                        electricity_price = float(price_data.get("state", 0))
                        print(f"Cost calculation worker: Electricity price = {electricity_price}")
                    except (ValueError, TypeError) as e:
                        print(f"Cost calculation worker: Error reading electricity_price_sensor: {e}")
                else:
                    print(f"Cost calculation worker: Electricity price sensor not available: {config.electricity_price_sensor}")
            else:
                print("Cost calculation worker: electricity_price_sensor not configured")

            # Calculate and save cost increment if power sensor and price are available
            print(f"Cost calculation worker: Before calculation - grid_power_w={grid_power_w}, electricity_price={electricity_price}")
            if grid_power_w is not None and electricity_price is not None:
                from cost_calculation import calculate_cost_increment, calculate_house_consumption_cost, save_house_consumption_cost
                import datetime

                try:
                    # Create timestamp once and use it for both calculations
                    shared_timestamp = datetime.datetime.now().isoformat()

                    result = calculate_cost_increment(grid_power_w, electricity_price, config.feed_in_tariff, config.cost_calculation_interval, shared_timestamp)
                    print(f"Cost calculation worker: Grid cost calculation result: {result is not None}")

                    # Calculate house consumption costs if load_power and pv_power are available
                    print(f"Cost calculation worker: Checking house costs - result={result is not None}, load_power_w={load_power_w}, pv_power_w={pv_power_w}")
                    if result and load_power_w is not None and pv_power_w is not None:
                        # Use the same time difference as cost calculation (update interval)
                        time_diff_seconds = config.cost_calculation_interval
                        time_diff_hours = time_diff_seconds / 3600.0

                        # Convert price to €/kWh if needed
                        price_eur = electricity_price
                        if price_eur > 1.0:  # Likely in Cent
                            price_eur = price_eur / 100.0

                        print(f"Cost calculation worker: Calculating house costs - load={load_power_w}W, pv={pv_power_w}W, price={price_eur}€/kWh, time_diff={time_diff_hours}h")
                        # Calculate house costs
                        # Optional: battery_power_w aus Sensoren holen, hier als 0.0 gesetzt
                        battery_power_w = 0.0  # TODO: Aus Sensorwerten lesen, falls vorhanden
                        hypothetical_cost, actual_cost, actual_cost_with_battery = calculate_house_consumption_cost(
                            load_power_w, pv_power_w, price_eur, time_diff_hours, battery_power_w
                        )
                        print(f"Cost calculation worker: House costs calculated - hypothetical={hypothetical_cost:.4f}€, actual_pv={actual_cost:.4f}€, actual_pv_batt={actual_cost_with_battery:.4f}€")

                        # Save house consumption cost (use same timestamp as cost calculation)
                        save_result = save_house_consumption_cost(shared_timestamp, hypothetical_cost, actual_cost, actual_cost_with_battery)
                        print(f"Cost calculation worker: House costs saved with timestamp {shared_timestamp}: {save_result}")
                    else:
                        if not result:
                            print("Cost calculation worker: Skipping house costs - grid cost calculation returned None")
                        if load_power_w is None:
                            print("Cost calculation worker: Skipping house costs - load_power_w is None")
                        if pv_power_w is None:
                            print("Cost calculation worker: Skipping house costs - pv_power_w is None")

                except Exception as e:
                    print(f"Error calculating cost increment: {e}")
                    import traceback
                    traceback.print_exc()

            # Wait for next interval (9 seconds)
            interval = config.cost_calculation_interval if config.cost_calculation_interval > 0 else DEFAULT_COST_CALCULATION_INTERVAL
            for _ in range(interval):
                if not cost_calculation_running:
                    break
                threading.Event().wait(1)
        except Exception as e:
            print(f"Error in cost calculation worker: {e}")
            threading.Event().wait(10)  # Wait 10 seconds on error


def cost_sensor_update_worker():
    """Background worker to update cost sensors periodically"""
    global cost_sensor_update_running
    while cost_sensor_update_running:
        try:
            # Update sensors every 60 seconds
            threading.Event().wait(60)
            if cost_sensor_update_running:
                update_cost_sensors()
        except Exception as e:
            print(f"Error in cost sensor update worker: {e}")
            threading.Event().wait(60)  # Wait 60 seconds on error


def housekeeping_worker():
    """Background worker to run database housekeeping daily"""
    global housekeeping_running
    while housekeeping_running:
        try:
            config = load_config()
            retention_days = config.data_retention_days if config.data_retention_days > 0 else DEFAULT_DATA_RETENTION_DAYS

            # Run housekeeping
            result = cleanup_old_data(retention_days)
            if result.get("success"):
                print(f"Housekeeping completed: Deleted {result.get('total_deleted', 0)} records")
            else:
                print(f"Housekeeping error: {result.get('error', 'Unknown error')}")

            # Wait before next cleanup
            for _ in range(HOUSEKEEPING_INTERVAL_SECONDS):
                if not housekeeping_running:
                    break
                threading.Event().wait(1)
        except Exception as e:
            print(f"Error in housekeeping worker: {e}")
            threading.Event().wait(HOUSEKEEPING_ERROR_RETRY_SECONDS)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    global data_collection_running, data_collection_thread, cost_calculation_running, cost_calculation_thread, cost_sensor_update_running, cost_sensor_update_thread, housekeeping_running, housekeeping_thread

    # Startup: Load and verify configuration
    print("Starting miniEMS application...")

    # Initialize database
    init_database()

    config = load_config()
    print(f"Configuration loaded: Grid Import={config.grid_import_energy_sensor}, Grid Export={config.grid_export_energy_sensor}, PV Energy={config.pv_energy_sensor}, Battery Charge={config.battery_charge_energy_sensor}, Battery Discharge={config.battery_discharge_energy_sensor}, House Energy={config.house_energy_sensor}, SOC={config.battery_soc_sensor}, Price={config.electricity_price_sensor}")
    if config.ha_api_token:
        print("Long-Lived Access Token configured")
    else:
        print("No Long-Lived Access Token configured (using automatic tokens)")

    # Start background data collection
    data_collection_running = True
    data_collection_thread = threading.Thread(target=data_collection_worker, daemon=True)
    data_collection_thread.start()
    print("Data collection worker started")

    # Sensor update worker removed - cost sensors are no longer used

    # Start cost calculation worker (9s interval for power and price)
    cost_calculation_running = True
    cost_calculation_thread = threading.Thread(target=cost_calculation_worker, daemon=True)
    cost_calculation_thread.start()
    print("Cost calculation worker started")

    # Start cost sensor update worker (updates HA sensors every 60s)
    cost_sensor_update_running = True
    cost_sensor_update_thread = threading.Thread(target=cost_sensor_update_worker, daemon=True)
    cost_sensor_update_thread.start()
    print("Cost sensor update worker started")

    # Start housekeeping worker
    housekeeping_running = True
    housekeeping_thread = threading.Thread(target=housekeeping_worker, daemon=True)
    housekeeping_thread.start()
    print("Housekeeping worker started")

    # Delete cost sensors from HA on startup (one-time cleanup)
    try:
        print("Cleaning up cost sensors from Home Assistant...")
        delete_cost_sensors_from_ha()
    except Exception as e:
        print(f"Error cleaning up cost sensors: {e}")

    yield

    # Shutdown
    print("Shutting down miniEMS application...")
    data_collection_running = False
    cost_calculation_running = False
    cost_sensor_update_running = False
    housekeeping_running = False
    if data_collection_thread:
        data_collection_thread.join(timeout=5)
    if cost_calculation_thread:
        cost_calculation_thread.join(timeout=5)
    if cost_sensor_update_thread:
        cost_sensor_update_thread.join(timeout=5)
    if housekeeping_thread:
        housekeeping_thread.join(timeout=5)

app = FastAPI(title="miniEMS", version=VERSION, lifespan=lifespan)

# Serve static files (icon)
@app.get("/icon.png")
async def get_icon():
    """Serve the miniEMS icon"""
    # Icon is in the same directory as the script
    icon_path = os.path.join(os.path.dirname(__file__), "icon.png")
    if os.path.exists(icon_path):
        return FileResponse(icon_path, media_type="image/png")
    return JSONResponse({"error": "Icon not found"}, status_code=404)

# Configure CORS for Home Assistant Ingress
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Helper functions (kept for backward compatibility if needed)
# All helper functions have been moved to separate modules:
# - config.py: Configuration management
# - database.py: Database operations
# - cost_calculation.py: Cost calculation logic
# - ha_integration.py: Home Assistant API integration
# - utils.py: Utility functions (schedule validation, etc.)

# API Endpoints
@app.get("/api/sensors/energy")
async def get_energy_sensors():
    """Get all energy sensors (kWh, cumulative)"""
    sensors = get_sensors_from_ha(filter_type="energy")
    return {"sensors": sensors}


@app.get("/api/sensors/power")
async def get_power_sensors():
    """Get all power sensors (for backward compatibility)"""
    sensors = get_sensors_from_ha(filter_type="power")
    return {"sensors": sensors}


@app.get("/api/sensors/soc")
async def get_soc_sensors():
    """Get all SOC sensors"""
    sensors = get_sensors_from_ha(filter_type="soc")
    return {"sensors": sensors}


@app.get("/api/sensors/all")
async def get_all_sensors():
    """Get all sensors"""
    sensors = get_sensors_from_ha()
    return {"sensors": sensors}


@app.get("/api/config")
async def get_config():
    """Get current configuration"""
    config = load_config()
    return {
        "ha_api_token": config.ha_api_token if config.ha_api_token else "",
        "grid_import_energy_sensor": config.grid_import_energy_sensor,
        "grid_import_energy_sensor_daily": config.grid_import_energy_sensor_daily,
        "grid_export_energy_sensor": config.grid_export_energy_sensor,
        "grid_export_energy_sensor_daily": config.grid_export_energy_sensor_daily,
        "pv_energy_sensor": config.pv_energy_sensor,
        "pv_energy_sensor_daily": config.pv_energy_sensor_daily,
        "battery_charge_energy_sensor": config.battery_charge_energy_sensor,
        "battery_charge_energy_sensor_daily": config.battery_charge_energy_sensor_daily,
        "battery_discharge_energy_sensor": config.battery_discharge_energy_sensor,
        "battery_discharge_energy_sensor_daily": config.battery_discharge_energy_sensor_daily,
        "house_energy_sensor": config.house_energy_sensor,
        "house_energy_sensor_daily": config.house_energy_sensor_daily,
        "inverter_verluste_energy_sensor": config.inverter_verluste_energy_sensor,
        "inverter_verluste_energy_sensor_daily": config.inverter_verluste_energy_sensor_daily,
        "battery_soc_sensor": config.battery_soc_sensor,
        "electricity_price_sensor": config.electricity_price_sensor,
        "grid_power_sensor": config.grid_power_sensor,
        "pv_power_sensor": config.pv_power_sensor,
        "load_power_sensor": config.load_power_sensor,
        "feed_in_tariff": config.feed_in_tariff,
        "battery_strategy_type": config.battery_strategy_type,
        "price_threshold": config.price_threshold,
        "charge_schedule": config.charge_schedule,
        "schedule_config": config.schedule_config,
        "update_interval": config.update_interval,
        "cost_calculation_interval": config.cost_calculation_interval,
        "data_retention_days": config.data_retention_days
    }


@app.post("/api/schedule/validate")
async def validate_schedule_endpoint(schedule_data: dict):
    """Validate schedule configuration"""
    from config import ScheduleConfig
    from utils import validate_schedule_coverage
    try:
        schedule = ScheduleConfig(**schedule_data)
        is_valid, error_message = validate_schedule_coverage(schedule)
        if is_valid:
            return {"status": "success", "message": "Zeitplan ist gültig"}
        else:
            return JSONResponse(
                status_code=400,
                content={"status": "error", "message": error_message}
            )
    except Exception as e:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": f"Fehler bei der Validierung: {str(e)}"}
        )


@app.post("/api/config")
async def save_config_endpoint(request: Request):
    """Save configuration"""
    try:
        data = await request.json()

        # Safely convert numeric values with error handling
        try:
            price_threshold = float(data.get("price_threshold", DEFAULT_PRICE_THRESHOLD))
        except (ValueError, TypeError):
            price_threshold = DEFAULT_PRICE_THRESHOLD

        try:
            update_interval = int(data.get("update_interval", DEFAULT_UPDATE_INTERVAL))
        except (ValueError, TypeError):
            update_interval = DEFAULT_UPDATE_INTERVAL

        try:
            data_retention_days = int(data.get("data_retention_days", DEFAULT_DATA_RETENTION_DAYS))
        except (ValueError, TypeError):
            data_retention_days = DEFAULT_DATA_RETENTION_DAYS

        # Safely convert boolean values
        def safe_bool(value, default=False):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                return value.lower() in ("true", "1", "yes", "on")
            return bool(value) if value is not None else default

        # Debug: Log received data
        print(f"Received pv_power_sensor: {data.get('pv_power_sensor', 'NOT FOUND')}")
        print(f"Received load_power_sensor: {data.get('load_power_sensor', 'NOT FOUND')}")

        # Create SensorConfig from request data
        try:
            config = SensorConfig(
                ha_api_token=data.get("ha_api_token", "") or "",
                grid_import_energy_sensor=data.get("grid_import_energy_sensor", "") or "",
                grid_import_energy_sensor_daily=safe_bool(data.get("grid_import_energy_sensor_daily"), False),
                grid_export_energy_sensor=data.get("grid_export_energy_sensor", "") or "",
                grid_export_energy_sensor_daily=safe_bool(data.get("grid_export_energy_sensor_daily"), False),
                pv_energy_sensor=data.get("pv_energy_sensor", "") or "",
                pv_energy_sensor_daily=safe_bool(data.get("pv_energy_sensor_daily"), False),
                battery_charge_energy_sensor=data.get("battery_charge_energy_sensor", "") or "",
                battery_charge_energy_sensor_daily=safe_bool(data.get("battery_charge_energy_sensor_daily"), False),
                battery_discharge_energy_sensor=data.get("battery_discharge_energy_sensor", "") or "",
                battery_discharge_energy_sensor_daily=safe_bool(data.get("battery_discharge_energy_sensor_daily"), False),
                house_energy_sensor=data.get("house_energy_sensor", "") or "",
                house_energy_sensor_daily=safe_bool(data.get("house_energy_sensor_daily"), False),
                inverter_verluste_energy_sensor=data.get("inverter_verluste_energy_sensor", "") or "",
                inverter_verluste_energy_sensor_daily=safe_bool(data.get("inverter_verluste_energy_sensor_daily"), False),
                battery_soc_sensor=data.get("battery_soc_sensor", "") or "",
                electricity_price_sensor=data.get("electricity_price_sensor", "") or "",
                grid_power_sensor=data.get("grid_power_sensor", "") or "",
                pv_power_sensor=data.get("pv_power_sensor", "") or "",
                load_power_sensor=data.get("load_power_sensor", "") or "",
                feed_in_tariff=float(data.get("feed_in_tariff", DEFAULT_FEED_IN_TARIFF)),
                battery_strategy_type=data.get("battery_strategy_type", DEFAULT_BATTERY_STRATEGY_TYPE) or DEFAULT_BATTERY_STRATEGY_TYPE,
                price_threshold=price_threshold,
                charge_schedule=data.get("charge_schedule", "") or "",
                schedule_config=data.get("schedule_config", "") or "",
                update_interval=update_interval,
                cost_calculation_interval=int(data.get("cost_calculation_interval", DEFAULT_COST_CALCULATION_INTERVAL)),
                data_retention_days=data_retention_days
            )
        except Exception as e:
            import traceback
            error_details = traceback.format_exc()
            print(f"Error creating SensorConfig: {e}")
            print(f"Traceback: {error_details}")
            return JSONResponse(
                status_code=400,
                content={"status": "error", "message": f"Fehler beim Erstellen der Konfiguration: {str(e)}"}
            )

        # Validate schedule if schedule_config is provided
        if config.schedule_config and config.battery_strategy_type == "schedule":
            try:
                from config import ScheduleConfig
                from utils import validate_schedule_coverage
                schedule_data = json.loads(config.schedule_config)
                schedule = ScheduleConfig(**schedule_data)
                is_valid, error_message = validate_schedule_coverage(schedule)
                if not is_valid:
                    return JSONResponse(
                        status_code=400,
                        content={"status": "error", "message": error_message}
                    )
            except json.JSONDecodeError as e:
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "message": f"Ungültiges JSON im Zeitplan: {str(e)}"}
                )
            except Exception as e:
                return JSONResponse(
                    status_code=400,
                    content={"status": "error", "message": f"Ungültiger Zeitplan: {str(e)}"}
                )

        success = save_config(config)
        if success:
            return {"status": "success", "message": "Configuration saved"}
        return JSONResponse(
            status_code=500,
            content={"status": "error", "message": "Failed to save configuration"}
        )
    except json.JSONDecodeError as e:
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": f"Ungültiges JSON: {str(e)}"}
        )
    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        print(f"Error in save_config_endpoint: {e}")
        print(f"Traceback: {error_details}")
        return JSONResponse(
            status_code=400,
            content={"status": "error", "message": f"Invalid request: {str(e)}"}
        )


@app.get("/api/sensor/{entity_id}")
async def get_sensor(entity_id: str):
    """Get sensor value"""
    value = get_sensor_value(entity_id)
    return value


@app.get("/api/sensors/values")
async def get_sensor_values():
    """Get all configured sensor values (energy sensors) with caching"""
    import time
    current_time = time.time()
    config = load_config()
    values = {}

    def get_cached_sensor_value(sensor_key, entity_id):
        """Get sensor value from cache or fetch if expired"""
        if entity_id:
            cache_key = f"{sensor_key}_{entity_id}"
            # Check if cached value is still valid
            if cache_key in sensor_cache and cache_key in sensor_cache_timestamp:
                cache_age = current_time - sensor_cache_timestamp[cache_key]
                if cache_age < CACHE_TTL:
                    return sensor_cache[cache_key]
            # Fetch new value and cache it
            value = get_sensor_value(entity_id)
            sensor_cache[cache_key] = value
            sensor_cache_timestamp[cache_key] = current_time
            return value
        return None

    if config.grid_import_energy_sensor:
        values["grid_import_energy"] = get_cached_sensor_value("grid_import_energy", config.grid_import_energy_sensor)
    if config.grid_export_energy_sensor:
        values["grid_export_energy"] = get_cached_sensor_value("grid_export_energy", config.grid_export_energy_sensor)
    if config.pv_energy_sensor:
        values["pv_energy"] = get_cached_sensor_value("pv_energy", config.pv_energy_sensor)
    if config.battery_charge_energy_sensor:
        values["battery_charge_energy"] = get_cached_sensor_value("battery_charge_energy", config.battery_charge_energy_sensor)
    if config.battery_discharge_energy_sensor:
        values["battery_discharge_energy"] = get_cached_sensor_value("battery_discharge_energy", config.battery_discharge_energy_sensor)
    if config.house_energy_sensor:
        values["house_energy"] = get_cached_sensor_value("house_energy", config.house_energy_sensor)
    if config.inverter_verluste_energy_sensor:
        values["inverter_verluste_energy"] = get_cached_sensor_value("inverter_verluste_energy", config.inverter_verluste_energy_sensor)
    if config.battery_soc_sensor:
        values["battery_soc"] = get_cached_sensor_value("battery_soc", config.battery_soc_sensor)
    if config.electricity_price_sensor:
        values["electricity_price"] = get_cached_sensor_value("electricity_price", config.electricity_price_sensor)

    return values


@app.post("/api/housekeeping/run")
async def run_housekeeping():
    """Manually trigger database housekeeping"""
    try:
        config = load_config()
        retention_days = config.data_retention_days if config.data_retention_days > 0 else DEFAULT_DATA_RETENTION_DAYS
        result = cleanup_old_data(retention_days)
        return result
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


@app.post("/api/cleanup/cost-sensors")
async def cleanup_cost_sensors():
    """Delete all miniEMS cost sensors from Home Assistant"""
    try:
        success = delete_cost_sensors_from_ha()
        return {
            "success": success,
            "message": "Cost sensors deleted from Home Assistant" if success else "Failed to delete cost sensors"
        }
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"success": False, "error": str(e)}
        )


# Helper functions (kept for backward compatibility if needed)
def get_bashio_config(key: str, default: str = "") -> str:
    """Get configuration value from bashio"""
    try:
        result = subprocess.run(
            ["bashio", "config", key],
            capture_output=True,
            text=True,
            timeout=2
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return default
    except Exception:
        return default


def set_bashio_config(key: str, value: str) -> bool:
    """Set configuration value using bashio (read-only, returns False)"""
    # bashio config is read-only from addon, we'll use a file-based approach
    return False


def get_ha_api_url() -> str:
    """Get Home Assistant API URL"""
    # In Home Assistant addons, we can access HA via supervisor API
    # Try to get supervisor URL from environment or use default
    supervisor_url = os.getenv("SUPERVISOR", "http://supervisor")
    # If not set, try to get from container environment
    if supervisor_url == "http://supervisor" or not supervisor_url:
        env_file = "/run/s6/container_environment/SUPERVISOR"
        if os.path.exists(env_file):
            try:
                with open(env_file, "r") as f:
                    supervisor_url = f.read().strip()
            except Exception:
                supervisor_url = "http://supervisor"
    # Home Assistant core API is available via supervisor
    return f"{supervisor_url}/core/api"


def get_ha_token() -> str:
    """Get Home Assistant API token"""
    # Try multiple locations for the token
    token_locations = [
        "/run/s6/container_environment/SUPERVISOR_TOKEN",
        "/run/s6/container_environment/SUPERVISOR_TOKEN_FILE",
        "/data/options.json"  # Fallback
    ]

    for location in token_locations:
        if os.path.exists(location):
            try:
                with open(location, "r") as f:
                    token = f.read().strip()
                    if token:
                        return token
            except Exception:
                pass

    # Try environment variable
    token = os.getenv("SUPERVISOR_TOKEN", "")
    if token:
        return token

    # Last resort: try to read from supervisor token file
    try:
        result = subprocess.run(
            ["bashio", "api", "supervisor", "info"],
            capture_output=True,
            text=True,
            timeout=2
        )
        # If bashio works, we can use supervisor API directly
        return "supervisor"
    except Exception:
        return ""


# get_sensors_from_ha is imported from ha_integration module - local definition removed to avoid conflicts


# get_sensor_value, save_config, and load_config are imported from modules - local definitions removed to avoid conflicts
# get_pv_total_power is no longer needed (we use energy sensors now, not power sensors)

# Duplicate API endpoints removed - already defined above (lines 240-416)


# HTML Pages
@app.get("/", response_class=HTMLResponse)
async def root():
    """Main page with sensor values"""
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>miniEMS - Home Assistant Add-on</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            * {
                margin: 0;
                padding: 0;
                box-sizing: border-box;
            }
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                background: linear-gradient(135deg, #03a9f4 0%, #0288d1 50%, #01579b 100%);
                min-height: 100vh;
                padding: 20px;
            }
            .container {
                max-width: 1200px;
                margin: 0 auto;
            }
            .header {
                background: white;
                padding: 15px 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .header-top {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                margin-bottom: 5px;
            }
            .logo {
                display: inline-block;
                width: 40px;
                height: 40px;
                flex-shrink: 0;
            }
            .logo img {
                width: 100%;
                height: 100%;
                object-fit: contain;
            }
            h1 {
                color: #03a9f4;
                margin: 0;
                display: inline-block;
            }
            .nav {
                margin-top: 15px;
            }
            .nav a {
                color: #03a9f4;
                text-decoration: none;
                margin: 0 15px;
                padding: 8px 16px;
                border-radius: 4px;
                transition: background 0.3s;
            }
            .nav a:hover {
                background: #f0f0f0;
            }
            .nav a.active {
                border-bottom: 2px solid #333;
            }
            .sensors-grid {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
                gap: 20px;
                margin-bottom: 20px;
            }
            .sensor-card {
                background: white;
                padding: 25px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            }
            .sensor-card h3 {
                color: #666;
                font-size: 14px;
                text-transform: uppercase;
                margin-bottom: 10px;
            }
            .sensor-value {
                font-size: 36px;
                font-weight: bold;
                color: #03a9f4;
                margin-bottom: 5px;
            }
            .sensor-unit {
                color: #999;
                font-size: 14px;
            }
            .sensor-name {
                color: #666;
                font-size: 12px;
                margin-top: 10px;
            }
            .sensor-unavailable {
                color: #999;
                font-style: italic;
            }
            .refresh-btn {
                background: #03a9f4;
                color: white;
                border: none;
                padding: 10px 20px;
                border-radius: 6px;
                cursor: pointer;
                font-size: 14px;
                margin-top: 20px;
            }
            .refresh-btn:hover {
                background: #0288d1;
            }
            .config-warning {
                background: #fff3cd;
                border: 1px solid #ffc107;
                border-left: 4px solid #ff9800;
                border-radius: 8px;
                padding: 15px 20px;
                margin-bottom: 20px;
                display: none;
            }
            .config-warning.show {
                display: block;
            }
            .config-warning h4 {
                color: #856404;
                margin: 0 0 10px 0;
                font-size: 16px;
                display: flex;
                align-items: center;
                gap: 8px;
            }
            .config-warning ul {
                margin: 10px 0 0 0;
                padding-left: 20px;
                color: #856404;
            }
            .config-warning li {
                margin: 5px 0;
            }
            .config-warning a {
                color: #03a9f4;
                text-decoration: none;
                font-weight: bold;
            }
            .config-warning a:hover {
                text-decoration: underline;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="header-top">
                    <div class="logo"><img src="./icon.png" alt="miniEMS Logo"></div>
                    <h1>miniEMS - Hauptseite</h1>
                </div>
                <div class="nav">
                    <a href="./" class="active">Hauptseite</a>
                    <a href="./config">Konfiguration</a>
                    <a href="./energy-costs">Energiekosten</a>
                    <a href="./logs">Logs</a>
                </div>
            </div>


            <div style="margin-bottom: 20px; text-align: center;">
                <button id="autoRefreshBtn" onclick="toggleAutoRefresh()" style="padding: 10px 20px; background-color: #03a9f4; color: white; border: none; border-radius: 6px; cursor: pointer; font-size: 14px; font-weight: bold;">
                    Auto-Refresh: AUS
                </button>
                <button onclick="loadSensorValues()" style="padding: 10px 20px; background-color: #4caf50; color: white; border: none; border-radius: 6px; cursor: pointer; font-size: 14px; font-weight: bold; margin-left: 10px;">
                    Aktualisieren
                </button>
            </div>

            <!-- Kostenblock entfernt: Nur auf Energiekosten-Seite anzeigen -->

            <div class="config-warning" id="configWarning">
                <h4>⚠️ Sensor-Konfiguration unvollständig</h4>
                <p>Folgende Sensoren sind nicht konfiguriert:</p>
                <ul id="missingSensorsList"></ul>
                <p style="margin-top: 10px;">Bitte konfigurieren Sie die fehlenden Sensoren in der <a href="./config">Konfiguration</a>.</p>
            </div>

            <div class="sensors-grid" id="sensorsGrid">
                <div class="sensor-card">
                    <h3>Grid Import Energie</h3>
                    <div class="sensor-value" id="gridImportEnergyValue">-</div>
                    <div class="sensor-unit" id="gridImportEnergyUnit">kWh</div>
                    <div class="sensor-name" id="gridImportEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="gridImportEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Grid Export Energie</h3>
                    <div class="sensor-value" id="gridExportEnergyValue">-</div>
                    <div class="sensor-unit" id="gridExportEnergyUnit">kWh</div>
                    <div class="sensor-name" id="gridExportEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="gridExportEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>PV Energie</h3>
                    <div class="sensor-value" id="pvEnergyValue">-</div>
                    <div class="sensor-unit" id="pvEnergyUnit">kWh</div>
                    <div class="sensor-name" id="pvEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="pvEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Batterie Lade-Energie</h3>
                    <div class="sensor-value" id="batteryChargeEnergyValue">-</div>
                    <div class="sensor-unit" id="batteryChargeEnergyUnit">kWh</div>
                    <div class="sensor-name" id="batteryChargeEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="batteryChargeEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Batterie Entlade-Energie</h3>
                    <div class="sensor-value" id="batteryDischargeEnergyValue">-</div>
                    <div class="sensor-unit" id="batteryDischargeEnergyUnit">kWh</div>
                    <div class="sensor-name" id="batteryDischargeEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="batteryDischargeEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Haus Energie</h3>
                    <div class="sensor-value" id="houseEnergyValue">-</div>
                    <div class="sensor-unit" id="houseEnergyUnit">kWh</div>
                    <div class="sensor-name" id="houseEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="houseEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Inverter Verluste</h3>
                    <div class="sensor-value" id="inverterVerlusteEnergyValue">-</div>
                    <div class="sensor-unit" id="inverterVerlusteEnergyUnit">kWh</div>
                    <div class="sensor-name" id="inverterVerlusteEnergyName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="inverterVerlusteEnergyLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Battery SOC</h3>
                    <div class="sensor-value" id="batterySOCValue">-</div>
                    <div class="sensor-unit" id="batterySOCUnit">%</div>
                    <div class="sensor-name" id="batterySOCName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="batterySOCLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
                <div class="sensor-card">
                    <h3>Strompreis</h3>
                    <div class="sensor-value" id="electricityPriceValue">-</div>
                    <div class="sensor-unit" id="electricityPriceUnit">€/kWh</div>
                    <div class="sensor-name" id="electricityPriceName">Nicht konfiguriert</div>
                    <div class="sensor-last-change" id="electricityPriceLastChange" style="font-size: 11px; color: #666; margin-top: 5px;">-</div>
                </div>
            </div>
        </div>

        <script>
            let autoRefreshInterval = null;
            let lastSensorValues = {}; // Store last sensor data for last_changed updates

            function formatLastChange(sensorData) {
                if (!sensorData || !sensorData.last_changed) {
                    return '-';
                }
                const lastChanged = new Date(sensorData.last_changed);
                const now = new Date();
                const diffSeconds = Math.floor((now - lastChanged) / 1000);

                if (diffSeconds < 60) {
                    return `vor ${diffSeconds} Sekunden`;
                } else if (diffSeconds < 3600) {
                    const minutes = Math.floor(diffSeconds / 60);
                    return `vor ${minutes} Minute${minutes === 1 ? '' : 'n'}`;
                } else if (diffSeconds < 86400) {
                    const hours = Math.floor(diffSeconds / 3600);
                    return `vor ${hours} Stunde${hours === 1 ? '' : 'n'}`;
                } else {
                    return lastChanged.toLocaleString(); // Full date/time for older changes
                }
            }

            function updateLastChange(sensorId, sensorData) {
                const lastChangeElement = document.getElementById(sensorId + 'LastChange');
                if (lastChangeElement) {
                    if (sensorData && sensorData.last_changed) {
                        lastSensorValues[sensorId] = sensorData; // Store full sensor data
                        lastChangeElement.textContent = 'Letzte Änderung: ' + formatLastChange(sensorData);
                    } else {
                        delete lastSensorValues[sensorId];
                        lastChangeElement.textContent = '-';
                    }
                }
            }

            async function loadSensorValues() {
                try {
                    const response = await fetch('./api/sensors/values');
                    const data = await response.json();

                    // Grid Import Energy
                    if (data.grid_import_energy && data.grid_import_energy.available) {
                        document.getElementById('gridImportEnergyValue').textContent = parseFloat(data.grid_import_energy.state).toFixed(2);
                        document.getElementById('gridImportEnergyUnit').textContent = data.grid_import_energy.unit || 'kWh';
                        document.getElementById('gridImportEnergyName').textContent = data.grid_import_energy.name;
                        updateLastChange('gridImportEnergy', data.grid_import_energy);
                    } else {
                        document.getElementById('gridImportEnergyValue').textContent = '-';
                        document.getElementById('gridImportEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('gridImportEnergy', null);
                    }

                    // Grid Export Energy
                    if (data.grid_export_energy && data.grid_export_energy.available) {
                        document.getElementById('gridExportEnergyValue').textContent = parseFloat(data.grid_export_energy.state).toFixed(2);
                        document.getElementById('gridExportEnergyUnit').textContent = data.grid_export_energy.unit || 'kWh';
                        document.getElementById('gridExportEnergyName').textContent = data.grid_export_energy.name;
                        updateLastChange('gridExportEnergy', data.grid_export_energy);
                    } else {
                        document.getElementById('gridExportEnergyValue').textContent = '-';
                        document.getElementById('gridExportEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('gridExportEnergy', null);
                    }

                    // PV Energy
                    if (data.pv_energy && data.pv_energy.available) {
                        document.getElementById('pvEnergyValue').textContent = parseFloat(data.pv_energy.state).toFixed(2);
                        document.getElementById('pvEnergyUnit').textContent = data.pv_energy.unit || 'kWh';
                        document.getElementById('pvEnergyName').textContent = data.pv_energy.name;
                        updateLastChange('pvEnergy', data.pv_energy);
                    } else {
                        document.getElementById('pvEnergyValue').textContent = '-';
                        document.getElementById('pvEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('pvEnergy', null);
                    }

                    // Battery Charge Energy
                    if (data.battery_charge_energy && data.battery_charge_energy.available) {
                        document.getElementById('batteryChargeEnergyValue').textContent = parseFloat(data.battery_charge_energy.state).toFixed(2);
                        document.getElementById('batteryChargeEnergyUnit').textContent = data.battery_charge_energy.unit || 'kWh';
                        document.getElementById('batteryChargeEnergyName').textContent = data.battery_charge_energy.name;
                        updateLastChange('batteryChargeEnergy', data.battery_charge_energy);
                    } else {
                        document.getElementById('batteryChargeEnergyValue').textContent = '-';
                        document.getElementById('batteryChargeEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('batteryChargeEnergy', null);
                    }

                    // Battery Discharge Energy
                    if (data.battery_discharge_energy && data.battery_discharge_energy.available) {
                        document.getElementById('batteryDischargeEnergyValue').textContent = parseFloat(data.battery_discharge_energy.state).toFixed(2);
                        document.getElementById('batteryDischargeEnergyUnit').textContent = data.battery_discharge_energy.unit || 'kWh';
                        document.getElementById('batteryDischargeEnergyName').textContent = data.battery_discharge_energy.name;
                        updateLastChange('batteryDischargeEnergy', data.battery_discharge_energy);
                    } else {
                        document.getElementById('batteryDischargeEnergyValue').textContent = '-';
                        document.getElementById('batteryDischargeEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('batteryDischargeEnergy', null);
                    }

                    // House Energy
                    if (data.house_energy && data.house_energy.available) {
                        document.getElementById('houseEnergyValue').textContent = parseFloat(data.house_energy.state).toFixed(2);
                        document.getElementById('houseEnergyUnit').textContent = data.house_energy.unit || 'kWh';
                        document.getElementById('houseEnergyName').textContent = data.house_energy.name;
                        updateLastChange('houseEnergy', data.house_energy);
                    } else {
                        document.getElementById('houseEnergyValue').textContent = '-';
                        document.getElementById('houseEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('houseEnergy', null);
                    }

                    // Inverter Verluste Energy
                    if (data.inverter_verluste_energy && data.inverter_verluste_energy.available) {
                        document.getElementById('inverterVerlusteEnergyValue').textContent = parseFloat(data.inverter_verluste_energy.state).toFixed(2);
                        document.getElementById('inverterVerlusteEnergyUnit').textContent = data.inverter_verluste_energy.unit || 'kWh';
                        document.getElementById('inverterVerlusteEnergyName').textContent = data.inverter_verluste_energy.name;
                        updateLastChange('inverterVerlusteEnergy', data.inverter_verluste_energy);
                    } else {
                        document.getElementById('inverterVerlusteEnergyValue').textContent = '-';
                        document.getElementById('inverterVerlusteEnergyName').textContent = 'Nicht verfügbar';
                        updateLastChange('inverterVerlusteEnergy', null);
                    }

                    // Battery SOC
                    if (data.battery_soc && data.battery_soc.available) {
                        document.getElementById('batterySOCValue').textContent = parseFloat(data.battery_soc.state).toFixed(1);
                        document.getElementById('batterySOCUnit').textContent = data.battery_soc.unit || '%';
                        document.getElementById('batterySOCName').textContent = data.battery_soc.name;
                        updateLastChange('batterySOC', data.battery_soc);
                    } else {
                        document.getElementById('batterySOCValue').textContent = '-';
                        document.getElementById('batterySOCName').textContent = 'Nicht verfügbar';
                        updateLastChange('batterySOC', null);
                    }

                    // Electricity Price
                    if (data.electricity_price && data.electricity_price.available) {
                        document.getElementById('electricityPriceValue').textContent = parseFloat(data.electricity_price.state).toFixed(4);
                        document.getElementById('electricityPriceUnit').textContent = data.electricity_price.unit || '€/kWh';
                        document.getElementById('electricityPriceName').textContent = data.electricity_price.name;
                        updateLastChange('electricityPrice', data.electricity_price);
                    } else {
                        document.getElementById('electricityPriceValue').textContent = '-';
                        document.getElementById('electricityPriceName').textContent = 'Nicht konfiguriert';
                        updateLastChange('electricityPrice', null);
                    }
                } catch (error) {
                    console.error('Error loading sensor values:', error);
                }
            }

            function toggleAutoRefresh() {
                const btn = document.getElementById('autoRefreshBtn');
                if (autoRefreshInterval) {
                    clearInterval(autoRefreshInterval);
                    autoRefreshInterval = null;
                    btn.textContent = 'Auto-Refresh: AUS';
                    btn.style.backgroundColor = '#03a9f4';
                } else {
                    autoRefreshInterval = setInterval(loadSensorValues, 5000);
                    btn.textContent = 'Auto-Refresh: EIN (5s)';
                    btn.style.backgroundColor = '#4CAF50';
                    loadSensorValues(); // Load immediately when activated
                }
            }

            // Update last change timestamps periodically (every second) when auto-refresh is active
            function updateLastChangeTimestamps() {
                if (autoRefreshInterval) { // Only update if auto-refresh is active
                    Object.keys(lastSensorValues).forEach(sensorId => {
                        const lastChangeElement = document.getElementById(sensorId + 'LastChange');
                        if (lastChangeElement && lastSensorValues[sensorId]) {
                            lastChangeElement.textContent = 'Letzte Änderung: ' + formatLastChange(lastSensorValues[sensorId]);
                        }
                    });
                }
            }

            async function checkSensorConfiguration() {
                try {
                    const response = await fetch('./api/config');
                    const config = await response.json();

                    const missingSensors = [];
                    const sensorLabels = {
                        grid_import_energy_sensor: 'Grid Import Energie',
                        grid_export_energy_sensor: 'Grid Export Energie',
                        pv_energy_sensor: 'PV Energie',
                        battery_charge_energy_sensor: 'Batterie Lade-Energie',
                        battery_discharge_energy_sensor: 'Batterie Entlade-Energie',
                        house_energy_sensor: 'Haus Energie',
                        battery_soc_sensor: 'Battery SOC',
                        electricity_price_sensor: 'Strompreis',
                        grid_power_sensor: 'Grid Power',
                        pv_power_sensor: 'PV Power',
                        load_power_sensor: 'Load Power'
                    };

                    // Check required sensors
                    const requiredSensors = [
                        'grid_import_energy_sensor',
                        'pv_energy_sensor',
                        'house_energy_sensor',
                        'electricity_price_sensor'
                    ];

                    requiredSensors.forEach(sensorKey => {
                        if (!config[sensorKey] || config[sensorKey].trim() === '') {
                            missingSensors.push(sensorLabels[sensorKey] || sensorKey);
                        }
                    });

                    // Check optional but recommended sensors
                    const recommendedSensors = [
                        'grid_export_energy_sensor',
                        'battery_charge_energy_sensor',
                        'battery_discharge_energy_sensor',
                        'battery_soc_sensor',
                        'grid_power_sensor'
                    ];

                    recommendedSensors.forEach(sensorKey => {
                        if (!config[sensorKey] || config[sensorKey].trim() === '') {
                            missingSensors.push(sensorLabels[sensorKey] || sensorKey + ' (empfohlen)');
                        }
                    });

                    // Show/hide warning
                    const warningDiv = document.getElementById('configWarning');
                    const missingList = document.getElementById('missingSensorsList');

                    if (missingSensors.length > 0) {
                        missingList.innerHTML = missingSensors.map(sensor => `<li>${sensor}</li>`).join('');
                        warningDiv.classList.add('show');
                    } else {
                        warningDiv.classList.remove('show');
                    }
                } catch (error) {
                    console.error('Error checking sensor configuration:', error);
                }
            }

            // Load cost summary for today (hourly, default)
            async function loadCostSummaryToday() {
                try {
                    const response = await fetch('./api/energy-costs/hourly-today');
                    const data = await response.json();
                    // Summiere alle relevanten Kosten für heute
                    let sumHypothetical = 0, sumActual = 0, sumActualBattery = 0, sumHouse = 0, sumHousePV = 0;
                    if (Array.isArray(data.house_costs)) {
                        for (const entry of data.house_costs) {
                            sumHypothetical += entry.hypothetical_cost_eur || 0;
                            sumActual += entry.actual_cost_eur || 0;
                            sumActualBattery += entry.actual_cost_with_battery_eur || 0;
                            sumHouse += entry.house_cost_eur || 0;
                            sumHousePV += entry.house_cost_with_pv_eur || 0;
                        }
                    }
                    document.getElementById('costHypotheticalToday').textContent = sumHypothetical.toFixed(2) + ' €';
                    document.getElementById('costActualToday').textContent = sumActual.toFixed(2) + ' €';
                    document.getElementById('costActualBatteryToday').textContent = sumActualBattery.toFixed(2) + ' €';
                    document.getElementById('costHouseToday').textContent = sumHouse.toFixed(2) + ' €';
                    document.getElementById('costHousePVToday').textContent = sumHousePV.toFixed(2) + ' €';
                } catch (error) {
                    document.getElementById('costHypotheticalToday').textContent = '-';
                    document.getElementById('costActualToday').textContent = '-';
                    document.getElementById('costActualBatteryToday').textContent = '-';
                    document.getElementById('costHouseToday').textContent = '-';
                    document.getElementById('costHousePVToday').textContent = '-';
                }
            }

            // Load on page load
            loadSensorValues();
            checkSensorConfiguration();
            loadCostSummaryToday();

            // Update last change timestamps every second
            setInterval(updateLastChangeTimestamps, 1000);
        </script>
    </body>
    </html>
    """
    return html_content


@app.get("/config", response_class=HTMLResponse)
async def config_page():
    """Configuration page"""
    html_content = """
    <!DOCTYPE html>
    <html>
    <head>
        <title>miniEMS - Konfiguration</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            * {
                margin: 0;
                padding: 0;
                box-sizing: border-box;
            }
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                background: linear-gradient(135deg, #03a9f4 0%, #0288d1 50%, #01579b 100%);
                min-height: 100vh;
                padding: 20px;
            }
            .container {
                max-width: 800px;
                margin: 0 auto;
            }
            .header {
                background: white;
                padding: 15px 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .header-top {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                margin-bottom: 5px;
            }
            .logo {
                display: inline-block;
                width: 40px;
                height: 40px;
                flex-shrink: 0;
            }
            .logo img {
                width: 100%;
                height: 100%;
                object-fit: contain;
            }
            h1 {
                color: #03a9f4;
                margin: 0;
                display: inline-block;
            }
            .nav {
                margin-top: 15px;
            }
            .nav a {
                color: #03a9f4;
                text-decoration: none;
                margin: 0 15px;
                padding: 8px 16px;
                border-radius: 4px;
                transition: background 0.3s;
            }
            .nav a:hover {
                background: #f0f0f0;
            }
            .nav a.active {
                border-bottom: 2px solid #333;
            }
            .config-form {
                background: white;
                padding: 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            }
            .form-group {
                margin-bottom: 25px;
            }
            .form-group label {
                display: block;
                margin-bottom: 8px;
                color: #333;
                font-weight: 500;
            }
            .form-group select {
                width: 100%;
                padding: 10px;
                border: 1px solid #ddd;
                border-radius: 6px;
                font-size: 14px;
                background: white;
            }
            .form-group select:focus {
                outline: none;
                border-color: #03a9f4;
            }
            .form-group small {
                display: block;
                margin-top: 5px;
                color: #666;
                font-size: 12px;
            }
            .btn {
                background: #03a9f4;
                color: white;
                border: none;
                padding: 12px 24px;
                border-radius: 6px;
                cursor: pointer;
                font-size: 16px;
                margin-top: 10px;
            }
            .btn:hover {
                background: #0288d1;
            }
            .btn:disabled {
                background: #ccc;
                cursor: not-allowed;
            }
            .message {
                padding: 12px;
                border-radius: 6px;
                margin-bottom: 20px;
                display: none;
            }
            .message.success {
                background: #4caf50;
                color: white;
            }
            .message.error {
                background: #f44336;
                color: white;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="header-top">
                    <div class="logo"><img src="./icon.png" alt="miniEMS Logo"></div>
                    <h1>miniEMS - Konfiguration</h1>
                </div>
                <div class="nav">
                    <a href="./">Hauptseite</a>
                    <a href="./config" class="active">Konfiguration</a>
                    <a href="./energy-costs">Energiekosten</a>
                    <a href="./logs">Logs</a>
                </div>
            </div>

            <div class="config-form">
                <div id="message" class="message"></div>

                <form id="configForm" onsubmit="saveConfig(event)">
                    <div class="form-group">
                        <label for="haApiToken">Home Assistant API Token (Long-Lived Access Token)</label>
                        <input type="password" id="haApiToken" name="ha_api_token" style="width: 100%; padding: 10px; border: 1px solid #ddd; border-radius: 6px; font-size: 14px;" placeholder="Optional: Long-Lived Access Token">
                        <small>Optional: Erstellen Sie einen Long-Lived Access Token in Home Assistant (Einstellungen → Personen → Long-Lived Access Tokens), um auf die Sensoren zuzugreifen. Falls leer, werden automatische Token verwendet.</small>
                    </div>

                    <div class="form-group">
                        <label for="gridImportEnergySensor">Grid Import Energie Sensor (kWh, kumulativ)</label>
                        <select id="gridImportEnergySensor" name="grid_import_energy_sensor" onchange="autoDetectSensorType('gridImportEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="gridImportEnergySensorDaily" name="grid_import_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Grid-Import-Energie (kWh, kumulativ oder täglich zurückgesetzt)</small>
                    </div>

                    <div class="form-group">
                        <label for="gridExportEnergySensor">Grid Export Energie Sensor (kWh, kumulativ)</label>
                        <select id="gridExportEnergySensor" name="grid_export_energy_sensor" onchange="autoDetectSensorType('gridExportEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="gridExportEnergySensorDaily" name="grid_export_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Grid-Export-Energie (kWh, kumulativ oder täglich zurückgesetzt)</small>
                    </div>

                    <div class="form-group">
                        <label for="pvEnergySensor">PV Energie Sensor (kWh, kumulativ)</label>
                        <select id="pvEnergySensor" name="pv_energy_sensor" onchange="autoDetectSensorType('pvEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="pvEnergySensorDaily" name="pv_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für PV-Energie (kWh, kumulativ)</small>
                    </div>

                    <div class="form-group">
                        <label for="batteryChargeEnergySensor">Batterie Lade-Energie Sensor (kWh, kumulativ)</label>
                        <select id="batteryChargeEnergySensor" name="battery_charge_energy_sensor" onchange="autoDetectSensorType('batteryChargeEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="batteryChargeEnergySensorDaily" name="battery_charge_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Batterie-Lade-Energie (kWh, kumulativ)</small>
                    </div>

                    <div class="form-group">
                        <label for="batteryDischargeEnergySensor">Batterie Entlade-Energie Sensor (kWh, kumulativ)</label>
                        <select id="batteryDischargeEnergySensor" name="battery_discharge_energy_sensor" onchange="autoDetectSensorType('batteryDischargeEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="batteryDischargeEnergySensorDaily" name="battery_discharge_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Batterie-Entlade-Energie (kWh, kumulativ)</small>
                    </div>

                    <div class="form-group">
                        <label for="houseEnergySensor">Haus Energie Sensor (kWh, kumulativ)</label>
                        <select id="houseEnergySensor" name="house_energy_sensor" onchange="autoDetectSensorType('houseEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="houseEnergySensorDaily" name="house_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Haus-Energieverbrauch (kWh, kumulativ)</small>
                    </div>

                    <div class="form-group">
                        <label for="inverterVerlusteEnergySensor">Inverter Verluste Sensor (kWh, kumulativ)</label>
                        <select id="inverterVerlusteEnergySensor" name="inverter_verluste_energy_sensor" onchange="autoDetectSensorType('inverterVerlusteEnergy')">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <div style="margin-top: 8px;">
                            <label style="display: flex; align-items: center; cursor: pointer; font-weight: normal;">
                                <input type="checkbox" id="inverterVerlusteEnergySensorDaily" name="inverter_verluste_energy_sensor_daily" style="margin-right: 8px; width: auto;">
                                <span>Sensor wird täglich zurückgesetzt (z.B. "today" Sensoren)</span>
                            </label>
                            <small style="display: block; margin-top: 4px; color: #666; font-size: 11px;">Wenn aktiviert: Sensor wird um Mitternacht auf 0 zurückgesetzt. Wenn deaktiviert: Sensor ist kumulativ (Werte steigen kontinuierlich).</small>
                        </div>
                        <small>Sensor für Inverter-Verluste (kWh, kumulativ)</small>
                    </div>

                    <div class="form-group">
                        <label for="batterySOCSensor">Battery SOC Sensor</label>
                        <select id="batterySOCSensor" name="battery_soc_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor, der den Füllstand der Batterie angibt</small>
                    </div>

                    <div class="form-group">
                        <label for="electricityPriceSensor">Strompreis Sensor</label>
                        <select id="electricityPriceSensor" name="electricity_price_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor, der den aktuellen Strompreis angibt (z.B. in Cent/kWh oder €/kWh)</small>
                    </div>

                    <div class="form-group">
                        <label for="gridPowerSensor">Grid Power Sensor (W)</label>
                        <select id="gridPowerSensor" name="grid_power_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Power-Sensor für Grid (kann negativ sein für Export, positiv für Import). Wird für präzise Kostenberechnung verwendet.</small>
                    </div>

                    <div class="form-group">
                        <label for="pvPowerSensor">PV Power Sensor (W)</label>
                        <select id="pvPowerSensor" name="pv_power_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Power-Sensor für PV-Produktion (aktuelle PV-Leistung in Watt).</small>
                    </div>

                    <div class="form-group">
                        <label for="loadPowerSensor">Load Power Sensor (W)</label>
                        <select id="loadPowerSensor" name="load_power_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Power-Sensor für Hausverbrauch (aktuelle Verbrauchsleistung in Watt).</small>
                    </div>

                    <div class="form-group">
                        <label for="feedInTariff">Einspeisevergütung (€/kWh)</label>
                        <input type="number" id="feedInTariff" name="feed_in_tariff" step="0.001" min="0" value="0.08">
                        <small>Vergütung für eingespeisten Strom (Standard: 0.08 €/kWh)</small>
                    </div>

                    <div class="form-group">
                        <label for="updateInterval">Update-Intervall für Energie-Sensoren (Sekunden)</label>
                        <input type="number" id="updateInterval" name="update_interval" min="10" value="30">
                        <small>Intervall für das Abfragen der Energie-Sensoren (Standard: 30 Sekunden)</small>
                    </div>

                    <div class="form-group">
                        <label for="costCalculationInterval">Update-Intervall für Kostenberechnung (Sekunden)</label>
                        <input type="number" id="costCalculationInterval" name="cost_calculation_interval" min="5" value="9">
                        <small>Intervall für Power- und Preis-Sensoren für präzise Kostenberechnung (Standard: 9 Sekunden)</small>
                    </div>

                    <button type="submit" class="btn" id="saveBtn">Konfiguration speichern</button>
                </form>
            </div>
        </div>

        <script>
            async function loadSensors() {
                try {
                    // Load energy sensors (kWh, cumulative)
                    const energyResponse = await fetch('./api/sensors/energy');
                    const energyData = await energyResponse.json();
                    const gridImportSelect = document.getElementById('gridImportEnergySensor');
                    const gridExportSelect = document.getElementById('gridExportEnergySensor');
                    const pvSelect = document.getElementById('pvEnergySensor');
                    const batteryChargeSelect = document.getElementById('batteryChargeEnergySensor');
                    const batteryDischargeSelect = document.getElementById('batteryDischargeEnergySensor');
                    const houseSelect = document.getElementById('houseEnergySensor');
                    const inverterVerlusteSelect = document.getElementById('inverterVerlusteEnergySensor');

                    energyData.sensors.forEach(sensor => {
                        const option = document.createElement('option');
                        option.value = sensor.entity_id;
                        option.textContent = `${sensor.name} (${sensor.entity_id})`;

                        gridImportSelect.appendChild(option.cloneNode(true));
                        gridExportSelect.appendChild(option.cloneNode(true));
                        pvSelect.appendChild(option.cloneNode(true));
                        batteryChargeSelect.appendChild(option.cloneNode(true));
                        batteryDischargeSelect.appendChild(option.cloneNode(true));
                        houseSelect.appendChild(option.cloneNode(true));
                        inverterVerlusteSelect.appendChild(option.cloneNode(true));
                    });

                    // Load SOC sensors
                    const socResponse = await fetch('./api/sensors/soc');
                    const socData = await socResponse.json();
                    const socSelect = document.getElementById('batterySOCSensor');

                    socData.sensors.forEach(sensor => {
                        const option = document.createElement('option');
                        option.value = sensor.entity_id;
                        option.textContent = `${sensor.name} (${sensor.entity_id})`;
                        socSelect.appendChild(option);
                    });

                    // Load all sensors for electricity price
                    const allSensorsResponse = await fetch('./api/sensors/all');
                    const allSensorsData = await allSensorsResponse.json();
                    const electricityPriceSelect = document.getElementById('electricityPriceSensor');
                    const gridPowerSelect = document.getElementById('gridPowerSensor');
                    const pvPowerSelect = document.getElementById('pvPowerSensor');
                    const loadPowerSelect = document.getElementById('loadPowerSensor');

                    console.log('Found elements:', {
                        gridPowerSelect: !!gridPowerSelect,
                        pvPowerSelect: !!pvPowerSelect,
                        loadPowerSelect: !!loadPowerSelect,
                        electricityPriceSelect: !!electricityPriceSelect
                    });

                    // Load current config FIRST (before populating dropdowns)
                    const configResponse = await fetch('./api/config');
                    const config = await configResponse.json();
                    console.log('Loaded config:', {
                        pv_power_sensor: config.pv_power_sensor,
                        load_power_sensor: config.load_power_sensor,
                        grid_power_sensor: config.grid_power_sensor
                    });

                    // Load power sensors
                    const powerResponse = await fetch('./api/sensors/power');
                    const powerData = await powerResponse.json();
                    console.log('Loaded power sensors:', powerData.sensors.length, 'sensors');

                    powerData.sensors.forEach(sensor => {
                        // Create separate options for each select to avoid cloning issues
                        const gridOption = document.createElement('option');
                        gridOption.value = sensor.entity_id;
                        gridOption.textContent = `${sensor.name} (${sensor.entity_id})`;
                        gridPowerSelect.appendChild(gridOption);

                        const pvOption = document.createElement('option');
                        pvOption.value = sensor.entity_id;
                        pvOption.textContent = `${sensor.name} (${sensor.entity_id})`;
                        pvPowerSelect.appendChild(pvOption);

                        const loadOption = document.createElement('option');
                        loadOption.value = sensor.entity_id;
                        loadOption.textContent = `${sensor.name} (${sensor.entity_id})`;
                        loadPowerSelect.appendChild(loadOption);
                    });

                    console.log('After loading options - pvPowerSelect options:', Array.from(pvPowerSelect.options).map(o => ({value: o.value, text: o.textContent})));
                    console.log('After loading options - loadPowerSelect options:', Array.from(loadPowerSelect.options).map(o => ({value: o.value, text: o.textContent})));

                    allSensorsData.sensors.forEach(sensor => {
                        const option = document.createElement('option');
                        option.value = sensor.entity_id;
                        option.textContent = `${sensor.name} (${sensor.entity_id})`;
                        electricityPriceSelect.appendChild(option);
                    });

                    // Set API token (don't show full token for security)
                    if (config.ha_api_token) {
                        document.getElementById('haApiToken').value = config.ha_api_token;
                    }

                    if (config.grid_import_energy_sensor) {
                        gridImportSelect.value = config.grid_import_energy_sensor;
                        document.getElementById('gridImportEnergySensorDaily').checked = config.grid_import_energy_sensor_daily || false;
                    }
                    if (config.grid_export_energy_sensor) {
                        gridExportSelect.value = config.grid_export_energy_sensor;
                        document.getElementById('gridExportEnergySensorDaily').checked = config.grid_export_energy_sensor_daily || false;
                    }
                    // Backward compatibility: if old grid_energy_sensor exists, use it as import
                    if (!config.grid_import_energy_sensor && config.grid_energy_sensor) {
                        gridImportSelect.value = config.grid_energy_sensor;
                    }
                    if (config.pv_energy_sensor) {
                        pvSelect.value = config.pv_energy_sensor;
                        document.getElementById('pvEnergySensorDaily').checked = config.pv_energy_sensor_daily || false;
                    }
                    if (config.battery_charge_energy_sensor) {
                        batteryChargeSelect.value = config.battery_charge_energy_sensor;
                        document.getElementById('batteryChargeEnergySensorDaily').checked = config.battery_charge_energy_sensor_daily || false;
                    }
                    if (config.battery_discharge_energy_sensor) {
                        batteryDischargeSelect.value = config.battery_discharge_energy_sensor;
                        document.getElementById('batteryDischargeEnergySensorDaily').checked = config.battery_discharge_energy_sensor_daily || false;
                    }
                    if (config.house_energy_sensor) {
                        houseSelect.value = config.house_energy_sensor;
                        document.getElementById('houseEnergySensorDaily').checked = config.house_energy_sensor_daily || false;
                    }
                    if (config.inverter_verluste_energy_sensor) {
                        inverterVerlusteSelect.value = config.inverter_verluste_energy_sensor;
                        document.getElementById('inverterVerlusteEnergySensorDaily').checked = config.inverter_verluste_energy_sensor_daily || false;
                    }
                    if (config.battery_soc_sensor) {
                        socSelect.value = config.battery_soc_sensor;
                    }
                    if (config.electricity_price_sensor) {
                        electricityPriceSelect.value = config.electricity_price_sensor;
                    }
                    // Set power sensor values AFTER options are loaded
                    if (config.grid_power_sensor && gridPowerSelect) {
                        // Check if option exists, if not, add it
                        const gridOptionExists = Array.from(gridPowerSelect.options).some(opt => opt.value === config.grid_power_sensor);
                        console.log('Grid power option exists:', gridOptionExists, 'for value:', config.grid_power_sensor);
                        if (!gridOptionExists) {
                            const option = document.createElement('option');
                            option.value = config.grid_power_sensor;
                            option.textContent = config.grid_power_sensor;
                            gridPowerSelect.appendChild(option);
                            console.log('Added grid power option:', config.grid_power_sensor);
                        }
                        gridPowerSelect.value = config.grid_power_sensor;
                        console.log('Set grid_power_sensor to:', config.grid_power_sensor, 'Current value:', gridPowerSelect.value);
                    } else {
                        console.log('Grid power select not found or no value:', {gridPowerSelect: !!gridPowerSelect, value: config.grid_power_sensor});
                    }

                    // Set power sensor values AFTER all options are loaded
                    // Use setTimeout to ensure DOM is fully updated
                    setTimeout(() => {
                        if (config.pv_power_sensor && pvPowerSelect) {
                            // Check if option exists, if not, add it
                            const pvOptionExists = Array.from(pvPowerSelect.options).some(opt => opt.value === config.pv_power_sensor);
                            console.log('PV power option exists:', pvOptionExists, 'for value:', config.pv_power_sensor);
                            console.log('Available PV options:', Array.from(pvPowerSelect.options).map(o => ({value: o.value, text: o.textContent})));
                            if (!pvOptionExists) {
                                const option = document.createElement('option');
                                option.value = config.pv_power_sensor;
                                option.textContent = config.pv_power_sensor;
                                pvPowerSelect.appendChild(option);
                                console.log('Added PV power option:', config.pv_power_sensor);
                            }
                            // Force set the value
                            pvPowerSelect.value = config.pv_power_sensor;
                            // Verify it was set
                            if (pvPowerSelect.value !== config.pv_power_sensor) {
                                console.error('Failed to set pv_power_sensor! Expected:', config.pv_power_sensor, 'Got:', pvPowerSelect.value);
                                // Try setting by selectedIndex
                                const optionIndex = Array.from(pvPowerSelect.options).findIndex(opt => opt.value === config.pv_power_sensor);
                                if (optionIndex >= 0) {
                                    pvPowerSelect.selectedIndex = optionIndex;
                                    console.log('Set pv_power_sensor by index:', optionIndex);
                                }
                            } else {
                                console.log('Successfully set pv_power_sensor to:', config.pv_power_sensor, 'Selected index:', pvPowerSelect.selectedIndex);
                            }
                        } else {
                            console.log('PV power select not found or no value:', {pvPowerSelect: !!pvPowerSelect, value: config.pv_power_sensor});
                        }

                        if (config.load_power_sensor && loadPowerSelect) {
                            // Check if option exists, if not, add it
                            const loadOptionExists = Array.from(loadPowerSelect.options).some(opt => opt.value === config.load_power_sensor);
                            console.log('Load power option exists:', loadOptionExists, 'for value:', config.load_power_sensor);
                            console.log('Available Load options:', Array.from(loadPowerSelect.options).map(o => ({value: o.value, text: o.textContent})));
                            if (!loadOptionExists) {
                                const option = document.createElement('option');
                                option.value = config.load_power_sensor;
                                option.textContent = config.load_power_sensor;
                                loadPowerSelect.appendChild(option);
                                console.log('Added Load power option:', config.load_power_sensor);
                            }
                            // Force set the value
                            loadPowerSelect.value = config.load_power_sensor;
                            // Verify it was set
                            if (loadPowerSelect.value !== config.load_power_sensor) {
                                console.error('Failed to set load_power_sensor! Expected:', config.load_power_sensor, 'Got:', loadPowerSelect.value);
                                // Try setting by selectedIndex
                                const optionIndex = Array.from(loadPowerSelect.options).findIndex(opt => opt.value === config.load_power_sensor);
                                if (optionIndex >= 0) {
                                    loadPowerSelect.selectedIndex = optionIndex;
                                    console.log('Set load_power_sensor by index:', optionIndex);
                                }
                            } else {
                                console.log('Successfully set load_power_sensor to:', config.load_power_sensor, 'Selected index:', loadPowerSelect.selectedIndex);
                            }
                        } else {
                            console.log('Load power select not found or no value:', {loadPowerSelect: !!loadPowerSelect, value: config.load_power_sensor});
                        }
                    }, 100);
                    if (config.feed_in_tariff !== undefined) {
                        const feedInTariffInput = document.getElementById('feedInTariff');
                        if (feedInTariffInput) {
                            feedInTariffInput.value = config.feed_in_tariff;
                        }
                    }
                    if (config.update_interval !== undefined) {
                        const updateIntervalInput = document.getElementById('updateInterval');
                        if (updateIntervalInput) {
                            updateIntervalInput.value = config.update_interval;
                        }
                    }
                    if (config.cost_calculation_interval !== undefined) {
                        const costCalculationIntervalInput = document.getElementById('costCalculationInterval');
                        if (costCalculationIntervalInput) {
                            costCalculationIntervalInput.value = config.cost_calculation_interval;
                        }
                    }

                    // Auto-detect sensor types based on names (if not already set)
                    autoDetectSensorType('gridImportEnergy');
                    autoDetectSensorType('gridExportEnergy');
                    autoDetectSensorType('pvEnergy');
                    autoDetectSensorType('batteryChargeEnergy');
                    autoDetectSensorType('batteryDischargeEnergy');
                    autoDetectSensorType('houseEnergy');
                    autoDetectSensorType('inverterVerlusteEnergy');
                } catch (error) {
                    console.error('Error loading sensors:', error);
                    showMessage('Fehler beim Laden der Sensoren', 'error');
                }
            }

            function autoDetectSensorType(sensorPrefix) {
                const selectId = sensorPrefix + 'Sensor';
                const checkboxId = sensorPrefix + 'SensorDaily';
                const select = document.getElementById(selectId);
                const checkbox = document.getElementById(checkboxId);

                if (!select || !checkbox) return;

                const sensorValue = select.value;
                if (sensorValue && !checkbox.checked) {
                    // Auto-detect: if "today" in sensor name, it's likely a daily sensor
                    if (sensorValue.toLowerCase().includes('today')) {
                        checkbox.checked = true;
                    }
                }
            }

            async function saveConfig(event) {
                event.preventDefault();
                const btn = document.getElementById('saveBtn');
                btn.disabled = true;
                btn.textContent = 'Speichere...';

                // Build schedule JSON if schedule mode
                let chargeSchedule = '';
                let scheduleConfig = '';
                if (document.getElementById('batteryStrategyType') && document.getElementById('batteryStrategyType').value === 'schedule') {
                    const slots = Array.from(document.querySelectorAll('#timeSlotsContainer > div'));
                    const timeSlots = [];

                    for (const slot of slots) {
                        const start = slot.querySelector('.slotStart').value;
                        const end = slot.querySelector('.slotEnd').value;
                        const price = parseFloat(slot.querySelector('.slotPrice').value);
                        const days = Array.from(slot.querySelectorAll('.slotDay:checked')).map(cb => parseInt(cb.value));

                        if (start && end && !isNaN(price)) {
                            timeSlots.push({
                                start: start,
                                end: end,
                                price: price,
                                days: days
                            });
                        }
                    }

                    scheduleConfig = JSON.stringify({time_slots: timeSlots});

                    // Keep backward compatibility with old charge_schedule format
                    if (timeSlots.length > 0) {
                        const firstSlot = timeSlots[0];
                        chargeSchedule = JSON.stringify({
                            start: firstSlot.start,
                            end: firstSlot.end,
                            days: firstSlot.days
                        });
                    }
                }

                const formData = {
                    ha_api_token: document.getElementById('haApiToken').value,
                    grid_import_energy_sensor: document.getElementById('gridImportEnergySensor').value,
                    grid_import_energy_sensor_daily: document.getElementById('gridImportEnergySensorDaily').checked,
                    grid_export_energy_sensor: document.getElementById('gridExportEnergySensor').value,
                    grid_export_energy_sensor_daily: document.getElementById('gridExportEnergySensorDaily').checked,
                    pv_energy_sensor: document.getElementById('pvEnergySensor').value,
                    pv_energy_sensor_daily: document.getElementById('pvEnergySensorDaily').checked,
                    battery_charge_energy_sensor: document.getElementById('batteryChargeEnergySensor').value,
                    battery_charge_energy_sensor_daily: document.getElementById('batteryChargeEnergySensorDaily').checked,
                    battery_discharge_energy_sensor: document.getElementById('batteryDischargeEnergySensor').value,
                    battery_discharge_energy_sensor_daily: document.getElementById('batteryDischargeEnergySensorDaily').checked,
                    house_energy_sensor: document.getElementById('houseEnergySensor').value,
                    house_energy_sensor_daily: document.getElementById('houseEnergySensorDaily').checked,
                    inverter_verluste_energy_sensor: document.getElementById('inverterVerlusteEnergySensor').value,
                    inverter_verluste_energy_sensor_daily: document.getElementById('inverterVerlusteEnergySensorDaily').checked,
                    battery_soc_sensor: document.getElementById('batterySOCSensor').value,
                    electricity_price_sensor: document.getElementById('electricityPriceSensor').value,
                    grid_power_sensor: document.getElementById('gridPowerSensor').value,
                    pv_power_sensor: document.getElementById('pvPowerSensor') ? document.getElementById('pvPowerSensor').value : '',
                    load_power_sensor: document.getElementById('loadPowerSensor') ? document.getElementById('loadPowerSensor').value : '',
                    feed_in_tariff: parseFloat(document.getElementById('feedInTariff').value) || 0.08,
                    battery_strategy_type: document.getElementById('batteryStrategyType') ? document.getElementById('batteryStrategyType').value : 'threshold',
                    price_threshold: parseFloat(document.getElementById('priceThreshold') ? document.getElementById('priceThreshold').value : '0.20'),
                    charge_schedule: chargeSchedule,
                    schedule_config: scheduleConfig,
                    update_interval: parseInt(document.getElementById('updateInterval') ? document.getElementById('updateInterval').value : '30'),
                    cost_calculation_interval: parseInt(document.getElementById('costCalculationInterval') ? document.getElementById('costCalculationInterval').value : '9'),
                    data_retention_days: parseInt(document.getElementById('dataRetentionDays') ? document.getElementById('dataRetentionDays').value : '365')
                };

                try {
                    const response = await fetch('./api/config', {
                        method: 'POST',
                        headers: {
                            'Content-Type': 'application/json'
                        },
                        body: JSON.stringify(formData)
                    });

                    const result = await response.json();

                    if (response.ok) {
                        showMessage('Konfiguration erfolgreich gespeichert!', 'success');
                        setTimeout(() => {
                            window.location.href = './';
                        }, 1500);
                    } else {
                        showMessage('Fehler beim Speichern: ' + result.message, 'error');
                    }
                } catch (error) {
                    showMessage('Fehler beim Speichern: ' + error.message, 'error');
                } finally {
                    btn.disabled = false;
                    btn.textContent = 'Konfiguration speichern';
                }
            }

            function showMessage(text, type) {
                const messageDiv = document.getElementById('message');
                messageDiv.textContent = text;
                messageDiv.className = 'message ' + type;
                messageDiv.style.display = 'block';

                setTimeout(() => {
                    messageDiv.style.display = 'none';
                }, 3000);
            }

            // Load sensors on page load
            loadSensors();
        </script>
    </body>
    </html>
    """
    return html_content


@app.get("/api/logs")
async def get_logs(lines: int = 100):
    """Get application logs"""
    try:
        import subprocess
        # Try to read logs from various sources
        log_sources = [
            LOG_FILE_PATH,
            "/var/log/miniems.log",
            "/tmp/miniems.log"
        ]

        logs = []
        for log_file in log_sources:
            if os.path.exists(log_file):
                try:
                    with open(log_file, "r", encoding="utf-8", errors="ignore") as f:
                        all_lines = f.readlines()
                        logs = all_lines[-lines:] if len(all_lines) > lines else all_lines
                        break
                except Exception:
                    continue

        # If no log file found, try to get logs from Home Assistant supervisor
        if not logs:
            try:
                # Try to get logs from supervisor
                result = subprocess.run(
                    ["bashio", "log", "miniems"],
                    capture_output=True,
                    text=True,
                    timeout=5
                )
                if result.returncode == 0 and result.stdout:
                    all_lines = result.stdout.strip().split('\n')
                    logs = all_lines[-lines:] if len(all_lines) > lines else all_lines
            except Exception:
                pass

        # If still no logs, try to get from stdout/stderr via subprocess
        if not logs:
            try:
                # Try to read from journalctl or docker logs
                result = subprocess.run(
                    ["tail", "-n", str(lines), "/proc/self/fd/1"],
                    capture_output=True,
                    text=True,
                    timeout=2
                )
                if result.returncode == 0:
                    logs = result.stdout.splitlines()
            except Exception:
                pass

        # If still no logs, return a message
        if not logs:
            return {
                "status": "ok",
                "lines": 0,
                "logs": [],
                "message": "Keine Logs verfügbar. Logs werden beim Start des Add-ons erstellt."
            }

        return {
            "status": "ok",
            "lines": len(logs),
            "logs": logs,
            "message": None
        }
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"status": "error", "message": str(e)}
        )


@app.get("/logs", response_class=HTMLResponse)
async def logs_page():
    """Logs display page"""
    html_content = """
    <!DOCTYPE html>
    <html lang="de">
    <head>
        <title>miniEMS - Logs</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            * {
                margin: 0;
                padding: 0;
                box-sizing: border-box;
            }
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                background: linear-gradient(135deg, #03a9f4 0%, #0288d1 50%, #01579b 100%);
                min-height: 100vh;
                padding: 20px;
            }
            .container {
                max-width: 1400px;
                margin: 0 auto;
            }
            .header {
                background: white;
                padding: 15px 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .header-top {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                margin-bottom: 5px;
            }
            .logo {
                display: inline-block;
                width: 40px;
                height: 40px;
                flex-shrink: 0;
            }
            .logo img {
                width: 100%;
                height: 100%;
                object-fit: contain;
            }
            h1 {
                color: #03a9f4;
                margin: 0;
                display: inline-block;
            }
            .nav {
                margin-top: 15px;
            }
            .nav a {
                color: #03a9f4;
                text-decoration: none;
                margin: 0 15px;
                padding: 8px 16px;
                border-radius: 4px;
                transition: background 0.3s;
            }
            .nav a:hover {
                background: #f0f0f0;
            }
            .nav a.active {
                border-bottom: 2px solid #333;
            }
            .log-container {
                background: white;
                padding: 25px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            }
            .log-controls {
                display: flex;
                gap: 10px;
                margin-bottom: 15px;
                align-items: center;
            }
            .log-controls select,
            .log-controls button {
                padding: 8px 16px;
                border: 1px solid #ddd;
                border-radius: 4px;
                font-size: 14px;
                cursor: pointer;
            }
            .log-controls button {
                background: #03a9f4;
                color: white;
                border: none;
                transition: background 0.3s;
            }
            .log-controls button:hover {
                background: #0288d1;
            }
            .log-content {
                background: #1e1e1e;
                color: #d4d4d4;
                padding: 20px;
                border-radius: 8px;
                font-family: 'Courier New', monospace;
                font-size: 13px;
                line-height: 1.6;
                max-height: 70vh;
                overflow-y: auto;
                white-space: pre-wrap;
                word-wrap: break-word;
            }
            .log-line {
                margin-bottom: 2px;
            }
            .log-line.error {
                color: #f48771;
            }
            .log-line.warning {
                color: #cca700;
            }
            .log-line.info {
                color: #4ec9b0;
            }
        </style>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="header-top">
                    <div class="logo"><img src="./icon.png" alt="miniEMS Logo"></div>
                    <h1>miniEMS - Logs</h1>
                </div>
                <div class="nav">
                    <a href="./">Hauptseite</a>
                    <a href="./config">Konfiguration</a>
                    <a href="./energy-costs">Energiekosten</a>
                    <a href="./logs" class="active">Logs</a>
                </div>
            </div>

            <div class="log-container">
                <div class="log-controls">
                    <select id="linesSelect">
                        <option value="50">Letzte 50 Zeilen</option>
                        <option value="100" selected>Letzte 100 Zeilen</option>
                        <option value="200">Letzte 200 Zeilen</option>
                        <option value="500">Letzte 500 Zeilen</option>
                    </select>
                    <button onclick="loadLogs()">Aktualisieren</button>
                    <button onclick="autoRefresh()" id="autoRefreshBtn">Auto-Refresh: AUS</button>
                </div>
                <div class="log-content" id="logContent">
                    Lade Logs...
                </div>
            </div>
        </div>

        <script>
            let autoRefreshInterval = null;

            async function loadLogs() {
                const lines = document.getElementById('linesSelect').value;
                const logContent = document.getElementById('logContent');

                try {
                    logContent.textContent = 'Lade Logs...';
                    const response = await fetch(`./api/logs?lines=${lines}`);
                    const data = await response.json();

                    if (data.status === 'ok') {
                        if (data.message) {
                            logContent.textContent = data.message;
                        } else if (data.logs && data.logs.length > 0) {
                            logContent.innerHTML = data.logs.map(line => {
                                let className = '';
                                if (line.includes('ERROR') || line.includes('Error') || line.includes('error')) {
                                    className = 'error';
                                } else if (line.includes('WARNING') || line.includes('Warning') || line.includes('warning')) {
                                    className = 'warning';
                                } else if (line.includes('INFO') || line.includes('Info') || line.includes('info')) {
                                    className = 'info';
                                }
                                return `<div class="log-line ${className}">${escapeHtml(line)}</div>`;
                            }).join('');
                            // Scroll to bottom
                            logContent.scrollTop = logContent.scrollHeight;
                        } else {
                            logContent.textContent = 'Keine Logs verfügbar. Logs werden beim Start des Add-ons erstellt.';
                        }
                    } else {
                        logContent.textContent = 'Fehler beim Laden der Logs: ' + (data.message || 'Unbekannter Fehler');
                    }
                } catch (error) {
                    logContent.textContent = 'Fehler beim Laden der Logs: ' + error.message;
                }
            }

            function escapeHtml(text) {
                const div = document.createElement('div');
                div.textContent = text;
                return div.innerHTML;
            }

            function autoRefresh() {
                const btn = document.getElementById('autoRefreshBtn');
                if (autoRefreshInterval) {
                    clearInterval(autoRefreshInterval);
                    autoRefreshInterval = null;
                    btn.textContent = 'Auto-Refresh: AUS';
                } else {
                    autoRefreshInterval = setInterval(loadLogs, 5000);
                    btn.textContent = 'Auto-Refresh: EIN (5s)';
                }
            }

            // Load logs on page load
            loadLogs();
        </script>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)


@app.get("/energy-costs", response_class=HTMLResponse)
async def energy_costs_page():
    """Energy costs page - simplified without graphs and calculations"""
    html_content = """
    <!DOCTYPE html>
    <html lang="de">
    <head>
        <title>miniEMS - Energiekosten</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <style>
            * { margin: 0; padding: 0; box-sizing: border-box; }
            body {
                font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
                background: linear-gradient(135deg, #03a9f4 0%, #0288d1 50%, #01579b 100%);
                min-height: 100vh;
                padding: 20px;
            }
            .container { max-width: 1400px; margin: 0 auto; }
            .header {
                background: white;
                padding: 15px 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .header-top {
                display: flex;
                align-items: center;
                justify-content: center;
                gap: 10px;
                margin-bottom: 5px;
            }
            .logo { display: inline-block; width: 40px; height: 40px; flex-shrink: 0; }
            .logo img { width: 100%; height: 100%; object-fit: contain; }
            h1 { color: #03a9f4; margin: 0; display: inline-block; }
            .nav { margin-top: 15px; }
            .nav a {
                color: #03a9f4;
                text-decoration: none;
                margin: 0 15px;
                padding: 8px 16px;
                border-radius: 4px;
                transition: background 0.3s;
            }
            .nav a:hover { background: #f0f0f0; }
            .nav a.active { border-bottom: 2px solid #333; }
            .content {
                background: white;
                padding: 25px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
            }
            .info-text {
                color: #666;
                margin: 40px 0;
                text-align: center;
                font-size: 16px;
                line-height: 1.6;
            }
            .costs-grid {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
                gap: 20px;
                margin-bottom: 30px;
            }
            .cost-card {
                background: #f5f5f5;
                padding: 20px;
                border-radius: 8px;
                border-left: 4px solid #03a9f4;
            }
            .cost-card h3 {
                color: #666;
                font-size: 14px;
                text-transform: uppercase;
                margin-bottom: 10px;
            }
            .cost-value {
                font-size: 32px;
                font-weight: bold;
                color: #03a9f4;
                margin-bottom: 10px;
            }
            .cost-details {
                font-size: 12px;
                color: #666;
                line-height: 1.8;
            }
            .chart-container {
                background: white;
                padding: 25px;
                border-radius: 12px;
                box-shadow: 0 2px 4px rgba(0,0,0,0.1);
                margin-top: 30px;
            }
            .chart-container h3 {
                color: #333;
                margin-bottom: 20px;
                font-size: 18px;
            }
            .chart-wrapper {
                position: relative;
                height: 400px;
                width: 100%;
            }
            .chart-controls {
                margin-bottom: 15px;
                display: flex;
                gap: 10px;
                align-items: center;
            }
            .chart-controls select {
                padding: 8px 12px;
                border: 1px solid #ddd;
                border-radius: 4px;
                font-size: 14px;
                cursor: pointer;
            }
        </style>
        <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.0/dist/chart.umd.min.js"></script>
    </head>
    <body>
        <div class="container">
            <div class="header">
                <div class="header-top">
                    <div class="logo"><img src="./icon.png" alt="miniEMS Logo"></div>
                    <h1>miniEMS - Energiekosten</h1>
                </div>
                <div class="nav">
                    <a href="./">Hauptseite</a>
                    <a href="./config">Konfiguration</a>
                    <a href="./energy-costs" class="active">Energiekosten</a>
                    <a href="./logs">Logs</a>
                </div>
            </div>

            <div class="content">
                <div id="costsContainer">
                    <div class="costs-grid">
                        <div class="cost-card">
                            <h3>Tageskosten</h3>
                            <div class="cost-value" id="dailyCost">-</div>
                            <div class="cost-details">
                                <div>Import: <span id="dailyImport">-</span> €</div>
                                <div>Export: <span id="dailyExport">-</span> €</div>
                                <div>Netto: <span id="dailyNet">-</span> €</div>
                            </div>
                        </div>
                        <div class="cost-card">
                            <h3>Monatskosten</h3>
                            <div class="cost-value" id="monthlyCost">-</div>
                            <div class="cost-details">
                                <div>Import: <span id="monthlyImport">-</span> €</div>
                                <div>Export: <span id="monthlyExport">-</span> €</div>
                                <div>Netto: <span id="monthlyNet">-</span> €</div>
                            </div>
                        </div>
                        <div class="cost-card">
                            <h3>Gesamtkosten</h3>
                            <div class="cost-value" id="totalCost">-</div>
                            <div class="cost-details">
                                <div>Import: <span id="totalImport">-</span> €</div>
                                <div>Export: <span id="totalExport">-</span> €</div>
                                <div>Netto: <span id="totalNet">-</span> €</div>
                            </div>
                        </div>
                    </div>
                </div>

                <div class="chart-container">
                    <h3>Kostenverlauf</h3>
                    <div class="chart-controls" style="display: flex; gap: 15px; align-items: center; margin-bottom: 15px; flex-wrap: wrap;">
                        <div style="display: flex; gap: 10px; align-items: center;">
                            <label for="viewMode">Ansicht:</label>
                            <select id="viewMode" onchange="switchViewMode()" style="padding: 5px 10px; border-radius: 4px; border: 1px solid #ddd;">
                                <option value="today" selected>Heute (stündlich)</option>
                                <option value="days">Tage</option>
                            </select>
                        </div>
                        <div id="daysControl" style="display: flex; gap: 10px; align-items: center;">
                            <label for="daysSelect">Zeitraum:</label>
                            <select id="daysSelect" onchange="loadDailyCostsChart()" style="padding: 5px 10px; border-radius: 4px; border: 1px solid #ddd;">
                                <option value="7">Letzte 7 Tage</option>
                                <option value="30" selected>Letzte 30 Tage</option>
                                <option value="90">Letzte 90 Tage</option>
                            </select>
                        </div>
                        <button onclick="refreshChart()" style="padding: 8px 16px; background-color: #03a9f4; color: white; border: none; border-radius: 4px; cursor: pointer; font-size: 14px;">
                            🔄 Aktualisieren
                        </button>
                    </div>
                    <div class="chart-wrapper">
                        <canvas id="dailyCostsChart"></canvas>
                    </div>
                </div>
            </div>
        </div>

        <script>
            let dailyCostsChart = null;
            async function loadCosts() {
                try {
                    const response = await fetch('./api/energy-costs/current');
                    const data = await response.json();

                    if (data.daily) {
                        document.getElementById('dailyCost').textContent = data.daily.total_net_cost_eur.toFixed(2) + ' €';
                        document.getElementById('dailyImport').textContent = data.daily.total_cost_import_eur.toFixed(2);
                        document.getElementById('dailyExport').textContent = data.daily.total_revenue_export_eur.toFixed(2);
                        document.getElementById('dailyNet').textContent = data.daily.total_net_cost_eur.toFixed(2);
                    }

                    if (data.monthly) {
                        document.getElementById('monthlyCost').textContent = data.monthly.total_net_cost_eur.toFixed(2) + ' €';
                        document.getElementById('monthlyImport').textContent = data.monthly.total_cost_import_eur.toFixed(2);
                        document.getElementById('monthlyExport').textContent = data.monthly.total_revenue_export_eur.toFixed(2);
                        document.getElementById('monthlyNet').textContent = data.monthly.total_net_cost_eur.toFixed(2);
                    }

                    if (data.total) {
                        document.getElementById('totalCost').textContent = data.total.total_net_cost_eur.toFixed(2) + ' €';
                        document.getElementById('totalImport').textContent = data.total.total_cost_import_eur.toFixed(2);
                        document.getElementById('totalExport').textContent = data.total.total_revenue_export_eur.toFixed(2);
                        document.getElementById('totalNet').textContent = data.total.total_net_cost_eur.toFixed(2);
                    }
                } catch (error) {
                    console.error('Error loading costs:', error);
                }
            }

            let currentViewMode = 'today'; // 'today' or 'days'

            function switchViewMode() {
                const viewModeSelect = document.getElementById('viewMode');
                currentViewMode = viewModeSelect.value;
                const daysControl = document.getElementById('daysControl');

                if (currentViewMode === 'today') {
                    daysControl.style.display = 'none';
                } else {
                    daysControl.style.display = 'flex';
                }

                loadChart();
            }

            function refreshChart() {
                loadChart();
            }

            async function loadChart() {
                if (currentViewMode === 'today') {
                    await loadHourlyCostsChart();
                } else {
                    await loadDailyCostsChart();
                }
            }

            async function loadHourlyCostsChart() {
                try {
                    const response = await fetch(`./api/energy-costs/hourly-today`);
                    const result = await response.json();

                    if (!result.data || result.data.length === 0) {
                        console.log('No hourly data available for chart');
                        return;
                    }

                    // Format timestamps for display (HH:MM)
                    const labels = result.data.map(item => {
                        const date = new Date(item.timestamp);
                        return date.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
                    });

                    const gridCosts = result.data.map(item => item.grid_cost_eur || 0);
                    const houseCosts = result.data.map(item => item.house_cost_eur !== null ? item.house_cost_eur : null);
                    const houseCostsWithPV = result.data.map(item => item.house_cost_with_pv_eur !== null ? item.house_cost_with_pv_eur : null);

                    const ctx = document.getElementById('dailyCostsChart').getContext('2d');

                    // Destroy existing chart if it exists
                    if (dailyCostsChart) {
                        dailyCostsChart.destroy();
                    }

                    // Create datasets - always show all three if data is available
                    const datasets = [
                        {
                            label: 'Grid-Kosten (tatsächlich)',
                            data: gridCosts,
                            borderColor: '#03a9f4',
                            backgroundColor: 'rgba(3, 169, 244, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 2,
                            pointHoverRadius: 4
                        }
                    ];

                    // Add house costs datasets if any data is available
                    if (houseCosts.some(cost => cost !== null && cost !== 0)) {
                        datasets.push({
                            label: 'Haus-Kosten',
                            data: houseCosts,
                            borderColor: '#f44336',
                            backgroundColor: 'rgba(244, 67, 54, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 2,
                            pointHoverRadius: 4
                        });
                    }

                    if (houseCostsWithPV.some(cost => cost !== null && cost !== 0)) {
                        datasets.push({
                            label: 'Haus-Kosten mit PV',
                            data: houseCostsWithPV,
                            borderColor: '#4caf50',
                            backgroundColor: 'rgba(76, 175, 80, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 2,
                            pointHoverRadius: 4
                        });
                    }

                    dailyCostsChart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: labels,
                            datasets: datasets
                        },
                        options: {
                            responsive: true,
                            maintainAspectRatio: false,
                            plugins: {
                                legend: {
                                    display: true,
                                    position: 'top'
                                },
                                tooltip: {
                                    mode: 'index',
                                    intersect: false,
                                    callbacks: {
                                        label: function(context) {
                                            let label = context.dataset.label || '';
                                            if (label) {
                                                label += ': ';
                                            }
                                            if (context.parsed.y !== null) {
                                                label += context.parsed.y.toFixed(2) + ' €';
                                            } else {
                                                label += 'N/A';
                                            }
                                            return label;
                                        }
                                    }
                                }
                            },
                            scales: {
                                y: {
                                    beginAtZero: true,
                                    title: {
                                        display: true,
                                        text: 'Kosten (€)'
                                    },
                                    ticks: {
                                        callback: function(value) {
                                            return value.toFixed(2) + ' €';
                                        }
                                    }
                                },
                                x: {
                                    title: {
                                        display: true,
                                        text: 'Uhrzeit'
                                    }
                                }
                            }
                        }
                    });
                } catch (error) {
                    console.error('Error loading hourly costs chart:', error);
                }
            }

            async function loadDailyCostsChart() {
                try {
                    const daysSelect = document.getElementById('daysSelect');
                    const days = parseInt(daysSelect.value) || 30;

                    const response = await fetch(`./api/energy-costs/daily-history?days=${days}`);
                    const result = await response.json();

                    if (!result.data || result.data.length === 0) {
                        console.log('No data available for chart');
                        return;
                    }

                    const dates = result.data.map(item => item.date);
                    const gridCosts = result.data.map(item => item.grid_cost_eur || 0);
                    const houseCosts = result.data.map(item => item.house_cost_eur !== null ? item.house_cost_eur : null);
                    const houseCostsWithPV = result.data.map(item => item.house_cost_with_pv_eur !== null ? item.house_cost_with_pv_eur : null);

                    const ctx = document.getElementById('dailyCostsChart').getContext('2d');

                    // Destroy existing chart if it exists
                    if (dailyCostsChart) {
                        dailyCostsChart.destroy();
                    }

                    // Create datasets - always show all three if data is available
                    const datasets = [
                        {
                            label: 'Grid-Kosten (tatsächlich)',
                            data: gridCosts,
                            borderColor: '#03a9f4',
                            backgroundColor: 'rgba(3, 169, 244, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 3,
                            pointHoverRadius: 5
                        }
                    ];

                    // Add house costs datasets if any data is available
                    if (houseCosts.some(cost => cost !== null && cost !== 0)) {
                        datasets.push({
                            label: 'Haus-Kosten',
                            data: houseCosts,
                            borderColor: '#f44336',
                            backgroundColor: 'rgba(244, 67, 54, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 3,
                            pointHoverRadius: 5
                        });
                    }

                    if (houseCostsWithPV.some(cost => cost !== null && cost !== 0)) {
                        datasets.push({
                            label: 'Haus-Kosten mit PV',
                            data: houseCostsWithPV,
                            borderColor: '#4caf50',
                            backgroundColor: 'rgba(76, 175, 80, 0.1)',
                            tension: 0.4,
                            fill: false,
                            pointRadius: 3,
                            pointHoverRadius: 5
                        });
                    }

                    dailyCostsChart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: dates,
                            datasets: datasets
                        },
                        options: {
                            responsive: true,
                            maintainAspectRatio: false,
                            plugins: {
                                legend: {
                                    display: true,
                                    position: 'top'
                                },
                                tooltip: {
                                    mode: 'index',
                                    intersect: false,
                                    callbacks: {
                                        label: function(context) {
                                            let label = context.dataset.label || '';
                                            if (label) {
                                                label += ': ';
                                            }
                                            if (context.parsed.y !== null) {
                                                label += context.parsed.y.toFixed(2) + ' €';
                                            } else {
                                                label += 'N/A';
                                            }
                                            return label;
                                        }
                                    }
                                }
                            },
                            scales: {
                                y: {
                                    beginAtZero: true,
                                    title: {
                                        display: true,
                                        text: 'Kosten (€)'
                                    },
                                    ticks: {
                                        callback: function(value) {
                                            return value.toFixed(2) + ' €';
                                        }
                                    }
                                },
                                x: {
                                    title: {
                                        display: true,
                                        text: 'Datum'
                                    }
                                }
                            }
                        }
                    });
                } catch (error) {
                    console.error('Error loading daily costs chart:', error);
                }
            }

            // Load costs on page load and refresh every 60 seconds
            loadCosts();
            loadChart();
            setInterval(loadCosts, 60000);
            // Refresh chart every 30 seconds
            setInterval(loadChart, 30000);
        </script>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)


# /api/energy-flow/daily endpoint removed - energy flow diagrams are no longer used


@app.get("/api/energy-costs/current")
async def get_current_costs():
    """Get current costs (daily, monthly, total)"""
    try:
        from cost_calculation import get_daily_costs, get_monthly_costs, get_total_costs
        import datetime

        now = datetime.datetime.now()
        today = now.strftime("%Y-%m-%d")

        daily = get_daily_costs(today)
        monthly = get_monthly_costs(now.year, now.month)
        total = get_total_costs()

        return {
            "daily": daily,
            "monthly": monthly,
            "total": total
        }
    except Exception as e:
        print(f"Error getting current costs: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/history")
async def get_cost_history(start_date: str = None, end_date: str = None):
    """Get cost history for date range"""
    try:
        from cost_calculation import calculate_accumulated_costs
        import datetime

        if not start_date or not end_date:
            # Default to today
            now = datetime.datetime.now()
            start_date = now.strftime("%Y-%m-%d")
            end_date = now.strftime("%Y-%m-%d")

        result = calculate_accumulated_costs(start_date, end_date)
        return result
    except Exception as e:
        print(f"Error getting cost history: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/daily-history")
async def get_daily_cost_history(days: int = 30):
    """Get daily costs history for the last N days"""
    try:
        from cost_calculation import get_daily_costs_history

        if days < 1 or days > 365:
            days = 30

        result = get_daily_costs_history(days)
        return {
            "days": days,
            "data": result
        }
    except Exception as e:
        print(f"Error getting daily cost history: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/hourly-today")
async def get_hourly_costs_today():
    """Get hourly cumulative costs for today"""
    try:
        from cost_calculation import get_hourly_costs_today

        result = get_hourly_costs_today()
        return {
            "data": result
        }
    except Exception as e:
        print(f"Error getting hourly costs for today: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/breakdown")
async def get_cost_breakdown(date: str = None):
    """Get detailed cost breakdown for a specific day"""
    try:
        from cost_calculation import get_daily_costs
        import datetime

        if not date:
            date = datetime.datetime.now().strftime("%Y-%m-%d")

        result = get_daily_costs(date)
        return result
    except Exception as e:
        print(f"Error getting cost breakdown: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/current")
async def get_current_costs():
    """Get current costs (daily, monthly, total)"""
    try:
        from cost_calculation import get_daily_costs, get_monthly_costs, get_total_costs
        import datetime

        now = datetime.datetime.now()
        today = now.strftime("%Y-%m-%d")

        daily = get_daily_costs(today)
        monthly = get_monthly_costs(now.year, now.month)
        total = get_total_costs()

        return {
            "daily": daily,
            "monthly": monthly,
            "total": total
        }
    except Exception as e:
        print(f"Error getting current costs: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/history")
async def get_cost_history(start_date: str = None, end_date: str = None):
    """Get cost history for date range"""
    try:
        from cost_calculation import calculate_accumulated_costs
        import datetime

        if not start_date or not end_date:
            # Default to today
            now = datetime.datetime.now()
            start_date = now.strftime("%Y-%m-%d")
            end_date = now.strftime("%Y-%m-%d")

        result = calculate_accumulated_costs(start_date, end_date)
        return result
    except Exception as e:
        print(f"Error getting cost history: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/energy-costs/breakdown")
async def get_cost_breakdown(date: str = None):
    """Get detailed cost breakdown for a specific day"""
    try:
        from cost_calculation import get_daily_costs
        import datetime

        if not date:
            date = datetime.datetime.now().strftime("%Y-%m-%d")

        result = get_daily_costs(date)
        return result
    except Exception as e:
        print(f"Error getting cost breakdown: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={"error": str(e)}
        )


@app.get("/api/health")
async def health():
    """Health check endpoint"""
    return {"status": "ok", "service": "miniEMS"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)

