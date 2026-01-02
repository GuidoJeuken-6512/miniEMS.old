#!/usr/bin/env python3
"""
Cost calculation logic for miniEMS
Calculates energy costs based on power sensors for precise dynamic pricing
"""

import datetime
import sqlite3
from typing import Dict, Optional
from const import DB_PATH


# Store previous reading for delta calculation
_prev_reading = None


def calculate_cost_increment(grid_power_w: float, electricity_price: float, feed_in_tariff: float, update_interval: int) -> Optional[Dict]:
    """
    Calculate cost increment for current update interval based on power sensor

    Args:
        grid_power_w: Current grid power in Watts (positive = import, negative = export)
        electricity_price: Current electricity price (€/kWh or Cent/kWh)
        feed_in_tariff: Feed-in tariff for export (€/kWh)
        update_interval: Update interval in seconds

    Returns:
        Dict with cost increment details or None on error
    """
    global _prev_reading

    try:
        # Convert price to €/kWh if needed
        price_eur = electricity_price
        if price_eur > 1.0:  # Likely in Cent
            price_eur = price_eur / 100.0

        # Get current timestamp
        current_timestamp = datetime.datetime.now().isoformat()

        # Calculate time difference
        if _prev_reading is None:
            # First reading: use update_interval
            time_diff_seconds = update_interval
            prev_timestamp = current_timestamp
        else:
            # Calculate actual time difference
            try:
                prev_timestamp = _prev_reading.get("timestamp")
                prev_dt = datetime.datetime.fromisoformat(prev_timestamp.replace('Z', '+00:00'))
                curr_dt = datetime.datetime.fromisoformat(current_timestamp.replace('Z', '+00:00'))
                time_diff_seconds = (curr_dt - prev_dt).total_seconds()
                # Use update_interval as fallback if time diff is unreasonable
                if time_diff_seconds <= 0 or time_diff_seconds > update_interval * 2:
                    time_diff_seconds = update_interval
            except Exception:
                time_diff_seconds = update_interval

        time_diff_hours = time_diff_seconds / 3600.0

        # Calculate energy in kWh
        # grid_power > 0 = Import, grid_power < 0 = Export
        grid_import_w = max(0, grid_power_w)
        grid_export_w = max(0, -grid_power_w)

        grid_import_kwh = (grid_import_w / 1000.0) * time_diff_hours
        grid_export_kwh = (grid_export_w / 1000.0) * time_diff_hours

        # Calculate costs
        cost_import_eur = grid_import_kwh * price_eur
        revenue_export_eur = grid_export_kwh * feed_in_tariff
        net_cost_eur = cost_import_eur - revenue_export_eur

        # Save to database
        result = save_cost_reading(
            current_timestamp,
            grid_import_kwh,
            grid_export_kwh,
            cost_import_eur,
            revenue_export_eur,
            net_cost_eur,
            price_eur,
            feed_in_tariff
        )

        # Update previous reading
        _prev_reading = {
            "timestamp": current_timestamp,
            "grid_power_w": grid_power_w
        }

        return result

    except Exception as e:
        print(f"Error in calculate_cost_increment: {e}")
        import traceback
        traceback.print_exc()
        return None


def save_cost_reading(timestamp: str, grid_import_kwh: float, grid_export_kwh: float,
                     cost_import_eur: float, revenue_export_eur: float, net_cost_eur: float,
                     electricity_price_eur_per_kwh: float, feed_in_tariff_eur_per_kwh: float) -> bool:
    """
    Save cost increment to database

    Returns:
        True if successful, False otherwise
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        cursor.execute("""
            INSERT INTO energy_costs (timestamp, grid_import_kwh, grid_export_kwh,
                                     cost_import_eur, revenue_export_eur, net_cost_eur,
                                     electricity_price_eur_per_kwh, feed_in_tariff_eur_per_kwh)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """, (timestamp, grid_import_kwh, grid_export_kwh,
              cost_import_eur, revenue_export_eur, net_cost_eur,
              electricity_price_eur_per_kwh, feed_in_tariff_eur_per_kwh))

        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"Error saving cost reading: {e}")
        import traceback
        traceback.print_exc()
        return False


def calculate_accumulated_costs(start_date: str, end_date: str) -> Dict:
    """
    Calculate accumulated costs for given period

    Args:
        start_date: Start date (ISO format)
        end_date: End date (ISO format)

    Returns:
        Dict with daily, monthly, and total costs
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Handle date format
        start_query = start_date
        end_query = end_date
        if len(start_date) == 10:  # Date only (YYYY-MM-DD)
            start_query = start_date + "T00:00:00"
        if len(end_date) == 10:  # Date only (YYYY-MM-DD)
            end_query = end_date + "T23:59:59"

        # Get all cost readings for period
        cursor.execute("""
            SELECT * FROM energy_costs
            WHERE timestamp >= ? AND timestamp <= ?
            ORDER BY timestamp
        """, (start_query, end_query))

        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return {
                "total_cost_import_eur": 0.0,
                "total_revenue_export_eur": 0.0,
                "total_net_cost_eur": 0.0,
                "total_grid_import_kwh": 0.0,
                "total_grid_export_kwh": 0.0
            }

        # Sum all values
        total_cost_import = sum(row["cost_import_eur"] or 0 for row in rows)
        total_revenue_export = sum(row["revenue_export_eur"] or 0 for row in rows)
        total_net_cost = sum(row["net_cost_eur"] or 0 for row in rows)
        total_grid_import = sum(row["grid_import_kwh"] or 0 for row in rows)
        total_grid_export = sum(row["grid_export_kwh"] or 0 for row in rows)

        return {
            "total_cost_import_eur": round(total_cost_import, 2),
            "total_revenue_export_eur": round(total_revenue_export, 2),
            "total_net_cost_eur": round(total_net_cost, 2),
            "total_grid_import_kwh": round(total_grid_import, 4),
            "total_grid_export_kwh": round(total_grid_export, 4),
            "data_points": len(rows)
        }

    except Exception as e:
        print(f"Error calculating accumulated costs: {e}")
        import traceback
        traceback.print_exc()
        return {
            "total_cost_import_eur": 0.0,
            "total_revenue_export_eur": 0.0,
            "total_net_cost_eur": 0.0,
            "total_grid_import_kwh": 0.0,
            "total_grid_export_kwh": 0.0,
            "data_points": 0
        }


def get_daily_costs(date: str) -> Dict:
    """Get costs for a specific day"""
    start_date = date + "T00:00:00"
    end_date = date + "T23:59:59"
    return calculate_accumulated_costs(start_date, end_date)


def get_monthly_costs(year: int, month: int) -> Dict:
    """Get costs for a specific month"""
    start_date = f"{year}-{month:02d}-01T00:00:00"
    # Get last day of month
    if month == 12:
        end_date = f"{year}-12-31T23:59:59"
    else:
        next_month = datetime.date(year, month + 1, 1)
        last_day = next_month - datetime.timedelta(days=1)
        end_date = f"{year}-{month:02d}-{last_day.day:02d}T23:59:59"
    return calculate_accumulated_costs(start_date, end_date)


def get_total_costs() -> Dict:
    """Get total costs from all time"""
    return calculate_accumulated_costs("1970-01-01", "2099-12-31")

