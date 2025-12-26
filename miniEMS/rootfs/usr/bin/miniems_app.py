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
from database import init_database, save_energy_reading, calculate_daily_energy_flow, cleanup_old_data
from ha_integration import (
    get_sensor_value, get_sensors_from_ha,
    update_ha_sensor, update_all_cost_sensors, generate_sensor_entity_id
)
from cost_calculation import calculate_energy_costs
from utils import validate_schedule_coverage, get_normalized_energy_sensor_value
from const import (
    VERSION, INGRESS_PORT, LOG_FILE_PATH, DEFAULT_UPDATE_INTERVAL,
    SECONDS_PER_DAY, HOUSEKEEPING_INTERVAL_SECONDS, HOUSEKEEPING_ERROR_RETRY_SECONDS,
    DEFAULT_CHART_HEIGHT, MIN_UPDATE_INTERVAL, MAX_DATA_RETENTION_DAYS,
    MIN_HOUR, MAX_HOUR, MIN_MINUTE, MAX_MINUTE,
    DEFAULT_BATTERY_STRATEGY_TYPE, DEFAULT_PRICE_THRESHOLD, DEFAULT_DATA_RETENTION_DAYS
)

# Background task for data collection
data_collection_running = False
data_collection_thread = None
sensor_update_running = False
sensor_update_thread = None
housekeeping_running = False
housekeeping_thread = None

def sensor_update_worker():
    """Background worker to update cost sensors periodically"""
    global sensor_update_running
    while sensor_update_running:
        try:
            # Update sensors every 7 seconds
            threading.Event().wait(7)
            if sensor_update_running:
                update_all_cost_sensors()
        except Exception as e:
            print(f"Error in sensor update worker: {e}")
            threading.Event().wait(7)  # Wait 7 seconds on error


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

            # Save to database
            save_energy_reading(grid_import_energy_kwh, grid_export_energy_kwh, battery_charge_energy_kwh,
                               battery_discharge_energy_kwh, pv_energy_kwh, house_energy_kwh,
                               electricity_price, battery_soc)

            # Wait for next interval
            interval = config.update_interval if config.update_interval > 0 else DEFAULT_UPDATE_INTERVAL
            for _ in range(interval):
                if not data_collection_running:
                    break
                threading.Event().wait(1)
        except Exception as e:
            print(f"Error in data collection worker: {e}")
            threading.Event().wait(10)  # Wait 10 seconds on error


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
    global data_collection_running, data_collection_thread, sensor_update_running, sensor_update_thread, housekeeping_running, housekeeping_thread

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

    # Start sensor update worker
    sensor_update_running = True
    sensor_update_thread = threading.Thread(target=sensor_update_worker, daemon=True)
    sensor_update_thread.start()
    print("Sensor update worker started")

    # Start housekeeping worker
    housekeeping_running = True
    housekeeping_thread = threading.Thread(target=housekeeping_worker, daemon=True)
    housekeeping_thread.start()
    print("Housekeeping worker started")

    # Initial sensor update
    try:
        update_all_cost_sensors()
    except Exception as e:
        print(f"Error in initial sensor update: {e}")

    yield

    # Shutdown
    print("Shutting down miniEMS application...")
    data_collection_running = False
    sensor_update_running = False
    housekeeping_running = False
    if data_collection_thread:
        data_collection_thread.join(timeout=5)
    if sensor_update_thread:
        sensor_update_thread.join(timeout=5)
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
        "battery_soc_sensor": config.battery_soc_sensor,
        "electricity_price_sensor": config.electricity_price_sensor,
        "battery_strategy_type": config.battery_strategy_type,
        "price_threshold": config.price_threshold,
        "charge_schedule": config.charge_schedule,
        "schedule_config": config.schedule_config,
        "update_interval": config.update_interval,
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
                battery_soc_sensor=data.get("battery_soc_sensor", "") or "",
                electricity_price_sensor=data.get("electricity_price_sensor", "") or "",
                battery_strategy_type=data.get("battery_strategy_type", DEFAULT_BATTERY_STRATEGY_TYPE) or DEFAULT_BATTERY_STRATEGY_TYPE,
                price_threshold=price_threshold,
                charge_schedule=data.get("charge_schedule", "") or "",
                schedule_config=data.get("schedule_config", "") or "",
                update_interval=update_interval,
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
    """Get all configured sensor values (energy sensors)"""
    config = load_config()
    values = {}

    if config.grid_import_energy_sensor:
        values["grid_import_energy"] = get_sensor_value(config.grid_import_energy_sensor)
    if config.grid_export_energy_sensor:
        values["grid_export_energy"] = get_sensor_value(config.grid_export_energy_sensor)
    if config.pv_energy_sensor:
        values["pv_energy"] = get_sensor_value(config.pv_energy_sensor)
    if config.battery_charge_energy_sensor:
        values["battery_charge_energy"] = get_sensor_value(config.battery_charge_energy_sensor)
    if config.battery_discharge_energy_sensor:
        values["battery_discharge_energy"] = get_sensor_value(config.battery_discharge_energy_sensor)
    if config.house_energy_sensor:
        values["house_energy"] = get_sensor_value(config.house_energy_sensor)
    if config.battery_soc_sensor:
        values["battery_soc"] = get_sensor_value(config.battery_soc_sensor)
    if config.electricity_price_sensor:
        values["electricity_price"] = get_sensor_value(config.electricity_price_sensor)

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

            // Load on page load
            loadSensorValues();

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

                    allSensorsData.sensors.forEach(sensor => {
                        const option = document.createElement('option');
                        option.value = sensor.entity_id;
                        option.textContent = `${sensor.name} (${sensor.entity_id})`;
                        electricityPriceSelect.appendChild(option);
                    });

                    // Load current config
                    const configResponse = await fetch('./api/config');
                    const config = await configResponse.json();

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
                    if (config.battery_soc_sensor) {
                        socSelect.value = config.battery_soc_sensor;
                    }
                    if (config.electricity_price_sensor) {
                        electricityPriceSelect.value = config.electricity_price_sensor;
                    }

                    // Auto-detect sensor types based on names (if not already set)
                    autoDetectSensorType('gridImportEnergy');
                    autoDetectSensorType('gridExportEnergy');
                    autoDetectSensorType('pvEnergy');
                    autoDetectSensorType('batteryChargeEnergy');
                    autoDetectSensorType('batteryDischargeEnergy');
                    autoDetectSensorType('houseEnergy');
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
                    battery_soc_sensor: document.getElementById('batterySOCSensor').value,
                    electricity_price_sensor: document.getElementById('electricityPriceSensor').value,
                    battery_strategy_type: document.getElementById('batteryStrategyType') ? document.getElementById('batteryStrategyType').value : 'threshold',
                    price_threshold: parseFloat(document.getElementById('priceThreshold') ? document.getElementById('priceThreshold').value : '0.20'),
                    charge_schedule: chargeSchedule,
                    schedule_config: scheduleConfig,
                    update_interval: parseInt(document.getElementById('updateInterval') ? document.getElementById('updateInterval').value : '60'),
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
    """Energy costs comparison page"""
    html_content = """
    <!DOCTYPE html>
    <html lang="de">
    <head>
        <title>miniEMS - Energiekosten</title>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <script src="https://cdn.jsdelivr.net/npm/chart.js@3.9.1/dist/chart.min.js"></script>
        <script src="https://cdn.plot.ly/plotly-2.26.0.min.js"></script>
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
            .controls {
                display: flex;
                gap: 10px;
                margin-bottom: 20px;
                align-items: center;
                flex-wrap: wrap;
            }
            .controls select,
            .controls button {
                padding: 8px 16px;
                border: 1px solid #ddd;
                border-radius: 4px;
                font-size: 14px;
                cursor: pointer;
            }
            .controls button {
                background: #03a9f4;
                color: white;
                border: none;
            }
            .controls button:hover { background: #0288d1; }
            .chart-container {
                position: relative;
                height: 400px;
                margin-bottom: 20px;
            }
            .summary {
                display: grid;
                grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
                gap: 15px;
                margin-top: 20px;
            }
            .summary-card {
                background: #f5f5f5;
                padding: 15px;
                border-radius: 8px;
            }
            .summary-card h3 {
                font-size: 14px;
                color: #666;
                margin-bottom: 8px;
            }
            .summary-card .value {
                font-size: 24px;
                font-weight: bold;
                color: #03a9f4;
            }
        </style>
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
                <p style="color: #666; margin-bottom: 20px; text-align: center;">Vergleich der Energiekosten mit und ohne Batterie-Strategie</p>

                <div class="controls">
                    <label for="periodSelect" style="margin-right: 5px;">Zeitraum:</label>
                    <select id="periodSelect">
                        <option value="today">Heute</option>
                        <option value="week">Diese Woche</option>
                        <option value="month">Dieser Monat</option>
                    </select>
                    <label for="flowDateSelect" style="margin-left: 15px; margin-right: 5px;">Datum (Energiefluss):</label>
                    <input type="date" id="flowDateSelect" style="padding: 8px 16px; border: 1px solid #ddd; border-radius: 4px; font-size: 14px;">
                    <button onclick="loadCosts(); loadEnergyFlow();">Aktualisieren</button>
                    <button id="autoRefreshCostsBtn" onclick="toggleAutoRefreshCosts()" style="background-color: #03a9f4;">Auto-Refresh: AUS</button>
                </div>

                <div class="summary" id="summary" style="margin-top: 20px; margin-bottom: 30px;">
                    <div class="summary-card">
                        <h3>KOSTEN MIT BATTERIE</h3>
                        <div class="value" id="costWith">-</div>
                    </div>
                    <div class="summary-card">
                        <h3>KOSTEN OHNE BATTERIE</h3>
                        <div class="value" id="costWithout">-</div>
                    </div>
                    <div class="summary-card">
                        <h3>ERSPARNIS</h3>
                        <div class="value" id="savings">-</div>
                    </div>
                </div>

                <h2 style="margin-top: 30px; margin-bottom: 15px; color: #333; font-size: 18px;">Energiefluss (kWh)</h2>
                <div id="flowChart" style="height: 500px; margin-bottom: 30px;"></div>

                <h2 style="margin-top: 30px; margin-bottom: 15px; color: #333; font-size: 18px;">Energiekosten-Vergleich</h2>
                <div class="chart-container" style="height: 400px;">
                    <canvas id="costChart"></canvas>
                </div>
            </div>
        </div>

        <script>
            let costChart = null;
            let autoRefreshCostsInterval = null;

            async function loadCosts() {
                const period = document.getElementById('periodSelect').value;
                let startDate, endDate;

                const now = new Date();
                if (period === 'today') {
                    const todayStart = new Date(now.getFullYear(), now.getMonth(), now.getDate());
                    todayStart.setHours(0, 0, 0, 0);
                    startDate = todayStart.toISOString();
                    endDate = now.toISOString();
                } else if (period === 'week') {
                    const weekStart = new Date(now);
                    weekStart.setDate(now.getDate() - now.getDay());
                    weekStart.setHours(0, 0, 0, 0);
                    startDate = weekStart.toISOString();
                    endDate = now.toISOString();
                } else {
                    const monthStart = new Date(now.getFullYear(), now.getMonth(), 1);
                    monthStart.setHours(0, 0, 0, 0);
                    startDate = monthStart.toISOString();
                    endDate = now.toISOString();
                }

                console.log(`[loadCosts] Period: ${period}, Start: ${startDate}, End: ${endDate}`);

                try {
                    // Add timestamp to prevent caching
                    const timestamp = new Date().getTime();
                    const url = `./api/energy-costs/compare?start_date=${startDate}&end_date=${endDate}&scenario=batterie_grid_load&_t=${timestamp}`;

                    console.log('[loadCosts] Fetching from:', url);

                    const response = await fetch(url, {
                        method: 'GET',
                        cache: 'no-cache',
                        headers: {
                            'Cache-Control': 'no-cache'
                        }
                    });

                    if (!response.ok) {
                        throw new Error(`HTTP error! status: ${response.status}`);
                    }

                    const data = await response.json();

                    console.log('Cost calculation response:', data);

                    const costWith = data.cost_with_strategy || 0;
                    const costWithout = data.cost_without_strategy || 0;
                    const savings = data.savings || 0;

                    console.log('Updating UI with costs:', { costWith, costWithout, savings });

                    const costWithElement = document.getElementById('costWith');
                    const costWithoutElement = document.getElementById('costWithout');
                    const savingsElement = document.getElementById('savings');

                    if (costWithElement) {
                        costWithElement.textContent = costWith.toFixed(2) + ' €';
                    } else {
                        console.error('Element costWith not found');
                    }

                    if (costWithoutElement) {
                        costWithoutElement.textContent = costWithout.toFixed(2) + ' €';
                    } else {
                        console.error('Element costWithout not found');
                    }

                    if (savingsElement) {
                        savingsElement.textContent = savings.toFixed(2) + ' €';
                        // Color savings based on positive/negative
                        if (savings >= 0) {
                            savingsElement.style.color = '#4CAF50';
                        } else {
                            savingsElement.style.color = '#f44336';
                        }
                    } else {
                        console.error('Element savings not found');
                    }

                    // Update line chart for cost comparison
                    if (typeof Chart === 'undefined') {
                        console.error('Chart.js library not loaded!');
                        return;
                    }

                    const costChartElement = document.getElementById('costChart');
                    if (!costChartElement) {
                        console.error('costChart element not found!');
                        return;
                    }

                    if (costChart) {
                        costChart.destroy();
                    }

                    const ctx = costChartElement.getContext('2d');
                    if (!ctx) {
                        console.error('Could not get 2d context from canvas!');
                        return;
                    }

                    // Create line chart showing costs over time
                    const dataPoints = data.data_points || [];
                    console.log('[loadCosts] Creating chart with', dataPoints.length, 'data points');

                    // Prepare data for time series chart
                    const labels = [];
                    const costWithData = [];
                    const costWithoutData = [];

                    dataPoints.forEach(point => {
                        if (point.timestamp) {
                            // Format timestamp for display
                            const date = new Date(point.timestamp);
                            const timeStr = date.toLocaleTimeString('de-DE', { hour: '2-digit', minute: '2-digit' });
                            labels.push(timeStr);
                            costWithData.push(point.cost_with || 0);
                            costWithoutData.push(point.cost_without || 0);
                        }
                    });

                    // If no data points, show empty chart with message
                    if (labels.length === 0) {
                        console.warn('[loadCosts] No data points available for chart');
                        labels.push('Keine Daten');
                        costWithData.push(0);
                        costWithoutData.push(0);
                    }

                    costChart = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: labels,
                            datasets: [
                                {
                                    label: 'Kosten mit Batterie',
                                    data: costWithData,
                                    borderColor: '#4CAF50',
                                    backgroundColor: 'rgba(76, 175, 80, 0.1)',
                                    fill: true,
                                    tension: 0.4,
                                    pointRadius: 2,
                                    pointHoverRadius: 5,
                                    pointBackgroundColor: '#4CAF50',
                                    pointBorderColor: '#fff',
                                    pointBorderWidth: 1
                                },
                                {
                                    label: 'Kosten ohne Batterie',
                                    data: costWithoutData,
                                    borderColor: '#f44336',
                                    backgroundColor: 'rgba(244, 67, 54, 0.1)',
                                    fill: true,
                                    tension: 0.4,
                                    pointRadius: 2,
                                    pointHoverRadius: 5,
                                    pointBackgroundColor: '#f44336',
                                    pointBorderColor: '#fff',
                                    pointBorderWidth: 1
                                }
                            ]
                        },
                        options: {
                            responsive: true,
                            maintainAspectRatio: false,
                            plugins: {
                                legend: {
                                    display: true,
                                    position: 'top',
                                    labels: {
                                        usePointStyle: true,
                                        padding: 15,
                                        font: {
                                            size: 12
                                        }
                                    }
                                },
                                tooltip: {
                                    mode: 'index',
                                    intersect: false,
                                    callbacks: {
                                        label: function(context) {
                                            return context.dataset.label + ': ' + context.parsed.y.toFixed(2) + ' €';
                                        },
                                        title: function(context) {
                                            if (context.length > 0 && dataPoints[context[0].dataIndex]) {
                                                const point = dataPoints[context[0].dataIndex];
                                                const date = new Date(point.timestamp);
                                                return date.toLocaleString('de-DE');
                                            }
                                            return '';
                                        }
                                    }
                                }
                            },
                            scales: {
                                x: {
                                    display: true,
                                    title: {
                                        display: true,
                                        text: 'Zeit',
                                        font: {
                                            size: 12
                                        }
                                    },
                                    grid: {
                                        display: true,
                                        color: 'rgba(0, 0, 0, 0.05)'
                                    },
                                    ticks: {
                                        maxTicksLimit: 10,
                                        font: {
                                            size: 10
                                        }
                                    }
                                },
                                y: {
                                    beginAtZero: true,
                                    title: {
                                        display: true,
                                        text: 'Kosten (€)',
                                        font: {
                                            size: 12
                                        }
                                    },
                                    ticks: {
                                        callback: function(value) {
                                            return value.toFixed(2) + ' €';
                                        }
                                    },
                                    grid: {
                                        display: true,
                                        color: 'rgba(0, 0, 0, 0.05)'
                                    }
                                }
                            },
                            interaction: {
                                mode: 'index',
                                intersect: false
                            }
                        }
                    });
                } catch (error) {
                    console.error('Error loading costs:', error);
                    alert('Fehler beim Laden der Kosten: ' + error.message);
                }
            }

            async function loadEnergyFlow() {
                const date = document.getElementById('flowDateSelect').value;
                if (!date) {
                    alert('Bitte wählen Sie ein Datum aus');
                    return;
                }

                try {
                    const response = await fetch(`./api/energy-flow/daily?date=${date}`);
                    const data = await response.json();

                    const gridImport = Math.max(0, data.grid_import_kwh || 0);
                    const gridExport = Math.max(0, data.grid_export_kwh || 0);
                    const solar = Math.max(0, data.solar_kwh || 0);
                    const batteryCharge = Math.max(0, data.battery_charge_kwh || 0);
                    const batteryDischarge = Math.max(0, data.battery_discharge_kwh || 0);
                    const house = Math.max(0, data.house_consumption_kwh || 0);

                    // Calculate energy flows
                    // Logik:
                    // 1. Grid Import teilt sich auf: Zuhause und Batterie Ladung
                    // 2. PV teilt sich auf: Zuhause und Batterie Ladung
                    // 3. Batterie Entladung geht direkt zu Haus
                    // 4. Haus = Grid Import (für Haus) + PV (für Haus) + Batterie Entladung

                    // Batterie Ladung wird zuerst aus PV gedeckt, dann aus Grid
                    const pvForBattery = Math.min(batteryCharge, solar);
                    const gridImportForBattery = Math.min(batteryCharge - pvForBattery, gridImport);

                    // Rest geht zu Zuhause
                    const pvForHouse = solar - pvForBattery;
                    const gridImportForHouse = gridImport - gridImportForBattery;

                    // Haus setzt sich zusammen aus: Grid Import (für Haus) + PV (für Haus) + Batterie Entladung
                    // Aber wir haben bereits den Gesamt-Haus-Verbrauch, also verwenden wir diesen
                    // und zeigen die Quellen auf

                    // Define nodes for Sankey diagram
                    // Column 0: Sources
                    // Column 1: Zuhause (Home) - Zwischenknoten
                    // Column 2: Batterie (Ladung)
                    // Column 3: Destinations
                    const nodes = [
                        // Sources (Column 0)
                        { node: 0, label: "Batterie" },  // Batterie Entladung
                        { node: 1, label: "Netz" },      // Grid Import
                        { node: 2, label: "PV" },       // PV Energie
                        // Zuhause (Column 1)
                        { node: 3, label: "Zuhause" },
                        // Batterie (Column 2)
                        { node: 4, label: "Batterie" },  // Batterie Ladung
                        // Destinations (Column 3)
                        { node: 5, label: "Haus" },
                        { node: 6, label: "Netz" }       // Grid Export
                    ];

                    // Define links (flows) between nodes
                    const links = [];

                    // From sources to Zuhause
                    // Batterie Entladung geht direkt zu Haus (nicht über Zuhause)
                    // Grid Import teilt sich: Zuhause und Batterie
                    if (gridImportForHouse > 0) {
                        links.push({
                            source: 1, // Netz (source)
                            target: 3, // Zuhause
                            value: gridImportForHouse,
                            color: "rgba(33, 150, 243, 0.6)" // Blue
                        });
                    }

                    if (pvForHouse > 0) {
                        links.push({
                            source: 2, // PV (source)
                            target: 3, // Zuhause
                            value: pvForHouse,
                            color: "rgba(255, 193, 7, 0.6)" // Orange/Yellow
                        });
                    }

                    // Grid Import und PV zu Batterie Ladung
                    if (gridImportForBattery > 0) {
                        links.push({
                            source: 1, // Netz (source)
                            target: 4, // Batterie (Ladung)
                            value: gridImportForBattery,
                            color: "rgba(33, 150, 243, 0.4)" // Light Blue
                        });
                    }

                    if (pvForBattery > 0) {
                        links.push({
                            source: 2, // PV (source)
                            target: 4, // Batterie (Ladung)
                            value: pvForBattery,
                            color: "rgba(255, 193, 7, 0.4)" // Light Orange/Yellow
                        });
                    }

                    // Batterie Entladung geht direkt zu Haus
                    if (batteryDischarge > 0) {
                        links.push({
                            source: 0, // Batterie (Entladung)
                            target: 5, // Haus
                            value: batteryDischarge,
                            color: "rgba(78, 205, 196, 0.6)" // Teal
                        });
                    }

                    // From Zuhause to destinations
                    // Zuhause → Haus (Grid Import für Haus + PV für Haus)
                    const zuhauseToHouse = gridImportForHouse + pvForHouse;
                    if (zuhauseToHouse > 0) {
                        links.push({
                            source: 3, // Zuhause
                            target: 5, // Haus
                            value: zuhauseToHouse,
                            color: "rgba(156, 39, 176, 0.6)" // Purple
                        });
                    }

                    // Grid Export (überschüssige Energie)
                    if (gridExport > 0) {
                        // Grid Export kann von Zuhause kommen (wenn mehr produziert als verbraucht)
                        links.push({
                            source: 3, // Zuhause
                            target: 6, // Netz (Export)
                            value: gridExport,
                            color: "rgba(170, 150, 218, 0.6)" // Purple
                        });
                    }

                    // Prepare data for Plotly Sankey
                    // Check if we have any links
                    if (links.length === 0) {
                        document.getElementById('flowChart').innerHTML = '<p style="text-align: center; padding: 50px; color: #666;">Keine Daten für dieses Datum verfügbar</p>';
                        return;
                    }

                    // Check if Plotly is loaded
                    if (typeof Plotly === 'undefined') {
                        console.error('Plotly library not loaded!');
                        document.getElementById('flowChart').innerHTML = '<p style="text-align: center; padding: 50px; color: #f44336;">Plotly-Bibliothek nicht geladen. Bitte Seite neu laden.</p>';
                        return;
                    }

                    const flowChartElement = document.getElementById('flowChart');
                    if (!flowChartElement) {
                        console.error('flowChart element not found!');
                        return;
                    }

                    const sankeyData = {
                        type: "sankey",
                        orientation: "h",
                        arrangement: "snap",
                        node: {
                            pad: 20,
                            thickness: 30,
                            line: {
                                color: "black",
                                width: 1
                            },
                            label: nodes.map(n => n.label),
                            color: [
                                "#4ECDC4", // Batterie (Entladung) - Teal
                                "#2196F3", // Netz (Import) - Blue
                                "#FFC107", // PV - Orange/Yellow
                                "#90CAF9", // Zuhause - Light Blue
                                "#F44336", // Batterie (Ladung) - Red/Pink
                                "#9C27B0", // Haus - Purple
                                "#AA96DA"  // Netz (Export) - Purple
                            ],
                            x: [0, 0, 0, 0.33, 0.66, 1, 1], // X positions for columns
                            y: [0.2, 0.4, 0.6, 0.5, 0.5, 0.3, 0.7] // Y positions
                        },
                        link: {
                            source: links.map(l => l.source),
                            target: links.map(l => l.target),
                            value: links.map(l => l.value),
                            color: links.map(l => l.color)
                        }
                    };

                    const layout = {
                        title: {
                            text: `Energiefluss - ${date}`,
                            font: { size: 16, color: '#333' }
                        },
                        font: { size: 12, color: '#333' },
                        paper_bgcolor: "white",
                        plot_bgcolor: "white",
                        margin: { l: 20, r: 20, t: 60, b: 20 }
                    };

                    const config = {
                        responsive: true,
                        displayModeBar: false
                    };

                    console.log('[loadEnergyFlow] Creating Sankey diagram with', links.length, 'links');
                    Plotly.newPlot(flowChartElement, [sankeyData], layout, config);
                } catch (error) {
                    console.error('Error loading energy flow:', error);
                    alert('Fehler beim Laden des Energieflusses: ' + error.message);
                }
            }

            function toggleAutoRefreshCosts() {
                const btn = document.getElementById('autoRefreshCostsBtn');
                if (autoRefreshCostsInterval) {
                    clearInterval(autoRefreshCostsInterval);
                    autoRefreshCostsInterval = null;
                    btn.textContent = 'Auto-Refresh: AUS';
                    btn.style.backgroundColor = '#03a9f4';
                } else {
                    autoRefreshCostsInterval = setInterval(() => {
                        loadCosts();
                        loadEnergyFlow();
                    }, 30000); // 30 seconds
                    btn.textContent = 'Auto-Refresh: EIN (30s)';
                    btn.style.backgroundColor = '#4CAF50';
                    loadCosts(); // Load immediately when activated
                    loadEnergyFlow(); // Load immediately when activated
                }
            }

            // Wait for DOM and libraries to be ready
            function initPage() {
                // Check if libraries are loaded
                if (typeof Chart === 'undefined') {
                    console.error('Chart.js not loaded, retrying...');
                    setTimeout(initPage, 100);
                    return;
                }

                if (typeof Plotly === 'undefined') {
                    console.error('Plotly not loaded, retrying...');
                    setTimeout(initPage, 100);
                    return;
                }

                // Check if DOM elements exist
                const periodSelect = document.getElementById('periodSelect');
                const flowDateSelect = document.getElementById('flowDateSelect');

                if (!periodSelect || !flowDateSelect) {
                    console.error('DOM elements not ready, retrying...');
                    setTimeout(initPage, 100);
                    return;
                }

                console.log('Page initialized, loading data...');

                // Set default date for flow diagram
                const today = new Date();
                flowDateSelect.value = today.toISOString().split('T')[0];

                // Load data
                loadCosts();
                loadEnergyFlow();
            }

            // Start initialization when DOM is ready
            if (document.readyState === 'loading') {
                document.addEventListener('DOMContentLoaded', initPage);
            } else {
                // DOM is already ready
                initPage();
            }
        </script>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)


@app.get("/api/energy-costs/compare")
async def compare_energy_costs(start_date: str = None, end_date: str = None, scenario: str = "batterie_grid_load"):
    """Compare energy costs for given period and scenario"""
    try:
        if not start_date or not end_date:
            # Default to today
            now = datetime.datetime.now()
            start_date = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
            end_date = now.isoformat()

        print(f"API: Calculating costs for period {start_date} to {end_date}, scenario: {scenario}")
        config = load_config()
        result = calculate_energy_costs(start_date, end_date, scenario, config)
        print(f"API: Cost calculation result: {result}")
        return result
    except Exception as e:
        print(f"API: Error calculating costs: {e}")
        import traceback
        traceback.print_exc()
        return JSONResponse(
            status_code=500,
            content={
                "error": str(e),
                "cost_with_strategy": 0.0,
                "cost_without_strategy": 0.0,
                "savings": 0.0
            }
        )


@app.get("/api/energy-flow/daily")
async def get_daily_energy_flow_endpoint(date: str = None):
    """Get daily energy flow data for Sankey diagram"""
    try:
        if not date:
            # Default to today
            now = datetime.datetime.now()
            date = now.strftime("%Y-%m-%d")

        config = load_config()
        flow_data = calculate_daily_energy_flow(date, config)
        return flow_data
    except Exception as e:
        return JSONResponse(
            status_code=500,
            content={"status": "error", "message": str(e)}
        )


@app.get("/api/health")
async def health():
    """Health check endpoint"""
    return {"status": "ok", "service": "miniEMS"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
