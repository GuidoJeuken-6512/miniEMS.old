#!/usr/bin/env python3
"""
Database migration system for miniEMS
Manages database schema changes based on add-on version
"""

import sqlite3
import os
from typing import List, Tuple, Callable
from packaging import version
from const import VERSION, DB_PATH


# Current add-on version (must match config.yaml)
CURRENT_VERSION = VERSION


def get_db_path() -> str:
    """Get database path"""
    return DB_PATH


def init_migrations_table(cursor: sqlite3.Cursor):
    """Initialize the schema_migrations table to track applied migrations"""
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT NOT NULL UNIQUE,
            applied_at DATETIME NOT NULL,
            description TEXT
        )
    """)
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_version ON schema_migrations(version)
    """)


def get_applied_migrations(cursor: sqlite3.Cursor) -> List[str]:
    """Get list of already applied migration versions"""
    cursor.execute("SELECT version FROM schema_migrations ORDER BY version")
    return [row[0] for row in cursor.fetchall()]


def mark_migration_applied(cursor: sqlite3.Cursor, version: str, description: str = ""):
    """Mark a migration as applied"""
    import datetime
    cursor.execute("""
        INSERT INTO schema_migrations (version, applied_at, description)
        VALUES (?, ?, ?)
    """, (version, datetime.datetime.now().isoformat(), description))


def migration_1_7_0_power_to_energy_sensors(cursor: sqlite3.Cursor):
    """
    Migration 1.7.0: Convert from power sensors to energy sensors (kWh, cumulative)

    This migration:
    - Drops the old energy_readings table with power columns
    - Creates new energy_readings table with energy columns
    - All old data will be lost (by design, as we're switching sensor types)
    """
    print("Running migration 1.7.0: Power sensors -> Energy sensors")

    # Check if old table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='energy_readings'")
    table_exists = cursor.fetchone()

    if table_exists:
        # Check if old columns exist
        cursor.execute("PRAGMA table_info(energy_readings)")
        columns = [col[1] for col in cursor.fetchall()]

        # If old power columns exist, drop table
        if 'grid_power' in columns or 'battery_power' in columns or 'pv_power' in columns:
            print("  - Old schema detected with power sensors")
            print("  - Dropping old energy_readings table (data will be lost)")
            cursor.execute("DROP TABLE IF EXISTS energy_readings")

    # Create new energy_readings table with energy sensors (kWh, cumulative)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS energy_readings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME NOT NULL,
            grid_energy_kwh REAL,
            battery_charge_energy_kwh REAL,
            battery_discharge_energy_kwh REAL,
            pv_energy_kwh REAL,
            house_energy_kwh REAL,
            inverter_verluste_energy_kwh REAL,
            electricity_price REAL,
            battery_soc REAL
        )
    """)

    # Create index
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_timestamp ON energy_readings(timestamp)
    """)

    print("  - Created new energy_readings table with energy sensors")
    print("  - Migration 1.7.0 completed successfully")


def migration_1_8_0_grid_import_export_split(cursor: sqlite3.Cursor):
    """
    Migration 1.8.0: Split grid_energy_kwh into grid_import_energy_kwh and grid_export_energy_kwh

    This migration:
    - Adds new columns grid_import_energy_kwh and grid_export_energy_kwh
    - Migrates existing data: positive grid_energy_kwh -> grid_import_energy_kwh, negative -> grid_export_energy_kwh
    - Drops old grid_energy_kwh column
    """
    print("Running migration 1.8.0: Split grid energy into import/export")

    # Check if table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='energy_readings'")
    table_exists = cursor.fetchone()

    if not table_exists:
        print("  - Table energy_readings does not exist, skipping migration")
        return

    # Check current columns
    cursor.execute("PRAGMA table_info(energy_readings)")
    columns = [col[1] for col in cursor.fetchall()]

    # If grid_energy_kwh exists, migrate data
    if 'grid_energy_kwh' in columns:
        print("  - Old grid_energy_kwh column detected")

        # Add new columns
        if 'grid_import_energy_kwh' not in columns:
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN grid_import_energy_kwh REAL")
            print("  - Added grid_import_energy_kwh column")

        if 'grid_export_energy_kwh' not in columns:
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN grid_export_energy_kwh REAL")
            print("  - Added grid_export_energy_kwh column")

        # Migrate existing data
        # Positive values -> import, negative values -> export
        cursor.execute("""
            UPDATE energy_readings
            SET grid_import_energy_kwh = CASE
                WHEN grid_energy_kwh > 0 THEN grid_energy_kwh
                ELSE 0
            END,
            grid_export_energy_kwh = CASE
                WHEN grid_energy_kwh < 0 THEN ABS(grid_energy_kwh)
                ELSE 0
            END
        """)
        print("  - Migrated existing data (positive -> import, negative -> export)")

        # SQLite doesn't support DROP COLUMN directly, so we need to recreate the table
        print("  - Recreating table without grid_energy_kwh column")

        # Create new table
        cursor.execute("""
            CREATE TABLE energy_readings_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp DATETIME NOT NULL,
                grid_import_energy_kwh REAL,
                grid_export_energy_kwh REAL,
                battery_charge_energy_kwh REAL,
                battery_discharge_energy_kwh REAL,
                pv_energy_kwh REAL,
                house_energy_kwh REAL,
                inverter_verluste_energy_kwh REAL,
                electricity_price REAL,
                battery_soc REAL
            )
        """)

        # Copy data
        cursor.execute("""
            INSERT INTO energy_readings_new
            (id, timestamp, grid_import_energy_kwh, grid_export_energy_kwh,
             battery_charge_energy_kwh, battery_discharge_energy_kwh,
             pv_energy_kwh, house_energy_kwh, inverter_verluste_energy_kwh,
             electricity_price, battery_soc)
            SELECT id, timestamp, grid_import_energy_kwh, grid_export_energy_kwh,
                   battery_charge_energy_kwh, battery_discharge_energy_kwh,
                   pv_energy_kwh, house_energy_kwh,
                   COALESCE(inverter_verluste_energy_kwh, NULL) as inverter_verluste_energy_kwh,
                   electricity_price, battery_soc
            FROM energy_readings
        """)

        # Drop old table and rename new one
        cursor.execute("DROP TABLE energy_readings")
        cursor.execute("ALTER TABLE energy_readings_new RENAME TO energy_readings")

        # Recreate index
        cursor.execute("""
            CREATE INDEX IF NOT EXISTS idx_timestamp ON energy_readings(timestamp)
        """)

        print("  - Migration 1.8.0 completed successfully")
    elif 'grid_import_energy_kwh' in columns and 'grid_export_energy_kwh' in columns:
        print("  - Grid import/export columns already exist, skipping migration")
    else:
        # Table exists but doesn't have grid_energy_kwh - create new columns if needed
        if 'grid_import_energy_kwh' not in columns:
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN grid_import_energy_kwh REAL")
            print("  - Added grid_import_energy_kwh column")
        if 'grid_export_energy_kwh' not in columns:
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN grid_export_energy_kwh REAL")
            print("  - Added grid_export_energy_kwh column")
        print("  - Migration 1.8.0 completed successfully")


def migration_1_0_0_initial_schema(cursor: sqlite3.Cursor):
    """
    Migration 1.0.0: Initial database schema
    Creates the base tables if they don't exist
    Note: cost_calculations table removed in version 1.9.0
    """
    print("Running migration 1.0.0: Initial schema")
    # cost_calculations table removed - no longer needed
    print("  - Migration 1.0.0 completed successfully")


def migration_1_9_0_remove_cost_calculations_and_add_inverter_verluste(cursor: sqlite3.Cursor):
    """
    Migration 1.9.0: Remove cost_calculations table and add inverter_verluste_energy_kwh column
    Cost calculations and HA sensor updates have been removed
    Inverter losses sensor added to database
    """
    print("Running migration 1.9.0: Remove cost_calculations table and add inverter_verluste_energy_kwh")

    # Check if cost_calculations table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='cost_calculations'")
    table_exists = cursor.fetchone()

    if table_exists:
        print("  - Dropping cost_calculations table")
        cursor.execute("DROP TABLE IF EXISTS cost_calculations")
        print("  - Dropped cost_calculations table")

        # Also drop the index if it exists
        cursor.execute("DROP INDEX IF EXISTS idx_scenario_period")
        print("  - Dropped cost_calculations index")
    else:
        print("  - cost_calculations table does not exist, skipping")

    # Check if energy_readings table exists
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='energy_readings'")
    table_exists = cursor.fetchone()

    if table_exists:
        # Check current columns
        cursor.execute("PRAGMA table_info(energy_readings)")
        columns = [col[1] for col in cursor.fetchall()]

        # Add inverter_verluste_energy_kwh column if it doesn't exist
        if 'inverter_verluste_energy_kwh' not in columns:
            print("  - Adding inverter_verluste_energy_kwh column to energy_readings table")
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN inverter_verluste_energy_kwh REAL")
            print("  - Added inverter_verluste_energy_kwh column")
        else:
            print("  - inverter_verluste_energy_kwh column already exists, skipping")
    else:
        print("  - energy_readings table does not exist, skipping column addition")

    print("  - Migration 1.9.0 completed successfully")


def migration_2_0_0_add_energy_costs_table(cursor: sqlite3.Cursor):
    """
    Migration 2.0.0: Add energy_costs table for precise cost calculation
    Stores cost increments calculated from power sensors at each update interval
    """
    print("Running migration 2.0.0: Add energy_costs table")

    # Create energy_costs table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS energy_costs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME NOT NULL,
            grid_import_kwh REAL,
            grid_export_kwh REAL,
            cost_import_eur REAL,
            revenue_export_eur REAL,
            net_cost_eur REAL,
            electricity_price_eur_per_kwh REAL,
            feed_in_tariff_eur_per_kwh REAL
        )
    """)

    # Create index on timestamp for efficient queries
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_energy_costs_timestamp ON energy_costs(timestamp)
    """)

    # Add grid_power_w column to energy_readings for debugging (optional)
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='energy_readings'")
    table_exists = cursor.fetchone()

    if table_exists:
        cursor.execute("PRAGMA table_info(energy_readings)")
        columns = [col[1] for col in cursor.fetchall()]

        if 'grid_power_w' not in columns:
            print("  - Adding grid_power_w column to energy_readings table")
            cursor.execute("ALTER TABLE energy_readings ADD COLUMN grid_power_w REAL")
            print("  - Added grid_power_w column")
        else:
            print("  - grid_power_w column already exists, skipping")

    print("  - Created energy_costs table")
    print("  - Created index on energy_costs.timestamp")

    # Create house_consumption_costs table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS house_consumption_costs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME NOT NULL,
            hypothetical_cost_eur REAL,
            actual_cost_eur REAL
        )
    """)

    # Create index on timestamp for efficient queries
    cursor.execute("""
        CREATE INDEX IF NOT EXISTS idx_house_costs_timestamp ON house_consumption_costs(timestamp)
    """)

    print("  - Created house_consumption_costs table")
    print("  - Created index on house_consumption_costs.timestamp")
    print("  - Migration 2.0.0 completed successfully")


# Define all migrations in order (version -> migration function)
# Versions must be in ascending order
MIGRATIONS: List[Tuple[str, Callable, str]] = [
    ("1.0.0", migration_1_0_0_initial_schema, "Initial database schema"),
    ("1.7.0", migration_1_7_0_power_to_energy_sensors, "Convert from power sensors to energy sensors (kWh, cumulative)"),
    ("1.8.0", migration_1_8_0_grid_import_export_split, "Split grid energy into separate import and export sensors"),
    ("1.9.0", migration_1_9_0_remove_cost_calculations_and_add_inverter_verluste, "Remove cost_calculations table and add inverter_verluste_energy_kwh column"),
    ("2.0.0", migration_2_0_0_add_energy_costs_table, "Add energy_costs table for precise cost calculation with power sensors"),
]


def run_migrations(target_version: str = CURRENT_VERSION):
    """
    Run all pending migrations up to the target version

    Args:
        target_version: Version to migrate to (default: CURRENT_VERSION)
    """
    db_path = get_db_path()
    os.makedirs("/data", exist_ok=True)

    conn = sqlite3.connect(db_path)
    cursor = conn.cursor()

    try:
        # Initialize migrations table
        init_migrations_table(cursor)

        # Get already applied migrations
        applied = get_applied_migrations(cursor)
        print(f"Applied migrations: {applied}")

        # Filter migrations that need to be run
        pending = []
        for mig_version, mig_func, mig_desc in MIGRATIONS:
            if mig_version not in applied:
                # Check if this migration should be run (version <= target_version)
                try:
                    if version.parse(mig_version) <= version.parse(target_version):
                        pending.append((mig_version, mig_func, mig_desc))
                except Exception as e:
                    print(f"Warning: Could not parse version {mig_version}: {e}")
                    # If version parsing fails, include it anyway (for safety)
                    pending.append((mig_version, mig_func, mig_desc))

        if not pending:
            print("No pending migrations")
            conn.commit()
            return

        print(f"Found {len(pending)} pending migration(s)")

        # Run pending migrations in order
        for mig_version, mig_func, mig_desc in pending:
            print(f"\n--- Migration {mig_version}: {mig_desc} ---")
            try:
                mig_func(cursor)
                mark_migration_applied(cursor, mig_version, mig_desc)
                conn.commit()
                print(f"✓ Migration {mig_version} applied successfully")
            except Exception as e:
                conn.rollback()
                print(f"✗ Migration {mig_version} failed: {e}")
                import traceback
                traceback.print_exc()
                raise

        print(f"\n✓ All migrations up to version {target_version} completed")

    finally:
        conn.close()


def get_current_schema_version(cursor: sqlite3.Cursor) -> str:
    """Get the highest applied migration version"""
    applied = get_applied_migrations(cursor)
    if not applied:
        return "0.0.0"

    # Return the highest version
    try:
        sorted_versions = sorted(applied, key=lambda v: version.parse(v))
        return sorted_versions[-1]
    except Exception:
        # If parsing fails, return the last one alphabetically
        return sorted(applied)[-1]


if __name__ == "__main__":
    # Run migrations when called directly
    run_migrations()

