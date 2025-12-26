#!/usr/bin/env python3
"""
Cost calculation logic for miniEMS
"""

import datetime
from typing import Dict, List
from database import get_energy_readings
from config import SensorConfig
from utils import should_charge_battery, detect_sensor_type, calculate_energy_difference


def calculate_energy_costs(start_date: str, end_date: str, scenario: str, config: SensorConfig) -> Dict:
    """
    Calculate energy costs for given period and scenario - USING ENERGY SENSORS

    This function supports both:
    - Cumulative (total) sensors: Values continuously increase
    - Daily reset sensors: Values reset to 0 at day boundary

    Automatically detects sensor type and handles accordingly.
    """
    readings = get_energy_readings(start_date, end_date)

    print(f"Cost calculation: Found {len(readings)} readings for period {start_date} to {end_date}")

    if not readings or len(readings) < 2:
        print(f"Cost calculation: Not enough readings ({len(readings) if readings else 0}), returning zero costs")
        return {
            "cost_with_strategy": 0.0,
            "cost_without_strategy": 0.0,
            "savings": 0.0,
            "data_points": []
        }

    # Get sensor types: use config if available, otherwise auto-detect
    from utils import get_sensor_type
    
    grid_import_sensor_type = get_sensor_type(
        config.grid_import_energy_sensor_daily,
        config.grid_import_energy_sensor,
        readings,
        "grid_import_energy_kwh"
    )
    grid_export_sensor_type = get_sensor_type(
        config.grid_export_energy_sensor_daily,
        config.grid_export_energy_sensor,
        readings,
        "grid_export_energy_kwh"
    )
    battery_charge_sensor_type = get_sensor_type(
        config.battery_charge_energy_sensor_daily,
        config.battery_charge_energy_sensor,
        readings,
        "battery_charge_energy_kwh"
    )
    battery_discharge_sensor_type = get_sensor_type(
        config.battery_discharge_energy_sensor_daily,
        config.battery_discharge_energy_sensor,
        readings,
        "battery_discharge_energy_kwh"
    )

    print(f"Cost calculation sensor types - Grid Import: {grid_import_sensor_type}, Grid Export: {grid_export_sensor_type}, Battery Charge: {battery_charge_sensor_type}, Battery Discharge: {battery_discharge_sensor_type}")

    cost_with = 0.0
    cost_without = 0.0
    data_points = []

    prev_reading = None

    for reading in readings:
        if prev_reading is None:
            prev_reading = reading
            continue

        price = reading.get("electricity_price")
        timestamp = reading.get("timestamp")
        prev_timestamp = prev_reading.get("timestamp")

        if price is None:
            prev_reading = reading
            continue

        # Convert price to €/kWh
        price_eur = price
        if price > 1.0:  # Likely in Cent
            price_eur = price / 100.0

        # Calculate energy differences with sensor type awareness
        # Grid Import
        grid_import_prev = prev_reading.get("grid_import_energy_kwh", 0) or 0
        grid_import_curr = reading.get("grid_import_energy_kwh", 0) or 0
        grid_import_kwh = calculate_energy_difference(
            grid_import_prev, grid_import_curr, grid_import_sensor_type,
            prev_timestamp, timestamp
        )

        # Grid Export
        grid_export_prev = prev_reading.get("grid_export_energy_kwh", 0) or 0
        grid_export_curr = reading.get("grid_export_energy_kwh", 0) or 0
        grid_export_kwh = calculate_energy_difference(
            grid_export_prev, grid_export_curr, grid_export_sensor_type,
            prev_timestamp, timestamp
        )

        # Battery charge/discharge
        battery_charge_prev = prev_reading.get("battery_charge_energy_kwh", 0) or 0
        battery_charge_curr = reading.get("battery_charge_energy_kwh", 0) or 0
        battery_charge_diff = calculate_energy_difference(
            battery_charge_prev, battery_charge_curr, battery_charge_sensor_type,
            prev_timestamp, timestamp
        )

        battery_discharge_prev = prev_reading.get("battery_discharge_energy_kwh", 0) or 0
        battery_discharge_curr = reading.get("battery_discharge_energy_kwh", 0) or 0
        battery_discharge_diff = calculate_energy_difference(
            battery_discharge_prev, battery_discharge_curr, battery_discharge_sensor_type,
            prev_timestamp, timestamp
        )

        # Strategy A: With battery (actual costs)
        # Grid import includes battery charging
        cost_with += grid_import_kwh * price_eur

        # Strategy B: Without battery (hypothetical costs)
        # Remove battery charging (would not charge from grid)
        # Add battery discharging (would need to import instead)
        net_import_without_battery_kwh = (
            grid_import_kwh
            - battery_charge_diff  # Would not charge from grid
            + battery_discharge_diff  # Would need to import instead
        )
        cost_without += max(0, net_import_without_battery_kwh) * price_eur

        data_points.append({
            "timestamp": timestamp,
            "cost_with": round(cost_with, 2),
            "cost_without": round(cost_without, 2),
            "grid_import_kwh": round(grid_import_kwh, 4),
            "battery_charge_kwh": round(battery_charge_diff, 4),
            "battery_discharge_kwh": round(battery_discharge_diff, 4),
            "price": round(price_eur, 4)
        })

        prev_reading = reading

    savings = cost_without - cost_with

    return {
        "cost_with_strategy": round(cost_with, 2),
        "cost_without_strategy": round(cost_without, 2),
        "savings": round(savings, 2),
        "data_points": data_points
    }

