#!/usr/bin/env python3
"""
Utility functions for miniEMS
Central helper functions for schedule validation, time calculations, etc.
"""

import datetime
import json
from typing import List, Tuple, Optional, Dict
from config import TimeSlot, ScheduleConfig


def time_to_minutes(time_str: str) -> int:
    """Convert HH:MM string to minutes since midnight"""
    hours, minutes = map(int, time_str.split(':'))
    return hours * 60 + minutes


def minutes_to_time(minutes: int) -> str:
    """Convert minutes since midnight to HH:MM string"""
    hours = minutes // 60
    mins = minutes % 60
    return f"{hours:02d}:{mins:02d}"


def normalize_time_slot(start: str, end: str) -> Tuple[int, int]:
    """Normalize time slot, handling overnight slots"""
    start_min = time_to_minutes(start)
    end_min = time_to_minutes(end)

    # If end is before or equal to start (e.g., 21:00-00:00), it's an overnight slot
    if end_min <= start_min:
        end_min += 24 * 60  # Add 24 hours

    return start_min, end_min


def check_overlap(slot1: Tuple[int, int], slot2: Tuple[int, int]) -> bool:
    """Check if two time slots overlap"""
    start1, end1 = slot1
    start2, end2 = slot2

    # Check for overlap
    return not (end1 <= start2 or end2 <= start1)


def validate_schedule_coverage(schedule: ScheduleConfig) -> Tuple[bool, Optional[str]]:
    """
    Validate that schedule covers all 24 hours without gaps or overlaps

    Returns:
        (is_valid, error_message)
    """
    if not schedule.time_slots:
        return False, "Keine Zeitslots definiert"

    # Group slots by day
    days_coverage = {}

    for slot in schedule.time_slots:
        for day in slot.days:
            if day not in days_coverage:
                days_coverage[day] = []

            start_min, end_min = normalize_time_slot(slot.start, slot.end)
            days_coverage[day].append((start_min, end_min, slot))

    # Check each day
    for day, slots in days_coverage.items():
        # Sort by start time
        slots.sort(key=lambda x: x[0])

        # Check for overlaps
        for i in range(len(slots)):
            for j in range(i + 1, len(slots)):
                slot1 = (slots[i][0], slots[i][1])
                slot2 = (slots[j][0], slots[j][1])

                # Normalize for comparison (handle wrapping)
                if slot1[1] > 24 * 60:  # Overnight slot
                    # Split into two parts
                    part1 = (slot1[0], 24 * 60)
                    part2 = (0, slot1[1] - 24 * 60)
                    if check_overlap(part1, slot2) or check_overlap(part2, slot2):
                        day_name = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][day]
                        return False, f"Überschneidung am {day_name}: {slots[i][2].start}-{slots[i][2].end} und {slots[j][2].start}-{slots[j][2].end}"
                elif check_overlap(slot1, slot2):
                    day_name = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][day]
                    return False, f"Überschneidung am {day_name}: {slots[i][2].start}-{slots[i][2].end} und {slots[j][2].start}-{slots[j][2].end}"

        # Check for gaps
        # First, we need to handle overnight slots properly
        # Sort slots and check coverage from 0 to 1440 minutes
        covered_ranges = []
        for start_min, end_min, slot in slots:
            if end_min > 24 * 60:  # Overnight slot (e.g., 21:00-00:00 becomes 21:00-24:00+24:00)
                # Split into two parts: from start to midnight, and from midnight to end
                covered_ranges.append((start_min, 24 * 60))  # From start to midnight
                covered_ranges.append((0, end_min - 24 * 60))  # From midnight to end
            else:
                covered_ranges.append((start_min, end_min))

        # Sort by start time
        covered_ranges.sort(key=lambda x: x[0])

        # Calculate total coverage, handling overlaps
        total_minutes = 0
        if covered_ranges:
            current_start, current_end = covered_ranges[0]
            for start, end in covered_ranges[1:]:
                if start <= current_end:  # Overlap or adjacent
                    current_end = max(current_end, end)
                else:  # Gap
                    total_minutes += (current_end - current_start)
                    current_start, current_end = start, end
            total_minutes += (current_end - current_start)

        if total_minutes < 24 * 60:
            day_name = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][day]
            missing = 24 * 60 - total_minutes
            return False, f"Lücke am {day_name}: {missing} Minuten nicht abgedeckt"

        if total_minutes > 24 * 60:
            day_name = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"][day]
            return False, f"Überlappung am {day_name}: Mehr als 24 Stunden abgedeckt"

    return True, None


def get_price_for_time(timestamp_str: str, schedule: ScheduleConfig, default_price: float) -> float:
    """
    Get price for a given timestamp based on schedule

    Args:
        timestamp_str: ISO format timestamp
        schedule: ScheduleConfig with time slots
        default_price: Default price if no slot matches

    Returns:
        Price in €/kWh
    """
    try:
        dt = datetime.datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
        current_time = dt.time()
        current_day = dt.weekday()  # 0=Monday, 6=Sunday

        current_minutes = current_time.hour * 60 + current_time.minute

        for slot in schedule.time_slots:
            if current_day not in slot.days:
                continue

            start_min, end_min = normalize_time_slot(slot.start, slot.end)

            # Check if current time is in this slot
            if end_min > 24 * 60:  # Overnight slot
                if current_minutes >= start_min or current_minutes <= (end_min - 24 * 60):
                    return slot.price
            else:
                if start_min <= current_minutes < end_min:
                    return slot.price

        # No matching slot found
        return default_price
    except Exception as e:
        print(f"Error getting price for time: {e}")
        return default_price


def normalize_energy_value(value: float, unit: str) -> Optional[float]:
    """
    Normalize energy sensor value to kWh (cumulative)

    Converts Wh to kWh by dividing by 1000.
    If already in kWh, returns value unchanged.

    Args:
        value: Sensor value (float)
        unit: Unit of measurement from sensor (e.g., "kWh", "Wh", "MWh")

    Returns:
        Normalized value in kWh, or None if conversion fails
    """
    if value is None:
        return None

    try:
        value_float = float(value)
    except (ValueError, TypeError):
        return None

    if not unit:
        # If no unit specified, assume kWh (most common)
        return value_float

    unit_lower = unit.lower().strip()

    # Handle different energy unit formats
    if unit_lower in ["kwh", "kilowatthour", "kilowatt-hour"]:
        # Already in kWh, return as is
        return value_float
    elif unit_lower in ["wh", "watthour", "watt-hour"]:
        # Convert Wh to kWh (divide by 1000)
        return value_float / 1000.0
    elif unit_lower in ["mwh", "megawatthour", "megawatt-hour"]:
        # Convert MWh to kWh (multiply by 1000)
        return value_float * 1000.0
    else:
        # Unknown unit - assume kWh and log warning
        print(f"Warning: Unknown energy unit '{unit}', assuming kWh")
        return value_float


def get_normalized_energy_sensor_value(entity_id: str, sensor_data: dict) -> Optional[float]:
    """
    Get and normalize energy sensor value from Home Assistant

    This function:
    1. Gets the sensor value from Home Assistant
    2. Checks the unit (kWh, Wh, etc.)
    3. Normalizes to kWh

    Args:
        entity_id: Sensor entity ID
        sensor_data: Sensor data dict from get_sensor_value() with keys:
                    - "available": bool
                    - "state": str (sensor value)
                    - "unit": str (unit of measurement)

    Returns:
        Normalized value in kWh, or None if sensor unavailable or conversion fails
    """
    if not sensor_data.get("available", False):
        return None

    try:
        value_str = sensor_data.get("state", "")
        unit = sensor_data.get("unit", "")

        if not value_str or value_str.lower() in ["unknown", "unavailable", "none", ""]:
            return None

        value = float(value_str)
        return normalize_energy_value(value, unit)
    except (ValueError, TypeError) as e:
        print(f"Error normalizing energy sensor {entity_id}: {e}")
        return None


def get_sensor_type(config_daily: bool, sensor_name: str, readings: List[Dict], field_name: str) -> str:
    """
    Get sensor type: config > auto-detect (name) > auto-detect (readings)
    
    Args:
        config_daily: True if configured as daily, False if configured as total, None for auto
        sensor_name: Sensor entity ID/name for name-based detection
        readings: List of energy readings from database
        field_name: Name of the field to analyze (e.g., "grid_import_energy_kwh")
    
    Returns:
        "daily" or "total"
    """
    # If explicitly configured, use that
    if config_daily is True:
        return "daily"
    elif config_daily is False:
        return "total"
    
    # Auto-detect based on sensor name (e.g., "today" in name)
    if sensor_name and "today" in sensor_name.lower():
        return "daily"
    
    # Fall back to reading-based detection
    return detect_sensor_type(readings, field_name)


def detect_sensor_type(readings: List[Dict], field_name: str) -> str:
    """
    Detect if an energy sensor is cumulative (total) or daily reset

    Analyzes the readings to determine if the sensor:
    - Is cumulative (total): Values continuously increase
    - Is daily reset: Values reset to 0 or low value at day boundary

    Args:
        readings: List of energy readings from database
        field_name: Name of the field to analyze (e.g., "grid_energy_kwh")

    Returns:
        "total" if cumulative, "daily" if daily reset, "unknown" if cannot determine
    """
    if not readings or len(readings) < 2:
        return "unknown"

    # Check for daily reset patterns
    # Look for significant drops that occur at day boundaries
    day_boundary_drops = 0
    day_boundary_increases = 0
    total_drops = 0
    total_increases = 0

    prev_reading = None
    prev_date = None

    for reading in readings:
        if prev_reading is None:
            prev_reading = reading
            try:
                timestamp = reading.get("timestamp")
                if timestamp:
                    dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                    prev_date = dt.date()
            except Exception:
                pass
            continue

        try:
            curr_value = reading.get(field_name, 0) or 0
            prev_value = prev_reading.get(field_name, 0) or 0

            if curr_value is None or prev_value is None:
                prev_reading = reading
                continue

            curr_value = float(curr_value)
            prev_value = float(prev_value)

            # Check if we crossed a day boundary
            timestamp = reading.get("timestamp")
            if timestamp:
                dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                curr_date = dt.date()

                if prev_date and curr_date != prev_date:
                    # Day boundary crossed
                    if curr_value < prev_value * 0.5:  # Significant drop (more than 50%)
                        day_boundary_drops += 1
                    elif curr_value > prev_value:
                        day_boundary_increases += 1
                    prev_date = curr_date
            else:
                prev_date = None

            # Track overall trends
            if curr_value < prev_value:
                total_drops += 1
            elif curr_value > prev_value:
                total_increases += 1

        except (ValueError, TypeError, Exception):
            pass

        prev_reading = reading

    # Decision logic:
    # - If we see drops at day boundaries, it's likely a daily reset sensor
    # - If values mostly increase and no day boundary drops, it's likely cumulative
    if day_boundary_drops > 0 and day_boundary_drops > day_boundary_increases:
        return "daily"
    elif total_increases > total_drops * 2:  # Mostly increasing
        return "total"
    else:
        # Default to total if uncertain (safer assumption)
        return "total"


def calculate_energy_difference(prev_value: float, curr_value: float, sensor_type: str,
                                prev_timestamp: str, curr_timestamp: str) -> float:
    """
    Calculate energy difference between two readings, handling both total and daily sensors

    Args:
        prev_value: Previous sensor value
        curr_value: Current sensor value
        sensor_type: "total" or "daily"
        prev_timestamp: Previous timestamp (for day boundary detection)
        curr_timestamp: Current timestamp (for day boundary detection)

    Returns:
        Energy difference in kWh (can be negative for export/consumption)
    """
    if prev_value is None or curr_value is None:
        return 0.0

    try:
        prev_val = float(prev_value)
        curr_val = float(curr_value)
    except (ValueError, TypeError):
        return 0.0

    # Check if we crossed a day boundary
    day_boundary = False
    if prev_timestamp and curr_timestamp:
        try:
            prev_dt = datetime.datetime.fromisoformat(prev_timestamp.replace('Z', '+00:00'))
            curr_dt = datetime.datetime.fromisoformat(curr_timestamp.replace('Z', '+00:00'))
            if prev_dt.date() != curr_dt.date():
                day_boundary = True
        except Exception:
            pass

    if sensor_type == "daily":
        # For daily sensors, if value decreased significantly at day boundary, it was reset
        if day_boundary and curr_val < prev_val * 0.5:  # Significant drop at day boundary indicates reset
            return curr_val  # Daily total (started from 0)
        elif day_boundary and curr_val >= prev_val * 0.5:
            # Day boundary but no reset - might be cumulative after all, or carry-over
            # Use simple difference
            return curr_val - prev_val
        else:
            # Same day - normal difference
            return curr_val - prev_val
    else:
        # For total (cumulative) sensors, simple difference
        # Handle potential reset (shouldn't happen, but be safe)
        if day_boundary and curr_val < prev_val * 0.5:
            # Unexpected reset in cumulative sensor - might be daily after all
            # Return current value as daily total
            return curr_val
        else:
            return curr_val - prev_val


def should_charge_battery(price: float, timestamp_str: str, config) -> bool:
    """
    Determine if battery should be charged based on strategy

    Args:
        price: Current electricity price (from sensor, may be in Cent or €)
        timestamp_str: ISO format timestamp
        config: SensorConfig

    Returns:
        True if battery should be charged
    """
    # Convert price to €/kWh if needed
    price_eur = price
    if price > 1.0:  # Likely in Cent
        price_eur = price / 100.0

    if config.battery_strategy_type == "threshold":
        return price_eur < config.price_threshold
    elif config.battery_strategy_type == "schedule":
        # Use new schedule config if available
        if config.schedule_config:
            try:
                schedule_data = json.loads(config.schedule_config)
                schedule = ScheduleConfig(**schedule_data)
                schedule_price = get_price_for_time(timestamp_str, schedule, price_eur)
                # Charge if schedule price is lower than threshold
                return schedule_price < config.price_threshold
            except Exception as e:
                print(f"Error parsing schedule config: {e}")

        # Fallback to old charge_schedule format
        if config.charge_schedule:
            try:
                schedule = json.loads(config.charge_schedule)
                dt = datetime.datetime.fromisoformat(timestamp_str.replace('Z', '+00:00'))
                current_time = dt.time()
                current_day = dt.weekday()

                start_time = datetime.datetime.strptime(schedule.get("start", "00:00"), "%H:%M").time()
                end_time = datetime.datetime.strptime(schedule.get("end", "23:59"), "%H:%M").time()
                days = schedule.get("days", [0,1,2,3,4,5,6])

                if current_day not in days:
                    return False

                if start_time <= end_time:
                    return start_time <= current_time <= end_time
                else:  # Overnight schedule
                    return current_time >= start_time or current_time <= end_time
            except Exception as e:
                print(f"Error parsing schedule: {e}")
                return False
    return False

