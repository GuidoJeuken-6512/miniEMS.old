#!/usr/bin/env python3
"""
Database operations for miniEMS
"""

import os
import sqlite3
import datetime
from typing import Optional, List, Dict
from migrations import run_migrations, CURRENT_VERSION
from utils import detect_sensor_type, calculate_energy_difference
from const import DB_PATH, DATA_DIR


def init_database():
    """
    Initialize SQLite database and run migrations

    This function now uses the migration system to handle schema changes.
    All database schema changes should be done through migrations in migrations.py
    """
    db_path = DB_PATH
    os.makedirs(DATA_DIR, exist_ok=True)

    print(f"Initializing database at {db_path}")
    print(f"Current add-on version: {CURRENT_VERSION}")

    # Run all pending migrations
    try:
        run_migrations(target_version=CURRENT_VERSION)
        print(f"Database initialization completed")
    except Exception as e:
        print(f"Error during database migration: {e}")
        import traceback
        traceback.print_exc()
        raise


def save_energy_reading(grid_import_energy_kwh: Optional[float], grid_export_energy_kwh: Optional[float],
                         battery_charge_energy_kwh: Optional[float], battery_discharge_energy_kwh: Optional[float],
                         pv_energy_kwh: Optional[float], house_energy_kwh: Optional[float],
                         inverter_verluste_energy_kwh: Optional[float],
                         electricity_price: Optional[float], battery_soc: Optional[float],
                         grid_power_w: Optional[float] = None):
    """Save current energy reading to database (kWh, cumulative values)"""
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if grid_power_w column exists
        cursor.execute("PRAGMA table_info(energy_readings)")
        columns = [col[1] for col in cursor.fetchall()]
        has_grid_power = 'grid_power_w' in columns

        if has_grid_power:
            cursor.execute("""
                INSERT INTO energy_readings (timestamp, grid_import_energy_kwh, grid_export_energy_kwh,
                                            battery_charge_energy_kwh, battery_discharge_energy_kwh,
                                            pv_energy_kwh, house_energy_kwh, inverter_verluste_energy_kwh,
                                            electricity_price, battery_soc, grid_power_w)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (datetime.datetime.now().isoformat(), grid_import_energy_kwh, grid_export_energy_kwh,
                  battery_charge_energy_kwh, battery_discharge_energy_kwh, pv_energy_kwh, house_energy_kwh,
                  inverter_verluste_energy_kwh, electricity_price, battery_soc, grid_power_w))
        else:
            cursor.execute("""
                INSERT INTO energy_readings (timestamp, grid_import_energy_kwh, grid_export_energy_kwh,
                                            battery_charge_energy_kwh, battery_discharge_energy_kwh,
                                            pv_energy_kwh, house_energy_kwh, inverter_verluste_energy_kwh,
                                            electricity_price, battery_soc)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (datetime.datetime.now().isoformat(), grid_import_energy_kwh, grid_export_energy_kwh,
                  battery_charge_energy_kwh, battery_discharge_energy_kwh, pv_energy_kwh, house_energy_kwh,
                  inverter_verluste_energy_kwh, electricity_price, battery_soc))

        conn.commit()
        conn.close()
        print(f"Saved energy reading: grid_import={grid_import_energy_kwh}, grid_export={grid_export_energy_kwh}, pv={pv_energy_kwh}, battery_charge={battery_charge_energy_kwh}, battery_discharge={battery_discharge_energy_kwh}, house={house_energy_kwh}, inverter_verluste={inverter_verluste_energy_kwh}, price={electricity_price}, soc={battery_soc}, grid_power={grid_power_w}")
        return True
    except Exception as e:
        print(f"Error saving energy reading: {e}")
        import traceback
        traceback.print_exc()
        return False


def get_energy_readings(start_date: str, end_date: str) -> List[Dict]:
    """Get energy readings from database for date range"""
    try:
        db_path = "/data/energy_data.db"
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Handle date format - support both date strings and datetime strings
        start_query = start_date
        end_query = end_date
        if len(start_date) == 10:  # Date only (YYYY-MM-DD)
            start_query = start_date + "T00:00:00"
        if len(end_date) == 10:  # Date only (YYYY-MM-DD)
            end_query = end_date + "T23:59:59"

        cursor.execute("""
            SELECT * FROM energy_readings
            WHERE timestamp >= ? AND timestamp <= ?
            ORDER BY timestamp
        """, (start_query, end_query))

        rows = cursor.fetchall()
        conn.close()

        result = [dict(row) for row in rows]
        print(f"get_energy_readings: Found {len(result)} readings for {start_date} to {end_date}")
        return result
    except Exception as e:
        print(f"Error getting energy readings: {e}")
        return []


def calculate_daily_energy_flow(date: str, config=None) -> Dict:
    """
    Calculate daily energy flow for Sankey diagram
    Supports both cumulative (total) and daily reset sensors

    Returns:
        Dictionary with energy flows in kWh:
        {
            "grid_import_kwh": float,
            "grid_export_kwh": float,
            "solar_kwh": float,
            "battery_charge_kwh": float,
            "battery_discharge_kwh": float,
            "house_consumption_kwh": float,
            "additional_consumers": []  # For future expansion
        }
    """
    try:
        # Get start and end of day (extend range to detect day boundaries)
        start_date = f"{date}T00:00:00"
        end_date = f"{date}T23:59:59"

        # Get readings for the day, plus a bit before to detect resets
        import datetime
        try:
            date_obj = datetime.datetime.strptime(date, "%Y-%m-%d")
            prev_day = (date_obj - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
            extended_start = f"{prev_day}T23:00:00"  # Start from previous day evening
        except Exception:
            extended_start = start_date

        readings = get_energy_readings(extended_start, end_date)

        if not readings:
            return {
                "grid_import_kwh": 0.0,
                "grid_export_kwh": 0.0,
                "solar_kwh": 0.0,
                "battery_charge_kwh": 0.0,
                "battery_discharge_kwh": 0.0,
                "house_consumption_kwh": 0.0,
                "additional_consumers": []
            }

        # Filter readings for the requested day only
        day_readings = []
        for reading in readings:
            try:
                timestamp = reading.get("timestamp")
                if timestamp:
                    dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                    if dt.date().isoformat() == date:
                        day_readings.append(reading)
            except Exception:
                continue

        if not day_readings:
            return {
                "grid_import_kwh": 0.0,
                "grid_export_kwh": 0.0,
                "solar_kwh": 0.0,
                "battery_charge_kwh": 0.0,
                "battery_discharge_kwh": 0.0,
                "house_consumption_kwh": 0.0,
                "additional_consumers": []
            }

        # Get sensor types: use config if available, otherwise auto-detect
        from utils import get_sensor_type
        from config import load_config

        if config is None:
            config = load_config()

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
        pv_sensor_type = get_sensor_type(
            config.pv_energy_sensor_daily,
            config.pv_energy_sensor,
            readings,
            "pv_energy_kwh"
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
        house_sensor_type = get_sensor_type(
            config.house_energy_sensor_daily,
            config.house_energy_sensor,
            readings,
            "house_energy_kwh"
        )

        print(f"calculate_daily_energy_flow: Sensor types - Grid Import: {grid_import_sensor_type}, Grid Export: {grid_export_sensor_type}, PV: {pv_sensor_type}, Battery Charge: {battery_charge_sensor_type}, Battery Discharge: {battery_discharge_sensor_type}, House: {house_sensor_type}")

        # Get first and last reading of the day
        first_reading = day_readings[0]
        last_reading = day_readings[-1]

        # Find the reading just before the day (for daily sensors)
        prev_day_reading = None
        for reading in readings:
            try:
                timestamp = reading.get("timestamp")
                if timestamp:
                    dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                    if dt.date().isoformat() < date:
                        prev_day_reading = reading
                    else:
                        break
            except Exception:
                continue

        # Calculate differences with sensor type awareness - Grid Import
        grid_import_start = first_reading.get("grid_import_energy_kwh", 0) or 0
        grid_import_end = last_reading.get("grid_import_energy_kwh", 0) or 0

        # For daily sensors, use the end value directly (they reset to 0 at midnight)
        if grid_import_sensor_type == "daily":
            grid_import_kwh = grid_import_end
        else:
            grid_import_kwh = calculate_energy_difference(
                grid_import_start, grid_import_end, grid_import_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )

        # Calculate differences - Grid Export
        grid_export_start = first_reading.get("grid_export_energy_kwh", 0) or 0
        grid_export_end = last_reading.get("grid_export_energy_kwh", 0) or 0

        # For daily sensors, use the end value directly (they reset to 0 at midnight)
        if grid_export_sensor_type == "daily":
            grid_export_kwh = grid_export_end
        else:
            grid_export_kwh = calculate_energy_difference(
                grid_export_start, grid_export_end, grid_export_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )

        pv_energy_start = first_reading.get("pv_energy_kwh", 0) or 0
        pv_energy_end = last_reading.get("pv_energy_kwh", 0) or 0
        # For daily sensors, use the end value directly (they reset to 0 at midnight)
        if pv_sensor_type == "daily":
            solar_kwh = pv_energy_end
        else:
            solar_kwh = calculate_energy_difference(
                pv_energy_start, pv_energy_end, pv_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )

        battery_charge_start = first_reading.get("battery_charge_energy_kwh", 0) or 0
        battery_charge_end = last_reading.get("battery_charge_energy_kwh", 0) or 0
        # For daily sensors, use the end value directly (they reset to 0 at midnight)
        if battery_charge_sensor_type == "daily":
            battery_charge_kwh = battery_charge_end
        else:
            battery_charge_kwh = calculate_energy_difference(
                battery_charge_start, battery_charge_end, battery_charge_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )

        battery_discharge_start = first_reading.get("battery_discharge_energy_kwh", 0) or 0
        battery_discharge_end = last_reading.get("battery_discharge_energy_kwh", 0) or 0
        # For daily sensors, use the end value directly (they reset to 0 at midnight)
        if battery_discharge_sensor_type == "daily":
            battery_discharge_kwh = battery_discharge_end
        else:
            battery_discharge_kwh = calculate_energy_difference(
                battery_discharge_start, battery_discharge_end, battery_discharge_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )

        house_energy_start = first_reading.get("house_energy_kwh", 0) or 0
        house_energy_end = last_reading.get("house_energy_kwh", 0) or 0
        print(f"calculate_daily_energy_flow: house_energy_start={house_energy_start}, house_energy_end={house_energy_end}, house_sensor_type={house_sensor_type}")

        # For daily sensors (like "today" sensors), use the end value directly
        # They reset to 0 at midnight, so the end value is the total for the day
        if house_sensor_type == "daily":
            house_consumption_kwh = house_energy_end
            print(f"calculate_daily_energy_flow: Daily sensor detected, using end value: {house_consumption_kwh}")
        elif house_sensor_type == "total":
            house_consumption_kwh = calculate_energy_difference(
                house_energy_start, house_energy_end, house_sensor_type,
                first_reading.get("timestamp"), last_reading.get("timestamp")
            )
            print(f"calculate_daily_energy_flow: Total sensor, calculated difference: {house_consumption_kwh}")
        else:
            # Fallback: try to detect reset
            if prev_day_reading:
                prev_house = prev_day_reading.get("house_energy_kwh", 0) or 0
                if house_energy_start < prev_house * 0.5:
                    house_consumption_kwh = house_energy_end
                    print(f"calculate_daily_energy_flow: Reset detected, using end value: {house_consumption_kwh}")
                else:
                    house_consumption_kwh = house_energy_end - house_energy_start
                    print(f"calculate_daily_energy_flow: No reset, difference: {house_consumption_kwh}")
            else:
                house_consumption_kwh = house_energy_end - house_energy_start
                print(f"calculate_daily_energy_flow: No prev reading, difference: {house_consumption_kwh}")

        # Grid import/export are now separate values (already calculated above)

        result = {
            "grid_import_kwh": round(grid_import_kwh, 2),
            "grid_export_kwh": round(grid_export_kwh, 2),
            "solar_kwh": round(solar_kwh, 2),
            "battery_charge_kwh": round(battery_charge_kwh, 2),
            "battery_discharge_kwh": round(battery_discharge_kwh, 2),
            "house_consumption_kwh": round(house_consumption_kwh, 2),
            "additional_consumers": []  # For future expansion
        }
        print(f"calculate_daily_energy_flow: Final result for {date}: {result}")
        return result
    except Exception as e:
        print(f"Error calculating daily energy flow: {e}")
        import traceback
        traceback.print_exc()
        return {
            "grid_import_kwh": 0.0,
            "grid_export_kwh": 0.0,
            "solar_kwh": 0.0,
            "battery_charge_kwh": 0.0,
            "battery_discharge_kwh": 0.0,
            "house_consumption_kwh": 0.0,
            "additional_consumers": []
        }


def cleanup_old_data(retention_days: int) -> Dict:
    """
    Delete data older than retention_days from the database

    Args:
        retention_days: Number of days to keep data

    Returns:
        Dictionary with cleanup statistics
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Calculate cutoff date
        cutoff_date = datetime.datetime.now() - datetime.timedelta(days=retention_days)
        cutoff_iso = cutoff_date.isoformat()

        # Count records to be deleted
        cursor.execute("""
            SELECT COUNT(*) FROM energy_readings
            WHERE timestamp < ?
        """, (cutoff_iso,))
        count_before = cursor.fetchone()[0]

        # Delete old energy_readings
        cursor.execute("""
            DELETE FROM energy_readings
            WHERE timestamp < ?
        """, (cutoff_iso,))
        deleted_readings = cursor.rowcount

        # cost_calculations table removed - no longer needed

        conn.commit()
        conn.close()

        print(f"Housekeeping: Deleted {deleted_readings} energy readings older than {retention_days} days")

        return {
            "success": True,
            "retention_days": retention_days,
            "cutoff_date": cutoff_iso,
            "deleted_energy_readings": deleted_readings,
            "total_deleted": deleted_readings
        }
    except Exception as e:
        print(f"Error in cleanup_old_data: {e}")
        import traceback
        traceback.print_exc()
        return {
            "success": False,
            "error": str(e),
            "retention_days": retention_days
        }

