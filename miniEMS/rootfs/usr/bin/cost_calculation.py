#!/usr/bin/env python3
"""
Cost calculation logic for miniEMS
Calculates energy costs based on power sensors for precise dynamic pricing
"""

import datetime
import sqlite3
from typing import Dict, Optional, Tuple
from const import DB_PATH


# Store previous reading for delta calculation
_prev_reading = None
_initialized = False  # Track if we have a valid previous reading


def load_last_reading_from_db() -> Optional[Dict]:
    """
    Load the last cost reading from database to initialize _prev_reading after restart

    Returns:
        Dict with timestamp and grid_power_w, or None if not found
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Get the most recent reading from energy_costs table
        # We need to reconstruct grid_power_w from grid_import_kwh and grid_export_kwh
        # and the time difference
        cursor.execute("""
            SELECT timestamp, grid_import_kwh, grid_export_kwh
            FROM energy_costs
            ORDER BY timestamp DESC
            LIMIT 1
        """)

        row = cursor.fetchone()
        conn.close()

        if row:
            # We can't perfectly reconstruct grid_power_w, but we can estimate
            # For initialization, we'll use 0 as a safe default
            # The actual calculation will start with the second reading
            return {
                "timestamp": row["timestamp"],
                "grid_power_w": 0.0  # Safe default, will be updated on first real reading
            }
        return None
    except Exception as e:
        print(f"Error loading last reading from DB: {e}")
        return None


def initialize_prev_reading():
    """Initialize _prev_reading from database on startup"""
    global _prev_reading, _initialized
    if not _initialized:
        _prev_reading = load_last_reading_from_db()
        _initialized = True
        if _prev_reading:
            print(f"Initialized previous reading from DB: {_prev_reading['timestamp']}")
        else:
            print("No previous reading found in DB, will skip first calculation")


def validate_values(grid_power_w: float, electricity_price: float) -> Tuple[bool, str]:
    """
    Validate input values for reasonableness

    Returns:
        (is_valid, error_message)
    """
    # Check for None or invalid types
    if grid_power_w is None or electricity_price is None:
        return False, "Grid power or electricity price is None"

    # Check for NaN or infinite values
    import math
    if math.isnan(grid_power_w) or math.isinf(grid_power_w):
        return False, f"Grid power is NaN or infinite: {grid_power_w}"
    if math.isnan(electricity_price) or math.isinf(electricity_price):
        return False, f"Electricity price is NaN or infinite: {electricity_price}"

    # Check for reasonable power range (e.g., -20kW to +20kW for residential)
    if abs(grid_power_w) > 20000:
        return False, f"Grid power out of reasonable range: {grid_power_w}W"

    # Check for reasonable price range (e.g., 0.01 to 1.0 €/kWh or 1 to 100 Cent/kWh)
    if electricity_price < 0 or electricity_price > 100:
        return False, f"Electricity price out of reasonable range: {electricity_price}"

    return True, ""


def calculate_cost_increment(grid_power_w: float, electricity_price: float, feed_in_tariff: float, update_interval: int, timestamp: Optional[str] = None) -> Optional[Dict]:
    """
    Calculate cost increment for current update interval based on power sensor
    Robust against restarts, null values, and large deltas

    Args:
        grid_power_w: Current grid power in Watts (positive = import, negative = export)
        electricity_price: Current electricity price (€/kWh or Cent/kWh)
        feed_in_tariff: Feed-in tariff for export (€/kWh)
        update_interval: Update interval in seconds

    Returns:
        Dict with cost increment details or None on error
    """
    global _prev_reading, _initialized

    try:
        # Initialize from DB if not done yet
        if not _initialized:
            initialize_prev_reading()

        # Validate input values
        is_valid, error_msg = validate_values(grid_power_w, electricity_price)
        if not is_valid:
            print(f"Validation failed: {error_msg}, skipping calculation")
            return None

        # Convert price to €/kWh if needed
        price_eur = electricity_price
        if price_eur > 1.0:  # Likely in Cent
            price_eur = price_eur / 100.0

        # Use provided timestamp or create new one
        if timestamp:
            current_timestamp = timestamp
        else:
            current_timestamp = datetime.datetime.now().isoformat()

        # Check for large delta in grid_power_w
        if _prev_reading is not None and _prev_reading.get("grid_power_w") is not None:
            prev_power = _prev_reading.get("grid_power_w")
            power_delta = abs(grid_power_w - prev_power)

            # If delta is too large (e.g., > 10kW), it might be a sensor error or restart
            # Skip this calculation to avoid incorrect values
            if power_delta > 10000:  # 10kW threshold
                print(f"Large power delta detected: {power_delta}W (prev: {prev_power}W, curr: {grid_power_w}W), skipping calculation")
                # Update timestamp but keep previous power value
                _prev_reading = {
                    "timestamp": current_timestamp,
                    "grid_power_w": prev_power  # Keep previous value
                }
                return None

        # Calculate time difference
        if _prev_reading is None or _prev_reading.get("_init_only"):
            # First reading after restart or after a gap: skip calculation, just store the value
            print("First reading after restart or gap, skipping calculation (will start with second reading)")
            _prev_reading = {
                "timestamp": current_timestamp,
                "grid_power_w": grid_power_w,
                "_init_only": False  # Mark as initialized, next value will be used for delta
            }
            return None
        else:
            # Calculate actual time difference
            try:
                prev_timestamp = _prev_reading.get("timestamp")
                if not prev_timestamp:
                    # Invalid previous reading, skip
                    print("Invalid previous reading timestamp, skipping calculation")
                    _prev_reading = {
                        "timestamp": current_timestamp,
                        "grid_power_w": grid_power_w,
                        "_init_only": False
                    }
                    return None

                prev_dt = datetime.datetime.fromisoformat(prev_timestamp.replace('Z', '+00:00'))
                curr_dt = datetime.datetime.fromisoformat(current_timestamp.replace('Z', '+00:00'))
                time_diff_seconds = (curr_dt - prev_dt).total_seconds()

                # Validate time difference
                if time_diff_seconds <= 0:
                    print(f"Invalid time difference: {time_diff_seconds}s, skipping calculation")
                    return None

                # Use update_interval as fallback if time diff is unreasonable
                # Allow up to 3x the interval to account for delays
                if time_diff_seconds > update_interval * 3:
                    print(f"Time difference too large: {time_diff_seconds}s (expected ~{update_interval}s), using update_interval")
                    time_diff_seconds = update_interval
                elif time_diff_seconds < update_interval * 0.5:
                    # Too short, might be duplicate reading
                    print(f"Time difference too short: {time_diff_seconds}s, skipping calculation")
                    return None

            except Exception as e:
                print(f"Error calculating time difference: {e}, using update_interval")
                time_diff_seconds = update_interval

        time_diff_hours = time_diff_seconds / 3600.0

        # Calculate energy in kWh
        # grid_power > 0 = Import, grid_power < 0 = Export
        grid_import_w = max(0, grid_power_w)
        grid_export_w = max(0, -grid_power_w)

        grid_import_kwh = (grid_import_w / 1000.0) * time_diff_hours
        grid_export_kwh = (grid_export_w / 1000.0) * time_diff_hours

        # Validate calculated energy values (should be reasonable)
        if grid_import_kwh < 0 or grid_export_kwh < 0:
            print(f"Invalid energy values: import={grid_import_kwh}kWh, export={grid_export_kwh}kWh, skipping")
            return None

        # Check for unreasonably large energy values (e.g., > 1kWh in 9 seconds would be > 400kW)
        max_reasonable_kwh = (20000 / 1000.0) * time_diff_hours  # 20kW max power
        if grid_import_kwh > max_reasonable_kwh or grid_export_kwh > max_reasonable_kwh:
            print(f"Unreasonably large energy values: import={grid_import_kwh}kWh, export={grid_export_kwh}kWh, skipping")
            return None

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


def save_house_consumption_cost(timestamp: str, hypothetical_cost_eur: float, actual_cost_eur: float, actual_cost_with_battery_eur: float) -> bool:
    """
    Save house consumption cost increment to database, including battery scenario.

    Args:
        timestamp: Timestamp of the reading
        hypothetical_cost_eur: Hypothetical cost without PV (load_power * price)
        actual_cost_eur: Actual cost with PV (load_power * price - pv_power * price if PV covers load)
        actual_cost_with_battery_eur: Actual cost with PV and battery

    Returns:
        True if successful, False otherwise
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()

        # Check if table exists
        cursor.execute("""
            SELECT name FROM sqlite_master
            WHERE type='table' AND name='house_consumption_costs'
        """)
        if not cursor.fetchone():
            # Table doesn't exist, create it
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS house_consumption_costs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp DATETIME NOT NULL,
                    hypothetical_cost_eur REAL,
                    actual_cost_eur REAL,
                    actual_cost_with_battery_eur REAL
                )
            """)
            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_house_costs_timestamp ON house_consumption_costs(timestamp)
            """)
        else:
            # Check if new column exists, add if missing
            cursor.execute("PRAGMA table_info(house_consumption_costs)")
            columns = [row[1] for row in cursor.fetchall()]
            if "actual_cost_with_battery_eur" not in columns:
                cursor.execute("ALTER TABLE house_consumption_costs ADD COLUMN actual_cost_with_battery_eur REAL")

        cursor.execute("""
            INSERT INTO house_consumption_costs (timestamp, hypothetical_cost_eur, actual_cost_eur, actual_cost_with_battery_eur)
            VALUES (?, ?, ?, ?)
        """, (timestamp, hypothetical_cost_eur, actual_cost_eur, actual_cost_with_battery_eur))

        conn.commit()
        conn.close()
        print(f"save_house_consumption_cost: Successfully saved - timestamp={timestamp}, hypothetical={hypothetical_cost_eur:.6f}€, actual={actual_cost_eur:.6f}€, actual_batt={actual_cost_with_battery_eur:.6f}€")
        return True
    except Exception as e:
        print(f"Error saving house consumption cost: {e}")
        import traceback
        traceback.print_exc()
        return False


def calculate_house_consumption_cost(load_power_w: float, pv_power_w: float, electricity_price: float,
                                     time_diff_hours: float,
                                     battery_power_w: float = 0.0) -> Tuple[float, float, float]:
    """
    Calculate house consumption costs with PV and optional battery support.

    Args:
        load_power_w: Load power in Watts (house consumption)
        pv_power_w: PV power in Watts (solar generation)
        electricity_price: Electricity price in €/kWh (dynamic, pro Intervall)
        time_diff_hours: Time difference in hours
        battery_power_w: Battery power in Watts (optional, negative=laden, positiv=entladen)

    Returns:
        Tuple of (hypothetical_cost_eur, actual_cost_eur, actual_cost_with_battery_eur)
        - hypothetical_cost_eur: Kosten, wenn alles aus dem Netz kommt (ohne PV/Batterie)
        - actual_cost_eur: Kosten mit PV-Eigenverbrauch (ohne Batterie)
        - actual_cost_with_battery_eur: Kosten mit PV und Batterie
    """
    # Umrechnung in kWh
    load_kwh = (load_power_w / 1000.0) * time_diff_hours
    pv_kwh = (pv_power_w / 1000.0) * time_diff_hours
    battery_charge_kwh = max(0, -battery_power_w) / 1000.0 * time_diff_hours
    battery_discharge_kwh = max(0, battery_power_w) / 1000.0 * time_diff_hours

    # Hypothetische Kosten: alles aus dem Netz
    hypothetical_cost_eur = load_kwh * electricity_price

    # Tatsächliche Kosten mit PV (ohne Batterie)
    self_consumed_pv_kwh = min(pv_kwh, load_kwh)
    actual_cost_eur = (load_kwh - self_consumed_pv_kwh) * electricity_price

    # Kosten mit PV und Batterie (vereinfachtes Modell):
    # Batterie wird zuerst mit PV geladen, dann ggf. mit Netz
    # Entladung deckt Hausverbrauch, Rest aus Netz
    # 1. PV -> Haus (Eigenverbrauch)
    # 2. PV -> Batterie (Ladung)
    # 3. Batterie -> Haus (Entladung)
    # 4. Rest -> Netzbezug
    # Annahme: Batterie-Entladung wird vorrangig für Hausverbrauch genutzt
    #         (keine Rückspeisung ins Netz)

    # Erst Hausverbrauch mit PV decken
    hausbedarf_nach_pv = max(0, load_kwh - self_consumed_pv_kwh)
    # Dann mit Batterie decken
    hausbedarf_nach_pv_batt = max(0, hausbedarf_nach_pv - battery_discharge_kwh)
    # Rest aus Netz
    actual_cost_with_battery_eur = hausbedarf_nach_pv_batt * electricity_price

    print(f"calculate_house_consumption_cost: load_kwh={load_kwh:.6f}, pv_kwh={pv_kwh:.6f}, batt_charge_kwh={battery_charge_kwh:.6f}, batt_discharge_kwh={battery_discharge_kwh:.6f}, price={electricity_price:.4f}€/kWh")
    print(f"  hypothetical={hypothetical_cost_eur:.6f}€, actual_pv={actual_cost_eur:.6f}€, actual_pv_batt={actual_cost_with_battery_eur:.6f}€")

    return (hypothetical_cost_eur, actual_cost_eur, actual_cost_with_battery_eur)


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
            # Always include house cost keys for HA sensor creation
            return {
                "total_cost_import_eur": 0.0,
                "total_revenue_export_eur": 0.0,
                "total_net_cost_eur": 0.0,
                "total_grid_import_kwh": 0.0,
                "total_grid_export_kwh": 0.0,
                "house_cost_eur": 0.0,
                "house_cost_with_pv_eur": 0.0
            }

        # Sum all values
        total_cost_import = sum(row["cost_import_eur"] or 0 for row in rows)
        total_revenue_export = sum(row["revenue_export_eur"] or 0 for row in rows)
        total_net_cost = sum(row["net_cost_eur"] or 0 for row in rows)
        total_grid_import = sum(row["grid_import_kwh"] or 0 for row in rows)
        total_grid_export = sum(row["grid_export_kwh"] or 0 for row in rows)

        # Try to get house costs for the same period
        house_cost_eur = 0.0
        house_cost_with_pv_eur = 0.0
        try:
            conn = sqlite3.connect(db_path)
            cursor = conn.cursor()
            cursor.execute("""
                SELECT SUM(hypothetical_cost_eur) as house_cost_eur, SUM(actual_cost_eur) as house_cost_with_pv_eur
                FROM house_consumption_costs
                WHERE timestamp >= ? AND timestamp <= ?
            """, (start_query, end_query))
            row = cursor.fetchone()
            if row:
                house_cost_eur = row[0] if row[0] is not None else 0.0
                house_cost_with_pv_eur = row[1] if row[1] is not None else 0.0
            conn.close()
        except Exception as e:
            print(f"Error getting house costs for accumulated period: {e}")
        return {
            "total_cost_import_eur": round(total_cost_import, 2),
            "total_revenue_export_eur": round(total_revenue_export, 2),
            "total_net_cost_eur": round(total_net_cost, 2),
            "total_grid_import_kwh": round(total_grid_import, 4),
            "total_grid_export_kwh": round(total_grid_export, 4),
            "house_cost_eur": round(house_cost_eur, 2),
            "house_cost_with_pv_eur": round(house_cost_with_pv_eur, 2),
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


def get_daily_costs_history(days: int = 30) -> list:
    """
    Get daily costs history for the last N days

    Args:
        days: Number of days to retrieve (default: 30)

    Returns:
        List of dicts with daily cost data:
        - date (YYYY-MM-DD)
        - grid_cost_eur (tatsächliche Grid-Kosten)
        - house_cost_eur (hypothetische Haus-Kosten ohne PV) - falls verfügbar
        - house_cost_with_pv_eur (Haus-Kosten mit PV-Nutzung) - falls verfügbar
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Calculate date range
        end_date = datetime.datetime.now()
        start_date = end_date - datetime.timedelta(days=days)

        start_query = start_date.strftime("%Y-%m-%d") + "T00:00:00"
        end_query = end_date.strftime("%Y-%m-%d") + "T23:59:59"

        # Get daily aggregated costs from energy_costs table
        cursor.execute("""
            SELECT
                DATE(timestamp) as date,
                SUM(net_cost_eur) as grid_cost_eur
            FROM energy_costs
            WHERE timestamp >= ? AND timestamp <= ?
            GROUP BY DATE(timestamp)
            ORDER BY date
        """, (start_query, end_query))

        rows = cursor.fetchall()

        # Check if house_consumption_costs table exists
        house_costs_available = False
        try:
            cursor.execute("""
                SELECT name FROM sqlite_master
                WHERE type='table' AND name='house_consumption_costs'
            """)
            if cursor.fetchone():
                house_costs_available = True
                print(f"get_daily_costs_history: house_consumption_costs table exists")
            else:
                print(f"get_daily_costs_history: house_consumption_costs table does NOT exist")
        except Exception as e:
            print(f"get_daily_costs_history: Error checking table existence: {e}")

        # Get house consumption costs if available
        house_costs_data = {}
        if house_costs_available:
            print(f"get_daily_costs_history: Querying house_consumption_costs for date range {start_query} to {end_query}")
            cursor.execute("""
                SELECT
                    DATE(timestamp) as date,
                    SUM(hypothetical_cost_eur) as house_cost_eur,
                    SUM(actual_cost_eur) as house_cost_with_pv_eur
                FROM house_consumption_costs
                WHERE timestamp >= ? AND timestamp <= ?
                GROUP BY DATE(timestamp)
                ORDER BY date
            """, (start_query, end_query))

            house_rows = cursor.fetchall()
            print(f"get_daily_costs_history: Found {len(house_rows)} days with house consumption costs")
            for row in house_rows:
                date_str = row["date"]
                house_costs_data[date_str] = {
                    "house_cost_eur": row["house_cost_eur"] or 0.0,
                    "house_cost_with_pv_eur": row["house_cost_with_pv_eur"] or 0.0
                }
                print(f"get_daily_costs_history: Date {date_str} - house_cost={house_costs_data[date_str]['house_cost_eur']:.2f}€, house_cost_with_pv={house_costs_data[date_str]['house_cost_with_pv_eur']:.2f}€")
        else:
            print(f"get_daily_costs_history: house_consumption_costs table not available, skipping house costs")

        conn.close()

        # Build result list
        result = []
        for row in rows:
            date_str = row["date"]
            grid_cost = row["grid_cost_eur"] or 0.0

            daily_data = {
                "date": date_str,
                "grid_cost_eur": round(grid_cost, 2)
            }

            # Add house costs if available
            if date_str in house_costs_data:
                daily_data["house_cost_eur"] = round(house_costs_data[date_str]["house_cost_eur"], 2)
                daily_data["house_cost_with_pv_eur"] = round(house_costs_data[date_str]["house_cost_with_pv_eur"], 2)
            else:
                # If house_consumption_costs not available, calculate from energy_readings
                # Haus-Kosten = Hausverbrauch × Durchschnittspreis
                # For now, set to None to indicate not available
                daily_data["house_cost_eur"] = None
                daily_data["house_cost_with_pv_eur"] = None

            result.append(daily_data)

        return result

    except Exception as e:
        print(f"Error getting daily costs history: {e}")
        import traceback
        traceback.print_exc()
        return []


def get_hourly_costs_today() -> list:
    """
    Get hourly cumulative costs for today (for graph display)

    Returns:
        List of dicts with hourly cost data:
        - timestamp (ISO format)
        - grid_cost_eur (cumulative)
        - house_cost_eur (cumulative, if available)
        - house_cost_with_pv_eur (cumulative, if available)
    """
    try:
        db_path = DB_PATH
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()

        # Get today's date
        today = datetime.datetime.now().strftime("%Y-%m-%d")
        start_query = today + "T00:00:00"
        end_query = today + "T23:59:59"

        # Get all cost readings for today, ordered by timestamp
        cursor.execute("""
            SELECT
                timestamp,
                net_cost_eur as grid_cost_eur
            FROM energy_costs
            WHERE timestamp >= ? AND timestamp <= ?
            ORDER BY timestamp
        """, (start_query, end_query))

        rows = cursor.fetchall()
        print(f"get_hourly_costs_today: Found {len(rows)} energy cost records for today")

        # Check if house_consumption_costs table exists
        house_costs_available = False
        house_costs_data = {}
        try:
            cursor.execute("""
                SELECT name FROM sqlite_master
                WHERE type='table' AND name='house_consumption_costs'
            """)
            if cursor.fetchone():
                house_costs_available = True
                print(f"get_hourly_costs_today: house_consumption_costs table exists")

                # Get house consumption costs for today
                print(f"get_hourly_costs_today: Querying house_consumption_costs for today ({start_query} to {end_query})")
                cursor.execute("""
                    SELECT
                        timestamp,
                        hypothetical_cost_eur as house_cost_eur,
                        actual_cost_eur as house_cost_with_pv_eur
                    FROM house_consumption_costs
                    WHERE timestamp >= ? AND timestamp <= ?
                    ORDER BY timestamp
                """, (start_query, end_query))

                house_rows = cursor.fetchall()
                print(f"get_hourly_costs_today: Found {len(house_rows)} house consumption cost records for today")
                for row in house_rows:
                    timestamp = row["timestamp"]
                    house_costs_data[timestamp] = {
                        "house_cost_eur": row["house_cost_eur"] or 0.0,
                        "house_cost_with_pv_eur": row["house_cost_with_pv_eur"] or 0.0
                    }
                print(f"get_hourly_costs_today: Sample house cost timestamps: {list(house_costs_data.keys())[:5] if house_costs_data else 'None'}")
                print(f"get_hourly_costs_today: Sample energy cost timestamps: {[r['timestamp'] for r in rows[:5]] if rows else 'None'}")
            else:
                print(f"get_hourly_costs_today: house_consumption_costs table does NOT exist")
        except Exception as e:
            print(f"get_hourly_costs_today: Error checking/querying house_consumption_costs: {e}")
            import traceback
            traceback.print_exc()

        conn.close()

        # Build result list with cumulative values
        # First, create a combined list of all timestamps (from both energy_costs and house_consumption_costs)
        all_timestamps = set()
        for row in rows:
            all_timestamps.add(row["timestamp"])
        for timestamp in house_costs_data.keys():
            all_timestamps.add(timestamp)

        # Sort timestamps
        sorted_timestamps = sorted(all_timestamps)
        print(f"get_hourly_costs_today: Total unique timestamps: {len(sorted_timestamps)} (energy: {len(rows)}, house: {len(house_costs_data)})")

        # Create lookup maps
        grid_costs_map = {row["timestamp"]: row["grid_cost_eur"] or 0.0 for row in rows}

        # Also create a sorted list of house cost timestamps for matching
        house_cost_timestamps = sorted(house_costs_data.keys())

        result = []
        cumulative_grid = 0.0
        cumulative_house = 0.0
        cumulative_house_pv = 0.0
        house_cost_index = 0  # Index for house cost timestamps
        matches_found = 0

        for timestamp in sorted_timestamps:
            # Add grid cost if available
            if timestamp in grid_costs_map:
                cumulative_grid += grid_costs_map[timestamp]

            hourly_data = {
                "timestamp": timestamp,
                "grid_cost_eur": round(cumulative_grid, 2)
            }

            # Match house costs: if exact match, or if house cost timestamp is close (within 10 seconds)
            house_cost_matched = False
            if timestamp in house_costs_data:
                # Exact match
                cumulative_house += house_costs_data[timestamp]["house_cost_eur"]
                cumulative_house_pv += house_costs_data[timestamp]["house_cost_with_pv_eur"]
                house_cost_matched = True
                matches_found += 1
                if matches_found <= 5:  # Log first 5 matches
                    print(f"get_hourly_costs_today: Exact match #{matches_found} - Added house costs for {timestamp} - cumulative_house={cumulative_house:.4f}€, cumulative_house_pv={cumulative_house_pv:.4f}€")
            else:
                # Try to find nearby house cost timestamps (within 10 seconds)
                timestamp_dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00') if 'Z' in timestamp else timestamp)
                while house_cost_index < len(house_cost_timestamps):
                    house_ts = house_cost_timestamps[house_cost_index]
                    house_ts_dt = datetime.datetime.fromisoformat(house_ts.replace('Z', '+00:00') if 'Z' in house_ts else house_ts)
                    time_diff = abs((timestamp_dt - house_ts_dt).total_seconds())

                    if time_diff <= 10:  # Within 10 seconds
                        cumulative_house += house_costs_data[house_ts]["house_cost_eur"]
                        cumulative_house_pv += house_costs_data[house_ts]["house_cost_with_pv_eur"]
                        house_cost_matched = True
                        matches_found += 1
                        if matches_found <= 5:  # Log first 5 matches
                            print(f"get_hourly_costs_today: Close match #{matches_found} ({time_diff:.1f}s) - Added house costs for {house_ts} to {timestamp} - cumulative_house={cumulative_house:.4f}€, cumulative_house_pv={cumulative_house_pv:.4f}€")
                        house_cost_index += 1
                        break
                    elif house_ts_dt < timestamp_dt:
                        # This house cost is before current timestamp, add it and move on
                        cumulative_house += house_costs_data[house_ts]["house_cost_eur"]
                        cumulative_house_pv += house_costs_data[house_ts]["house_cost_with_pv_eur"]
                        matches_found += 1
                        house_cost_index += 1
                        continue
                    else:
                        # This house cost is after current timestamp, stop looking
                        break

            # Add house costs to result (use cumulative values if we have any)
            if house_cost_matched or cumulative_house > 0 or cumulative_house_pv > 0:
                hourly_data["house_cost_eur"] = round(cumulative_house, 2)
                hourly_data["house_cost_with_pv_eur"] = round(cumulative_house_pv, 2)
            else:
                hourly_data["house_cost_eur"] = None
                hourly_data["house_cost_with_pv_eur"] = None

            result.append(hourly_data)

        house_costs_count = sum(1 for d in result if d.get('house_cost_eur') is not None)
        print(f"get_hourly_costs_today: Returning {len(result)} data points, {house_costs_count} with house costs, {matches_found} matches found")
        if house_costs_count == 0 and len(house_costs_data) > 0:
            print(f"get_hourly_costs_today: WARNING - No house costs in result despite {len(house_costs_data)} house cost records!")
            print(f"get_hourly_costs_today: First 3 energy timestamps: {sorted_timestamps[:3] if sorted_timestamps else 'None'}")
            print(f"get_hourly_costs_today: First 3 house timestamps: {house_cost_timestamps[:3] if house_cost_timestamps else 'None'}")
        return result

    except Exception as e:
        print(f"Error getting hourly costs for today: {e}")
        import traceback
        traceback.print_exc()
        return []
