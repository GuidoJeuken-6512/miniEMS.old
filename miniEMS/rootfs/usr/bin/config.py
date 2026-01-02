#!/usr/bin/env python3
"""
Configuration management for miniEMS
"""

import os
import json
import subprocess
from pydantic import BaseModel
from typing import List, Optional
from const import (
    CONFIG_FILE_PATH, DATA_DIR, DEFAULT_UPDATE_INTERVAL, DEFAULT_COST_CALCULATION_INTERVAL,
    DEFAULT_DATA_RETENTION_DAYS, DEFAULT_PRICE_THRESHOLD, DEFAULT_BATTERY_STRATEGY_TYPE, DEFAULT_FEED_IN_TARIFF
)


class TimeSlot(BaseModel):
    """A time slot with start, end and price"""
    start: str  # HH:MM format
    end: str    # HH:MM format
    price: float  # €/kWh
    days: List[int] = [0, 1, 2, 3, 4, 5, 6]  # 0=Monday, 6=Sunday

    # Time and price validation removed - will be validated in utils.py


class ScheduleConfig(BaseModel):
    """Schedule configuration with multiple time slots"""
    time_slots: List[TimeSlot] = []


class SensorConfig(BaseModel):
    """Main configuration model - using energy sensors (kWh, cumulative)"""
    ha_api_token: str = ""
    grid_import_energy_sensor: str = ""  # Grid import energy (kWh, cumulative or daily reset)
    grid_import_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    grid_export_energy_sensor: str = ""  # Grid export energy (kWh, cumulative or daily reset)
    grid_export_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    pv_energy_sensor: str = ""  # PV energy (kWh, cumulative)
    pv_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    battery_charge_energy_sensor: str = ""  # Battery charge energy (kWh, cumulative)
    battery_charge_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    battery_discharge_energy_sensor: str = ""  # Battery discharge energy (kWh, cumulative)
    battery_discharge_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    house_energy_sensor: str = ""  # House consumption energy (kWh, cumulative)
    house_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    inverter_verluste_energy_sensor: str = ""  # Inverter losses energy (kWh, cumulative or daily reset)
    inverter_verluste_energy_sensor_daily: bool = False  # True if sensor resets daily, False for cumulative/total
    battery_soc_sensor: str = ""
    electricity_price_sensor: str = ""
    grid_power_sensor: str = ""  # Grid power sensor (W) - can be negative (export) or positive (import)
    pv_power_sensor: str = ""  # PV power sensor (W) - current PV production power
    load_power_sensor: str = ""  # Load/House power sensor (W) - current house consumption power
    feed_in_tariff: float = DEFAULT_FEED_IN_TARIFF  # €/kWh - Feed-in tariff for grid export
    battery_strategy_type: str = DEFAULT_BATTERY_STRATEGY_TYPE  # "threshold" or "schedule"
    price_threshold: float = DEFAULT_PRICE_THRESHOLD  # €/kWh
    charge_schedule: str = ""  # JSON string for backward compatibility
    schedule_config: str = ""  # JSON string for new schedule config
    update_interval: int = DEFAULT_UPDATE_INTERVAL  # seconds - for energy sensors
    cost_calculation_interval: int = DEFAULT_COST_CALCULATION_INTERVAL  # seconds - for power and price sensors
    data_retention_days: int = DEFAULT_DATA_RETENTION_DAYS  # Days to keep data (housekeeping)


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


def save_config(config: SensorConfig) -> bool:
    """Save configuration to file"""
    try:
        config_file = CONFIG_FILE_PATH
        config_data = {
            "ha_api_token": config.ha_api_token,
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

        os.makedirs(DATA_DIR, exist_ok=True)

        temp_file = config_file + ".tmp"
        with open(temp_file, "w") as f:
            json.dump(config_data, f, indent=4)

        os.replace(temp_file, config_file)

        try:
            os.sync()
        except Exception:
            pass

        print(f"Configuration saved successfully to {config_file}")
        print(f"Saved pv_power_sensor: {config.pv_power_sensor}")
        print(f"Saved load_power_sensor: {config.load_power_sensor}")
        return True
    except Exception as e:
        print(f"Error saving config: {e}")
        import traceback
        traceback.print_exc()
        return False


def load_config() -> SensorConfig:
    """Load configuration from file or bashio - using energy sensors (kWh, cumulative)"""
    config_file = CONFIG_FILE_PATH
    ha_api_token = ""
    grid_import_energy = ""
    grid_import_energy_daily = False
    grid_export_energy = ""
    grid_export_energy_daily = False
    pv_energy = ""
    pv_energy_daily = False
    battery_charge_energy = ""
    battery_charge_energy_daily = False
    battery_discharge_energy = ""
    battery_discharge_energy_daily = False
    house_energy = ""
    house_energy_daily = False
    inverter_verluste_energy = ""
    inverter_verluste_energy_daily = False
    battery_soc = ""
    electricity_price = ""
    grid_power = ""
    feed_in_tariff = DEFAULT_FEED_IN_TARIFF
    battery_strategy_type = DEFAULT_BATTERY_STRATEGY_TYPE
    price_threshold = DEFAULT_PRICE_THRESHOLD
    charge_schedule = ""
    schedule_config = ""
    update_interval = DEFAULT_UPDATE_INTERVAL
    cost_calculation_interval = DEFAULT_COST_CALCULATION_INTERVAL
    data_retention_days = DEFAULT_DATA_RETENTION_DAYS

    if os.path.exists(config_file):
        try:
            with open(config_file, "r") as f:
                file_config = json.load(f)
                ha_api_token = file_config.get("ha_api_token", "")
                # Load new energy sensor fields
                grid_import_energy = file_config.get("grid_import_energy_sensor", "")
                grid_import_energy_daily = file_config.get("grid_import_energy_sensor_daily", False)
                grid_export_energy = file_config.get("grid_export_energy_sensor", "")
                grid_export_energy_daily = file_config.get("grid_export_energy_sensor_daily", False)
                # Backward compatibility: if old grid_energy_sensor exists, use it as import
                if not grid_import_energy:
                    grid_import_energy = file_config.get("grid_energy_sensor", "")
                pv_energy = file_config.get("pv_energy_sensor", "")
                pv_energy_daily = file_config.get("pv_energy_sensor_daily", False)
                battery_charge_energy = file_config.get("battery_charge_energy_sensor", "")
                battery_charge_energy_daily = file_config.get("battery_charge_energy_sensor_daily", False)
                battery_discharge_energy = file_config.get("battery_discharge_energy_sensor", "")
                battery_discharge_energy_daily = file_config.get("battery_discharge_energy_sensor_daily", False)
                house_energy = file_config.get("house_energy_sensor", "")
                house_energy_daily = file_config.get("house_energy_sensor_daily", False)
                inverter_verluste_energy = file_config.get("inverter_verluste_energy_sensor", "")
                inverter_verluste_energy_daily = file_config.get("inverter_verluste_energy_sensor_daily", False)
                battery_soc = file_config.get("battery_soc_sensor", "")
                electricity_price = file_config.get("electricity_price_sensor", "")
                grid_power = file_config.get("grid_power_sensor", "")
                pv_power = file_config.get("pv_power_sensor", "")
                load_power = file_config.get("load_power_sensor", "")
                print(f"Loaded from file - pv_power: {pv_power}, load_power: {load_power}, grid_power: {grid_power}")
                feed_in_tariff = float(file_config.get("feed_in_tariff", DEFAULT_FEED_IN_TARIFF))
                battery_strategy_type = file_config.get("battery_strategy_type", DEFAULT_BATTERY_STRATEGY_TYPE)
                price_threshold = float(file_config.get("price_threshold", DEFAULT_PRICE_THRESHOLD))
                charge_schedule = file_config.get("charge_schedule", "")
                schedule_config = file_config.get("schedule_config", "")
                update_interval = int(file_config.get("update_interval", DEFAULT_UPDATE_INTERVAL))
                cost_calculation_interval = int(file_config.get("cost_calculation_interval", DEFAULT_COST_CALCULATION_INTERVAL))
                data_retention_days = int(file_config.get("data_retention_days", DEFAULT_DATA_RETENTION_DAYS))
                print(f"Configuration loaded from {config_file}")
        except Exception as e:
            print(f"Error loading config file: {e}")

    # Fallback to bashio config
    bashio_ha_api_token = get_bashio_config("ha_api_token", "")
    bashio_grid_import_energy = get_bashio_config("grid_import_energy_sensor", "")
    bashio_grid_import_energy_daily = get_bashio_config("grid_import_energy_sensor_daily", "false").lower() == "true"
    bashio_grid_export_energy = get_bashio_config("grid_export_energy_sensor", "")
    bashio_grid_export_energy_daily = get_bashio_config("grid_export_energy_sensor_daily", "false").lower() == "true"
    # Backward compatibility
    if not bashio_grid_import_energy:
        bashio_grid_import_energy = get_bashio_config("grid_energy_sensor", "")
    bashio_pv_energy = get_bashio_config("pv_energy_sensor", "")
    bashio_pv_energy_daily = get_bashio_config("pv_energy_sensor_daily", "false").lower() == "true"
    bashio_battery_charge_energy = get_bashio_config("battery_charge_energy_sensor", "")
    bashio_battery_charge_energy_daily = get_bashio_config("battery_charge_energy_sensor_daily", "false").lower() == "true"
    bashio_battery_discharge_energy = get_bashio_config("battery_discharge_energy_sensor", "")
    bashio_battery_discharge_energy_daily = get_bashio_config("battery_discharge_energy_sensor_daily", "false").lower() == "true"
    bashio_house_energy = get_bashio_config("house_energy_sensor", "")
    bashio_house_energy_daily = get_bashio_config("house_energy_sensor_daily", "false").lower() == "true"
    bashio_inverter_verluste_energy = get_bashio_config("inverter_verluste_energy_sensor", "")
    bashio_inverter_verluste_energy_daily = get_bashio_config("inverter_verluste_energy_sensor_daily", "false").lower() == "true"
    bashio_battery_soc = get_bashio_config("battery_soc_sensor", "")
    bashio_electricity_price = get_bashio_config("electricity_price_sensor", "")
    bashio_grid_power = get_bashio_config("grid_power_sensor", "")
    bashio_pv_power = get_bashio_config("pv_power_sensor", "")
    bashio_load_power = get_bashio_config("load_power_sensor", "")
    bashio_feed_in_tariff = get_bashio_config("feed_in_tariff", str(DEFAULT_FEED_IN_TARIFF))
    bashio_battery_strategy_type = get_bashio_config("battery_strategy_type", DEFAULT_BATTERY_STRATEGY_TYPE)
    bashio_price_threshold = get_bashio_config("price_threshold", str(DEFAULT_PRICE_THRESHOLD))
    bashio_charge_schedule = get_bashio_config("charge_schedule", "")
    bashio_schedule_config = get_bashio_config("schedule_config", "")
    bashio_update_interval = get_bashio_config("update_interval", str(DEFAULT_UPDATE_INTERVAL))
    bashio_cost_calculation_interval = get_bashio_config("cost_calculation_interval", str(DEFAULT_COST_CALCULATION_INTERVAL))
    bashio_data_retention_days = get_bashio_config("data_retention_days", str(DEFAULT_DATA_RETENTION_DAYS))

    # Use file values if available, otherwise use bashio values
    if not ha_api_token and bashio_ha_api_token:
        ha_api_token = bashio_ha_api_token
    if not grid_import_energy and bashio_grid_import_energy:
        grid_import_energy = bashio_grid_import_energy
        grid_import_energy_daily = bashio_grid_import_energy_daily
    if not grid_export_energy and bashio_grid_export_energy:
        grid_export_energy = bashio_grid_export_energy
        grid_export_energy_daily = bashio_grid_export_energy_daily
    if not pv_energy and bashio_pv_energy:
        pv_energy = bashio_pv_energy
        pv_energy_daily = bashio_pv_energy_daily
    if not battery_charge_energy and bashio_battery_charge_energy:
        battery_charge_energy = bashio_battery_charge_energy
        battery_charge_energy_daily = bashio_battery_charge_energy_daily
    if not battery_discharge_energy and bashio_battery_discharge_energy:
        battery_discharge_energy = bashio_battery_discharge_energy
        battery_discharge_energy_daily = bashio_battery_discharge_energy_daily
    if not house_energy and bashio_house_energy:
        house_energy = bashio_house_energy
        house_energy_daily = bashio_house_energy_daily
    if not inverter_verluste_energy and bashio_inverter_verluste_energy:
        inverter_verluste_energy = bashio_inverter_verluste_energy
        inverter_verluste_energy_daily = bashio_inverter_verluste_energy_daily
    if not battery_soc and bashio_battery_soc:
        battery_soc = bashio_battery_soc
    if not electricity_price and bashio_electricity_price:
        electricity_price = bashio_electricity_price
    if not grid_power and bashio_grid_power:
        grid_power = bashio_grid_power
        print(f"Using bashio grid_power: {grid_power}")
    if not pv_power and bashio_pv_power:
        pv_power = bashio_pv_power
        print(f"Using bashio pv_power: {pv_power}")
    if not load_power and bashio_load_power:
        load_power = bashio_load_power
        print(f"Using bashio load_power: {load_power}")

    print(f"Final values - pv_power: {pv_power}, load_power: {load_power}, grid_power: {grid_power}")
    print(f"Creating SensorConfig with - pv_power_sensor: '{pv_power}', load_power_sensor: '{load_power}', grid_power_sensor: '{grid_power}'")
    if bashio_feed_in_tariff:
        try:
            feed_in_tariff = float(bashio_feed_in_tariff)
        except (ValueError, TypeError):
            feed_in_tariff = DEFAULT_FEED_IN_TARIFF
    if not battery_strategy_type or battery_strategy_type == "threshold":
        if bashio_battery_strategy_type:
            battery_strategy_type = bashio_battery_strategy_type
    try:
        if bashio_price_threshold:
            price_threshold = float(bashio_price_threshold)
    except (ValueError, TypeError):
        pass
    if not charge_schedule and bashio_charge_schedule:
        charge_schedule = bashio_charge_schedule
    if not schedule_config and bashio_schedule_config:
        schedule_config = bashio_schedule_config
    try:
        if bashio_update_interval:
            update_interval = int(bashio_update_interval)
        if bashio_cost_calculation_interval:
            try:
                cost_calculation_interval = int(bashio_cost_calculation_interval)
            except (ValueError, TypeError):
                cost_calculation_interval = DEFAULT_COST_CALCULATION_INTERVAL
    except (ValueError, TypeError):
        pass
    try:
        if bashio_data_retention_days:
            data_retention_days = int(bashio_data_retention_days)
    except (ValueError, TypeError):
        pass

    # Clean up old config file if it exists (remove old power sensor fields and old grid_energy_sensor)
    if os.path.exists(config_file):
        try:
            with open(config_file, "r") as f:
                old_config = json.load(f)

            # Check if old fields exist
            # Note: pv_power_sensor is now a valid field, only old multi-string variants are removed
            old_fields = ["pv_power_string1", "pv_power_string2", "pv_power_string3", "battery_power_sensor", "grid_energy_sensor"]
            has_old_fields = any(field in old_config for field in old_fields)

            if has_old_fields:
                print("Old sensor fields detected in config. Cleaning up...")
                # Remove old fields
                for field in old_fields:
                    old_config.pop(field, None)
                # Save cleaned config
                temp_file = config_file + ".tmp"
                with open(temp_file, "w") as f:
                    json.dump(old_config, f, indent=4)
                os.replace(temp_file, config_file)
                print("Config file cleaned successfully")
        except Exception as e:
            print(f"Error cleaning config file: {e}")

    # Auto-detect sensor types based on sensor names (if "today" in name, likely daily)
    # This is a fallback if not explicitly configured
    if not grid_import_energy_daily and "today" in grid_import_energy.lower():
        grid_import_energy_daily = True
    if not grid_export_energy_daily and "today" in grid_export_energy.lower():
        grid_export_energy_daily = True
    if not pv_energy_daily and "today" in pv_energy.lower():
        pv_energy_daily = True
    if not battery_charge_energy_daily and "today" in battery_charge_energy.lower():
        battery_charge_energy_daily = True
    if not battery_discharge_energy_daily and "today" in battery_discharge_energy.lower():
        battery_discharge_energy_daily = True
    if not house_energy_daily and "today" in house_energy.lower():
        house_energy_daily = True
    if not inverter_verluste_energy_daily and "today" in inverter_verluste_energy.lower():
        inverter_verluste_energy_daily = True

    # If we loaded values from bashio but file doesn't exist, save them to file
    if not os.path.exists(config_file) and (ha_api_token or grid_import_energy or grid_export_energy or pv_energy or battery_charge_energy or battery_discharge_energy or house_energy or inverter_verluste_energy or battery_soc or electricity_price or grid_power or pv_power or load_power):
        print("Config file not found, but bashio has values. Saving to file...")
        config = SensorConfig(
            ha_api_token=ha_api_token,
            grid_import_energy_sensor=grid_import_energy,
            grid_import_energy_sensor_daily=grid_import_energy_daily,
            grid_export_energy_sensor=grid_export_energy,
            grid_export_energy_sensor_daily=grid_export_energy_daily,
            pv_energy_sensor=pv_energy,
            pv_energy_sensor_daily=pv_energy_daily,
            battery_charge_energy_sensor=battery_charge_energy,
            battery_charge_energy_sensor_daily=battery_charge_energy_daily,
            battery_discharge_energy_sensor=battery_discharge_energy,
            battery_discharge_energy_sensor_daily=battery_discharge_energy_daily,
            house_energy_sensor=house_energy,
            house_energy_sensor_daily=house_energy_daily,
            inverter_verluste_energy_sensor=inverter_verluste_energy,
            inverter_verluste_energy_sensor_daily=inverter_verluste_energy_daily,
            battery_soc_sensor=battery_soc,
            electricity_price_sensor=electricity_price,
            grid_power_sensor=grid_power,
            pv_power_sensor=pv_power,
            load_power_sensor=load_power,
            feed_in_tariff=feed_in_tariff,
            battery_strategy_type=battery_strategy_type,
            price_threshold=price_threshold,
            charge_schedule=charge_schedule,
            schedule_config=schedule_config,
            update_interval=update_interval,
            cost_calculation_interval=cost_calculation_interval,
            data_retention_days=data_retention_days
        )
        save_config(config)

    return SensorConfig(
        ha_api_token=ha_api_token,
        grid_import_energy_sensor=grid_import_energy,
        grid_import_energy_sensor_daily=grid_import_energy_daily,
        grid_export_energy_sensor=grid_export_energy,
        grid_export_energy_sensor_daily=grid_export_energy_daily,
        pv_energy_sensor=pv_energy,
        pv_energy_sensor_daily=pv_energy_daily,
        battery_charge_energy_sensor=battery_charge_energy,
        battery_charge_energy_sensor_daily=battery_charge_energy_daily,
        battery_discharge_energy_sensor=battery_discharge_energy,
        battery_discharge_energy_sensor_daily=battery_discharge_energy_daily,
        house_energy_sensor=house_energy,
        house_energy_sensor_daily=house_energy_daily,
        inverter_verluste_energy_sensor=inverter_verluste_energy,
        inverter_verluste_energy_sensor_daily=inverter_verluste_energy_daily,
        battery_soc_sensor=battery_soc,
        electricity_price_sensor=electricity_price,
        grid_power_sensor=grid_power,
        pv_power_sensor=pv_power,
        load_power_sensor=load_power,
        feed_in_tariff=feed_in_tariff,
        battery_strategy_type=battery_strategy_type,
        price_threshold=price_threshold,
        charge_schedule=charge_schedule,
        schedule_config=schedule_config,
        update_interval=update_interval,
        cost_calculation_interval=cost_calculation_interval,
        data_retention_days=data_retention_days
    )

