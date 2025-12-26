#!/usr/bin/env python3
"""
miniEMS FastAPI Application
Energy Management System with Home Assistant integration
"""

from fastapi import FastAPI, Request, Form
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from contextlib import asynccontextmanager
import os
import json
import subprocess
import re
from const import VERSION

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup and shutdown events"""
    # Startup: Load and verify configuration
    print("Starting miniEMS application...")
    config = load_config()
    print(f"Configuration loaded: Grid={config.grid_power_sensor}, PV Strings={config.pv_power_string1}/{config.pv_power_string2}/{config.pv_power_string3}, Battery={config.battery_power_sensor}, SOC={config.battery_soc_sensor}, Price={config.electricity_price_sensor}")
    if config.ha_api_token:
        print("Long-Lived Access Token configured")
    else:
        print("No Long-Lived Access Token configured (using automatic tokens)")
    yield
    # Shutdown
    print("Shutting down miniEMS application...")

app = FastAPI(title="miniEMS", version=VERSION, lifespan=lifespan)

# Configure CORS for Home Assistant Ingress
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# Configuration model
class SensorConfig(BaseModel):
    ha_api_token: str = ""
    grid_power_sensor: str = ""
    pv_power_string1: str = ""
    pv_power_string2: str = ""
    pv_power_string3: str = ""
    battery_power_sensor: str = ""
    battery_soc_sensor: str = ""
    electricity_price_sensor: str = ""


# Helper functions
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


def get_sensors_from_ha(filter_type: str = None) -> list:
    """Get all sensors from Home Assistant API"""
    try:
        import requests
        # Try multiple approaches to access Home Assistant API
        # 1. Try direct Home Assistant API via internal network
        api_urls = [
            "http://homeassistant:8123/api/states",
            "http://172.30.32.2:8123/api/states",
            "http://supervisor/core/api/states"
        ]

        # Get token - try config first (Long-Lived Access Token), then HASSIO_TOKEN, then SUPERVISOR_TOKEN
        config = load_config()
        token = config.ha_api_token if config.ha_api_token else ""

        if not token:
            try:
                token_file = "/run/s6/container_environment/HASSIO_TOKEN"
                if os.path.exists(token_file):
                    with open(token_file, "r") as f:
                        token = f.read().strip()
            except Exception:
                pass

        if not token:
            token = os.getenv("HASSIO_TOKEN", "")

        # Fallback to supervisor token
        if not token:
            try:
                token_file = "/run/s6/container_environment/SUPERVISOR_TOKEN"
                if os.path.exists(token_file):
                    with open(token_file, "r") as f:
                        token = f.read().strip()
            except Exception:
                pass

        if not token:
            token = os.getenv("SUPERVISOR_TOKEN", "")

        if not token:
            print("Warning: No token found. Please configure 'ha_api_token' in addon options with a Long-Lived Access Token from Home Assistant.")
            return []

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }

        # Try each URL until one works
        response = None
        for api_url in api_urls:
            try:
                response = requests.get(api_url, headers=headers, timeout=10)
                if response.status_code == 200:
                    break
            except Exception as e:
                print(f"Error with {api_url}: {e}")
                continue

        if not response or response.status_code != 200:
            error_msg = f"API error: {response.status_code if response else 'No response'} - {response.text[:200] if response else 'No response'}"
            print(error_msg)
            # In dev environments, SUPERVISOR_TOKEN may not work for Core API
            # User needs to provide a Long-Lived Access Token
            if response and response.status_code == 401:
                print("Note: SUPERVISOR_TOKEN does not work for Core API in this environment.")
                print("Please configure a Long-Lived Access Token in the addon options (ha_api_token).")
            return []

        if response.status_code == 200:
            states = response.json()
            sensors = []
            for state in states:
                entity_id = state.get("entity_id", "")
                if entity_id.startswith("sensor."):
                    # Filter by type if specified
                    if filter_type == "power":
                        if "power" in entity_id.lower():
                            sensors.append({
                                "entity_id": entity_id,
                                "name": state.get("attributes", {}).get("friendly_name", entity_id),
                                "state": state.get("state", "")
                            })
                    elif filter_type == "soc":
                        if any(term in entity_id.lower() for term in ["soc", "charge", "level", "battery"]):
                            sensors.append({
                                "entity_id": entity_id,
                                "name": state.get("attributes", {}).get("friendly_name", entity_id),
                                "state": state.get("state", "")
                            })
                    else:
                        sensors.append({
                            "entity_id": entity_id,
                            "name": state.get("attributes", {}).get("friendly_name", entity_id),
                            "state": state.get("state", "")
                        })
            return sorted(sensors, key=lambda x: x["name"])
        else:
            print(f"API error: {response.status_code} - {response.text[:200]}")
            return []
    except Exception as e:
        print(f"Error getting sensors: {e}")
        import traceback
        traceback.print_exc()
        return []


def get_pv_total_power(config: SensorConfig) -> dict:
    """Calculate total PV power from all configured strings (fault-tolerant)"""
    total_power = 0.0
    available_strings = []
    unit = "W"

    # Get values from all three strings
    strings = [
        (config.pv_power_string1, "String 1"),
        (config.pv_power_string2, "String 2"),
        (config.pv_power_string3, "String 3")
    ]

    for entity_id, name in strings:
        if entity_id:
            try:
                sensor_data = get_sensor_value(entity_id)
                if sensor_data.get("available", False):
                    try:
                        # Try to convert state to float
                        power_value = float(sensor_data.get("state", "0"))
                        total_power += power_value
                        available_strings.append(f"{name}: {power_value} {sensor_data.get('unit', 'W')}")
                        if not unit or unit == "W":
                            unit = sensor_data.get("unit", "W")
                    except (ValueError, TypeError):
                        # If conversion fails, skip this string
                        pass
            except Exception:
                # If sensor read fails, skip this string
                pass

    return {
        "name": "PV Power Total",
        "entity_id": "virtual_pv_total",
        "state": f"{total_power:.1f}",
        "unit": unit,
        "available": len(available_strings) > 0,
        "details": available_strings if available_strings else ["Keine Strings konfiguriert"]
    }


def get_sensor_value(entity_id: str) -> dict:
    """Get current value of a sensor"""
    try:
        import requests
        # Try multiple approaches to access Home Assistant API
        api_urls = [
            f"http://homeassistant:8123/api/states/{entity_id}",
            f"http://172.30.32.2:8123/api/states/{entity_id}"
        ]

        # Get token - try config first (Long-Lived Access Token), then HASSIO_TOKEN, then SUPERVISOR_TOKEN
        config = load_config()
        token = config.ha_api_token if config.ha_api_token else ""

        if not token:
            try:
                token_file = "/run/s6/container_environment/HASSIO_TOKEN"
                if os.path.exists(token_file):
                    with open(token_file, "r") as f:
                        token = f.read().strip()
            except Exception:
                pass

        if not token:
            token = os.getenv("HASSIO_TOKEN", "")

        # Fallback to supervisor token
        if not token:
            try:
                token_file = "/run/s6/container_environment/SUPERVISOR_TOKEN"
                if os.path.exists(token_file):
                    with open(token_file, "r") as f:
                        token = f.read().strip()
            except Exception:
                pass

        if not token:
            token = os.getenv("SUPERVISOR_TOKEN", "")

        if not token:
            return {"entity_id": entity_id, "available": False}

        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }

        # Try each URL until one works
        response = None
        for api_url in api_urls:
            try:
                response = requests.get(api_url, headers=headers, timeout=10)
                if response.status_code == 200:
                    break
            except Exception:
                continue

        if not response or response.status_code != 200:
            return {"entity_id": entity_id, "available": False}
        if response.status_code == 200:
            state = response.json()
            return {
                "entity_id": entity_id,
                "name": state.get("attributes", {}).get("friendly_name", entity_id),
                "state": state.get("state", ""),
                "unit": state.get("attributes", {}).get("unit_of_measurement", ""),
                "available": True
            }
        return {"entity_id": entity_id, "available": False}
    except Exception as e:
        print(f"Error getting sensor value: {e}")
        return {"entity_id": entity_id, "available": False}


def save_config(config: SensorConfig) -> bool:
    """Save configuration to file"""
    try:
        # Save to a separate config file that persists
        config_file = "/data/sensor_config.json"
        config_data = {
            "ha_api_token": config.ha_api_token,
            "grid_power_sensor": config.grid_power_sensor,
            "pv_power_string1": config.pv_power_string1,
            "pv_power_string2": config.pv_power_string2,
            "pv_power_string3": config.pv_power_string3,
            "battery_power_sensor": config.battery_power_sensor,
            "battery_soc_sensor": config.battery_soc_sensor,
            "electricity_price_sensor": config.electricity_price_sensor
        }

        # Ensure /data directory exists
        os.makedirs("/data", exist_ok=True)

        # Write config with atomic write (write to temp file first, then rename)
        temp_file = config_file + ".tmp"
        with open(temp_file, "w") as f:
            json.dump(config_data, f, indent=4)

        # Atomic rename
        os.replace(temp_file, config_file)

        # Also try to sync to ensure data is written to disk
        try:
            os.sync()
        except Exception:
            pass  # os.sync might not be available on all systems

        print(f"Configuration saved successfully to {config_file}")
        return True
    except Exception as e:
        print(f"Error saving config: {e}")
        import traceback
        traceback.print_exc()
        return False


def load_config() -> SensorConfig:
    """Load configuration from file or bashio"""
    # First try to load from saved config file (persistent storage)
    config_file = "/data/sensor_config.json"
    ha_api_token = ""
    grid_power = ""
    pv_string1 = ""
    pv_string2 = ""
    pv_string3 = ""
    battery_power = ""
    battery_soc = ""
    electricity_price = ""

    if os.path.exists(config_file):
        try:
            with open(config_file, "r") as f:
                file_config = json.load(f)
                ha_api_token = file_config.get("ha_api_token", "")
                grid_power = file_config.get("grid_power_sensor", "")
                pv_string1 = file_config.get("pv_power_string1", "")
                pv_string2 = file_config.get("pv_power_string2", "")
                pv_string3 = file_config.get("pv_power_string3", "")
                # Backward compatibility: if old pv_power_sensor exists, use it as string1
                if not pv_string1:
                    pv_string1 = file_config.get("pv_power_sensor", "")
                battery_power = file_config.get("battery_power_sensor", "")
                battery_soc = file_config.get("battery_soc_sensor", "")
                electricity_price = file_config.get("electricity_price_sensor", "")
                print(f"Configuration loaded from {config_file}")
        except Exception as e:
            print(f"Error loading config file: {e}")
            # If file is corrupted, try to load from bashio

    # Fallback to bashio config if file doesn't exist or values are empty
    # But prioritize file values if they exist
    bashio_ha_api_token = get_bashio_config("ha_api_token", "")
    bashio_grid_power = get_bashio_config("grid_power_sensor", "")
    bashio_pv_string1 = get_bashio_config("pv_power_string1", "")
    bashio_pv_string2 = get_bashio_config("pv_power_string2", "")
    bashio_pv_string3 = get_bashio_config("pv_power_string3", "")
    # Backward compatibility: if old pv_power_sensor exists, use it as string1
    if not bashio_pv_string1:
        bashio_pv_string1 = get_bashio_config("pv_power_sensor", "")
    bashio_battery_power = get_bashio_config("battery_power_sensor", "")
    bashio_battery_soc = get_bashio_config("battery_soc_sensor", "")
    bashio_electricity_price = get_bashio_config("electricity_price_sensor", "")

    # Use file values if available, otherwise use bashio values
    if not ha_api_token and bashio_ha_api_token:
        ha_api_token = bashio_ha_api_token
    if not grid_power and bashio_grid_power:
        grid_power = bashio_grid_power
    if not pv_string1 and bashio_pv_string1:
        pv_string1 = bashio_pv_string1
    if not pv_string2 and bashio_pv_string2:
        pv_string2 = bashio_pv_string2
    if not pv_string3 and bashio_pv_string3:
        pv_string3 = bashio_pv_string3
    if not battery_power and bashio_battery_power:
        battery_power = bashio_battery_power
    if not battery_soc and bashio_battery_soc:
        battery_soc = bashio_battery_soc
    if not electricity_price and bashio_electricity_price:
        electricity_price = bashio_electricity_price

    # If we loaded values from bashio but file doesn't exist, save them to file
    if not os.path.exists(config_file) and (ha_api_token or grid_power or pv_string1 or pv_string2 or pv_string3 or battery_power or battery_soc or electricity_price):
        print("Config file not found, but bashio has values. Saving to file...")
        config = SensorConfig(
            ha_api_token=ha_api_token,
            grid_power_sensor=grid_power,
            pv_power_string1=pv_string1,
            pv_power_string2=pv_string2,
            pv_power_string3=pv_string3,
            battery_power_sensor=battery_power,
            battery_soc_sensor=battery_soc,
            electricity_price_sensor=electricity_price
        )
        save_config(config)

    return SensorConfig(
        ha_api_token=ha_api_token,
        grid_power_sensor=grid_power,
        pv_power_string1=pv_string1,
        pv_power_string2=pv_string2,
        pv_power_string3=pv_string3,
        battery_power_sensor=battery_power,
        battery_soc_sensor=battery_soc,
        electricity_price_sensor=electricity_price
    )


# API Endpoints
@app.get("/api/sensors/power")
async def get_power_sensors():
    """Get all power sensors"""
    sensors = get_sensors_from_ha(filter_type="power")
    return {"sensors": sensors}


@app.get("/api/sensors/soc")
async def get_soc_sensors():
    """Get all SOC/battery sensors"""
    sensors = get_sensors_from_ha(filter_type="soc")
    return {"sensors": sensors}


@app.get("/api/sensors/all")
async def get_all_sensors():
    """Get all sensors (no filter)"""
    sensors = get_sensors_from_ha(filter_type=None)
    return {"sensors": sensors}


@app.get("/api/config")
async def get_config():
    """Get current configuration"""
    config = load_config()
    return {
        "ha_api_token": config.ha_api_token if config.ha_api_token else "",
        "grid_power_sensor": config.grid_power_sensor,
        "pv_power_string1": config.pv_power_string1,
        "pv_power_string2": config.pv_power_string2,
        "pv_power_string3": config.pv_power_string3,
        "battery_power_sensor": config.battery_power_sensor,
        "battery_soc_sensor": config.battery_soc_sensor,
        "electricity_price_sensor": config.electricity_price_sensor
    }


@app.post("/api/config")
async def save_config_endpoint(config: SensorConfig):
    """Save configuration"""
    success = save_config(config)
    if success:
        return {"status": "success", "message": "Configuration saved"}
    return JSONResponse(
        status_code=500,
        content={"status": "error", "message": "Failed to save configuration"}
    )


@app.get("/api/sensor/{entity_id}")
async def get_sensor(entity_id: str):
    """Get sensor value"""
    value = get_sensor_value(entity_id)
    return value


@app.get("/api/sensors/values")
async def get_sensor_values():
    """Get all configured sensor values"""
    config = load_config()
    values = {}

    if config.grid_power_sensor:
        values["grid_power"] = get_sensor_value(config.grid_power_sensor)

    # Get individual PV string values
    if config.pv_power_string1:
        values["pv_power_string1"] = get_sensor_value(config.pv_power_string1)
    if config.pv_power_string2:
        values["pv_power_string2"] = get_sensor_value(config.pv_power_string2)
    if config.pv_power_string3:
        values["pv_power_string3"] = get_sensor_value(config.pv_power_string3)

    # Calculate total PV power (fault-tolerant)
    if config.pv_power_string1 or config.pv_power_string2 or config.pv_power_string3:
        values["pv_power_total"] = get_pv_total_power(config)

    if config.battery_power_sensor:
        values["battery_power"] = get_sensor_value(config.battery_power_sensor)
    if config.battery_soc_sensor:
        values["battery_soc"] = get_sensor_value(config.battery_soc_sensor)
    if config.electricity_price_sensor:
        values["electricity_price"] = get_sensor_value(config.electricity_price_sensor)

    return values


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
                padding: 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .logo {
                font-size: 48px;
                margin-bottom: 10px;
            }
            h1 {
                color: #03a9f4;
                margin-bottom: 10px;
            }
            .nav {
                margin-top: 20px;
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
                <div class="logo">⚡</div>
                <h1>miniEMS</h1>
                <p style="color: #666;">Energy Management System</p>
                <div class="nav">
                    <a href="./">Hauptseite</a>
                    <a href="./config">Konfiguration</a>
                </div>
            </div>

            <div class="sensors-grid" id="sensorsGrid">
                <div class="sensor-card">
                    <h3>Grid Power</h3>
                    <div class="sensor-value" id="gridPowerValue">-</div>
                    <div class="sensor-unit" id="gridPowerUnit">W</div>
                    <div class="sensor-name" id="gridPowerName">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card" style="grid-column: span 1;">
                    <h3>PV Power Total</h3>
                    <div class="sensor-value" id="pvPowerTotalValue">-</div>
                    <div class="sensor-unit" id="pvPowerTotalUnit">W</div>
                    <div class="sensor-name" id="pvPowerTotalName" style="font-size: 10px;">Summe aller Strings</div>
                </div>
                <div class="sensor-card">
                    <h3>PV String 1</h3>
                    <div class="sensor-value" id="pvString1Value">-</div>
                    <div class="sensor-unit" id="pvString1Unit">W</div>
                    <div class="sensor-name" id="pvString1Name">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card">
                    <h3>PV String 2</h3>
                    <div class="sensor-value" id="pvString2Value">-</div>
                    <div class="sensor-unit" id="pvString2Unit">W</div>
                    <div class="sensor-name" id="pvString2Name">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card">
                    <h3>PV String 3</h3>
                    <div class="sensor-value" id="pvString3Value">-</div>
                    <div class="sensor-unit" id="pvString3Unit">W</div>
                    <div class="sensor-name" id="pvString3Name">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card">
                    <h3>Battery Power</h3>
                    <div class="sensor-value" id="batteryPowerValue">-</div>
                    <div class="sensor-unit" id="batteryPowerUnit">W</div>
                    <div class="sensor-name" id="batteryPowerName">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card">
                    <h3>Battery SOC</h3>
                    <div class="sensor-value" id="batterySOCValue">-</div>
                    <div class="sensor-unit" id="batterySOCUnit">%</div>
                    <div class="sensor-name" id="batterySOCName">Nicht konfiguriert</div>
                </div>
                <div class="sensor-card">
                    <h3>Strompreis</h3>
                    <div class="sensor-value" id="electricityPriceValue">-</div>
                    <div class="sensor-unit" id="electricityPriceUnit">€/kWh</div>
                    <div class="sensor-name" id="electricityPriceName">Nicht konfiguriert</div>
                </div>
            </div>

            <div style="text-align: center;">
                <button class="refresh-btn" onclick="loadSensorValues()">Aktualisieren</button>
            </div>
        </div>

        <script>
            async function loadSensorValues() {
                try {
                    const response = await fetch('./api/sensors/values');
                    const data = await response.json();

                    // Grid Power
                    if (data.grid_power && data.grid_power.available) {
                        document.getElementById('gridPowerValue').textContent = data.grid_power.state;
                        document.getElementById('gridPowerUnit').textContent = data.grid_power.unit || 'W';
                        document.getElementById('gridPowerName').textContent = data.grid_power.name;
                    } else {
                        document.getElementById('gridPowerValue').textContent = '-';
                        document.getElementById('gridPowerName').textContent = 'Nicht verfügbar';
                    }

                    // PV Power Total
                    if (data.pv_power_total && data.pv_power_total.available) {
                        document.getElementById('pvPowerTotalValue').textContent = data.pv_power_total.state;
                        document.getElementById('pvPowerTotalUnit').textContent = data.pv_power_total.unit || 'W';
                        document.getElementById('pvPowerTotalName').textContent = data.pv_power_total.details ? data.pv_power_total.details.join(', ') : 'Summe';
                    } else {
                        document.getElementById('pvPowerTotalValue').textContent = '-';
                        document.getElementById('pvPowerTotalName').textContent = 'Keine Strings konfiguriert';
                    }

                    // PV String 1
                    if (data.pv_power_string1 && data.pv_power_string1.available) {
                        document.getElementById('pvString1Value').textContent = data.pv_power_string1.state;
                        document.getElementById('pvString1Unit').textContent = data.pv_power_string1.unit || 'W';
                        document.getElementById('pvString1Name').textContent = data.pv_power_string1.name;
                    } else {
                        document.getElementById('pvString1Value').textContent = '-';
                        document.getElementById('pvString1Name').textContent = 'Nicht konfiguriert';
                    }

                    // PV String 2
                    if (data.pv_power_string2 && data.pv_power_string2.available) {
                        document.getElementById('pvString2Value').textContent = data.pv_power_string2.state;
                        document.getElementById('pvString2Unit').textContent = data.pv_power_string2.unit || 'W';
                        document.getElementById('pvString2Name').textContent = data.pv_power_string2.name;
                    } else {
                        document.getElementById('pvString2Value').textContent = '-';
                        document.getElementById('pvString2Name').textContent = 'Nicht konfiguriert';
                    }

                    // PV String 3
                    if (data.pv_power_string3 && data.pv_power_string3.available) {
                        document.getElementById('pvString3Value').textContent = data.pv_power_string3.state;
                        document.getElementById('pvString3Unit').textContent = data.pv_power_string3.unit || 'W';
                        document.getElementById('pvString3Name').textContent = data.pv_power_string3.name;
                    } else {
                        document.getElementById('pvString3Value').textContent = '-';
                        document.getElementById('pvString3Name').textContent = 'Nicht konfiguriert';
                    }

                    // Battery Power
                    if (data.battery_power && data.battery_power.available) {
                        document.getElementById('batteryPowerValue').textContent = data.battery_power.state;
                        document.getElementById('batteryPowerUnit').textContent = data.battery_power.unit || 'W';
                        document.getElementById('batteryPowerName').textContent = data.battery_power.name;
                    } else {
                        document.getElementById('batteryPowerValue').textContent = '-';
                        document.getElementById('batteryPowerName').textContent = 'Nicht verfügbar';
                    }

                    // Battery SOC
                    if (data.battery_soc && data.battery_soc.available) {
                        document.getElementById('batterySOCValue').textContent = data.battery_soc.state;
                        document.getElementById('batterySOCUnit').textContent = data.battery_soc.unit || '%';
                        document.getElementById('batterySOCName').textContent = data.battery_soc.name;
                    } else {
                        document.getElementById('batterySOCValue').textContent = '-';
                        document.getElementById('batterySOCName').textContent = 'Nicht verfügbar';
                    }

                    // Electricity Price
                    if (data.electricity_price && data.electricity_price.available) {
                        document.getElementById('electricityPriceValue').textContent = data.electricity_price.state;
                        document.getElementById('electricityPriceUnit').textContent = data.electricity_price.unit || '€/kWh';
                        document.getElementById('electricityPriceName').textContent = data.electricity_price.name;
                    } else {
                        document.getElementById('electricityPriceValue').textContent = '-';
                        document.getElementById('electricityPriceName').textContent = 'Nicht konfiguriert';
                    }
                } catch (error) {
                    console.error('Error loading sensor values:', error);
                }
            }

            // Load on page load
            loadSensorValues();

            // Auto-refresh every 5 seconds
            setInterval(loadSensorValues, 5000);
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
                padding: 30px;
                border-radius: 12px;
                box-shadow: 0 4px 6px rgba(0,0,0,0.1);
                margin-bottom: 20px;
                text-align: center;
            }
            .logo {
                font-size: 48px;
                margin-bottom: 10px;
            }
            h1 {
                color: #03a9f4;
                margin-bottom: 10px;
            }
            .nav {
                margin-top: 20px;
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
                <div class="logo">⚡</div>
                <h1>miniEMS - Konfiguration</h1>
                <div class="nav">
                    <a href="./">Hauptseite</a>
                    <a href="./config">Konfiguration</a>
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
                        <label for="gridPowerSensor">Grid Power Sensor</label>
                        <select id="gridPowerSensor" name="grid_power_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor, der angibt, welche Leistung das Netz gerade aufnimmt/einspeist (Power-Sensor)</small>
                    </div>

                    <div class="form-group">
                        <label for="pvPowerString1">PV Power String 1</label>
                        <select id="pvPowerString1" name="pv_power_string1">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor für PV-String 1 (Power-Sensor)</small>
                    </div>

                    <div class="form-group">
                        <label for="pvPowerString2">PV Power String 2</label>
                        <select id="pvPowerString2" name="pv_power_string2">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor für PV-String 2 (Power-Sensor, optional)</small>
                    </div>

                    <div class="form-group">
                        <label for="pvPowerString3">PV Power String 3</label>
                        <select id="pvPowerString3" name="pv_power_string3">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor für PV-String 3 (Power-Sensor, optional)</small>
                    </div>

                    <div class="form-group">
                        <label for="batteryPowerSensor">Battery Power Charge Sensor</label>
                        <select id="batteryPowerSensor" name="battery_power_sensor">
                            <option value="">-- Bitte wählen --</option>
                        </select>
                        <small>Sensor, der angibt, welche Ladung/Entladung an der Batterie stattfindet (Power-Sensor)</small>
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
                    // Load power sensors
                    const powerResponse = await fetch('./api/sensors/power');
                    const powerData = await powerResponse.json();
                    const gridSelect = document.getElementById('gridPowerSensor');
                    const pvString1Select = document.getElementById('pvPowerString1');
                    const pvString2Select = document.getElementById('pvPowerString2');
                    const pvString3Select = document.getElementById('pvPowerString3');
                    const batteryPowerSelect = document.getElementById('batteryPowerSensor');

                    powerData.sensors.forEach(sensor => {
                        const option1 = document.createElement('option');
                        option1.value = sensor.entity_id;
                        option1.textContent = `${sensor.name} (${sensor.entity_id})`;
                        gridSelect.appendChild(option1.cloneNode(true));

                        const option2 = document.createElement('option');
                        option2.value = sensor.entity_id;
                        option2.textContent = `${sensor.name} (${sensor.entity_id})`;
                        pvString1Select.appendChild(option2.cloneNode(true));

                        const option3 = document.createElement('option');
                        option3.value = sensor.entity_id;
                        option3.textContent = `${sensor.name} (${sensor.entity_id})`;
                        pvString2Select.appendChild(option3.cloneNode(true));

                        const option4 = document.createElement('option');
                        option4.value = sensor.entity_id;
                        option4.textContent = `${sensor.name} (${sensor.entity_id})`;
                        pvString3Select.appendChild(option4.cloneNode(true));

                        const option5 = document.createElement('option');
                        option5.value = sensor.entity_id;
                        option5.textContent = `${sensor.name} (${sensor.entity_id})`;
                        batteryPowerSelect.appendChild(option5.cloneNode(true));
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

                    if (config.grid_power_sensor) {
                        gridSelect.value = config.grid_power_sensor;
                    }
                    if (config.pv_power_string1) {
                        pvString1Select.value = config.pv_power_string1;
                    }
                    if (config.pv_power_string2) {
                        pvString2Select.value = config.pv_power_string2;
                    }
                    if (config.pv_power_string3) {
                        pvString3Select.value = config.pv_power_string3;
                    }
                    // Backward compatibility: if old pv_power_sensor exists, use it as string1
                    if (!config.pv_power_string1 && config.pv_power_sensor) {
                        pvString1Select.value = config.pv_power_sensor;
                    }
                    if (config.battery_power_sensor) {
                        batteryPowerSelect.value = config.battery_power_sensor;
                    }
                    if (config.battery_soc_sensor) {
                        socSelect.value = config.battery_soc_sensor;
                    }
                    if (config.electricity_price_sensor) {
                        electricityPriceSelect.value = config.electricity_price_sensor;
                    }
                } catch (error) {
                    console.error('Error loading sensors:', error);
                    showMessage('Fehler beim Laden der Sensoren', 'error');
                }
            }

            async function saveConfig(event) {
                event.preventDefault();
                const btn = document.getElementById('saveBtn');
                btn.disabled = true;
                btn.textContent = 'Speichere...';

                const formData = {
                    ha_api_token: document.getElementById('haApiToken').value,
                    grid_power_sensor: document.getElementById('gridPowerSensor').value,
                    pv_power_string1: document.getElementById('pvPowerString1').value,
                    pv_power_string2: document.getElementById('pvPowerString2').value,
                    pv_power_string3: document.getElementById('pvPowerString3').value,
                    battery_power_sensor: document.getElementById('batteryPowerSensor').value,
                    battery_soc_sensor: document.getElementById('batterySOCSensor').value,
                    electricity_price_sensor: document.getElementById('electricityPriceSensor').value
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


@app.get("/api/health")
async def health():
    """Health check endpoint"""
    return {"status": "ok", "service": "miniEMS"}


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
