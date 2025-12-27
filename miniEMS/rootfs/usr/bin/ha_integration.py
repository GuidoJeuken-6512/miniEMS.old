#!/usr/bin/env python3
"""
Home Assistant integration functions
"""

import os
import datetime
import requests
from typing import Optional
from config import SensorConfig, load_config


def get_ha_token() -> str:
    """Get Home Assistant API token"""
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

    return token


def get_ha_headers() -> dict:
    """Get headers for HA API requests"""
    token = get_ha_token()
    if not token:
        return {}

    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }


def get_sensor_value(entity_id: str) -> dict:
    """Get current value of a sensor"""
    try:
        # Try Supervisor API first (most reliable in add-on context)
        api_urls = [
            f"http://supervisor/core/api/states/{entity_id}",
            f"http://homeassistant:8123/api/states/{entity_id}",
            f"http://172.30.32.2:8123/api/states/{entity_id}"
        ]

        headers = get_ha_headers()
        if not headers:
            return {"entity_id": entity_id, "available": False}

        for api_url in api_urls:
            try:
                response = requests.get(api_url, headers=headers, timeout=10)
                if response.status_code == 200:
                    state = response.json()
                    return {
                        "entity_id": entity_id,
                        "name": state.get("attributes", {}).get("friendly_name", entity_id),
                        "state": state.get("state", ""),
                        "unit": state.get("attributes", {}).get("unit_of_measurement", ""),
                        "last_changed": state.get("last_changed", ""),
                        "available": True
                    }
            except Exception:
                continue

        return {"entity_id": entity_id, "available": False}
    except Exception as e:
        print(f"Error getting sensor value: {e}")
        return {"entity_id": entity_id, "available": False}


def get_sensors_from_ha(filter_type: Optional[str] = None) -> list:
    """Get all sensors from Home Assistant API"""
    try:
        api_urls = [
            "http://homeassistant:8123/api/states",
            "http://172.30.32.2:8123/api/states",
            "http://supervisor/core/api/states"
        ]

        headers = get_ha_headers()
        if not headers:
            print("Warning: No token found. Please configure 'ha_api_token' in addon options with a Long-Lived Access Token from Home Assistant.")
            return []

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
            error_msg = f"API error: {response.status_code if response else 'No response'}"
            print(error_msg)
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
                    if filter_type == "energy":
                        # Filter for energy sensors (kWh, cumulative)
                        unit = state.get("attributes", {}).get("unit_of_measurement", "").lower()
                        if "kwh" in unit or "energy" in entity_id.lower():
                            sensors.append({
                                "entity_id": entity_id,
                                "name": state.get("attributes", {}).get("friendly_name", entity_id),
                                "state": state.get("state", "")
                            })
                    elif filter_type == "power":
                        # Filter for power sensors (W, kW)
                        unit = state.get("attributes", {}).get("unit_of_measurement", "").lower()
                        if "power" in entity_id.lower() or "w" in unit or "kw" in unit:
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


def generate_sensor_entity_id(scenario: str, metric: str, period: str, comparison_type: str) -> str:
    """Generate sensor entity ID according to naming convention"""
    if comparison_type == "savings":
        return f"sensor.miniems_cost_savings_{scenario}_{metric}_{period}"
    elif comparison_type == "with":
        return f"sensor.miniems_cost_with_{scenario}_{metric}_{period}"
    elif comparison_type == "without":
        return f"sensor.miniems_cost_without_{scenario}_{metric}_{period}"
    else:
        return f"sensor.miniems_cost_{scenario}_{metric}_{period}"


def update_ha_sensor(entity_id: str, value: float, friendly_name: str, scenario: str, metric: str, period: str) -> bool:
    """Update or create Home Assistant sensor"""
    try:
        headers = get_ha_headers()
        if not headers:
            # Don't log warning for every sensor update attempt - too noisy
            return False

        # Try Supervisor API first (most reliable in add-on context)
        api_urls = [
            f"http://supervisor/core/api/states/{entity_id}",
            f"http://homeassistant:8123/api/states/{entity_id}",
            f"http://172.30.32.2:8123/api/states/{entity_id}"
        ]

        state_data = {
            "state": str(value),
            "attributes": {
                "unit_of_measurement": "€",
                "friendly_name": friendly_name,
                "device_class": "monetary",
                "state_class": "total_increasing",  # Required for statistics in Home Assistant
                "last_update": datetime.datetime.now().isoformat(),
                "scenario": scenario,
                "metric": metric,
                "period": period
            }
        }

        for api_url in api_urls:
            try:
                response = requests.post(api_url, headers=headers, json=state_data, timeout=10)
                if response.status_code in [200, 201]:
                    return True
                # Don't log 401/403 errors - they're expected if token is missing/invalid
                # and we don't want to spam the logs
            except Exception:
                # Silently continue to next URL
                continue

        return False
    except Exception:
        # Don't log every error to reduce noise
        return False


def update_all_cost_sensors():
    """Calculate and update all cost sensors for different periods"""
    from config import load_config
    from cost_calculation import calculate_energy_costs
    import datetime

    config = load_config()
    scenario = "batterie"
    metric = "grid_load"

    now = datetime.datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    today_end = now.isoformat()

    # Week start (Monday)
    week_start = now - datetime.timedelta(days=now.weekday())
    week_start = week_start.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()

    # Month start
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()

    # Calculate for today
    today_costs = calculate_energy_costs(today_start, today_end, f"{scenario}_{metric}", config)

    # Calculate for week
    week_costs = calculate_energy_costs(week_start, today_end, f"{scenario}_{metric}", config)

    # Calculate for month
    month_costs = calculate_energy_costs(month_start, today_end, f"{scenario}_{metric}", config)

    # Update sensors
    periods = [
        ("today", today_costs, "heute"),
        ("week", week_costs, "diese Woche"),
        ("month", month_costs, "dieser Monat")
    ]

    for period, costs, period_name in periods:
        # With battery
        entity_id = generate_sensor_entity_id(scenario, metric, period, "with")
        friendly_name = f"miniEMS Kosten mit Batterie Grid Load ({period_name})"
        update_ha_sensor(entity_id, costs["cost_with_strategy"], friendly_name, f"{scenario}_{metric}", metric, period)

        # Without battery
        entity_id = generate_sensor_entity_id(scenario, metric, period, "without")
        friendly_name = f"miniEMS Kosten ohne Batterie Grid Load ({period_name})"
        update_ha_sensor(entity_id, costs["cost_without_strategy"], friendly_name, f"{scenario}_{metric}", metric, period)

        # Savings
        entity_id = generate_sensor_entity_id(scenario, metric, period, "savings")
        friendly_name = f"miniEMS Kosten Ersparnis Batterie Grid Load ({period_name})"
        update_ha_sensor(entity_id, costs["savings"], friendly_name, f"{scenario}_{metric}", metric, period)



