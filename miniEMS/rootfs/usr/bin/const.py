#!/usr/bin/env python3
"""
Constants for miniEMS
All application-wide constants are defined here
"""

# Application Version (must match config.yaml)
VERSION = "2.0.0"

# File Paths
DATA_DIR = "/data"
DB_PATH = "/data/energy_data.db"
CONFIG_FILE_PATH = "/data/sensor_config.json"
LOG_FILE_PATH = "/data/miniems.log"

# Network
INGRESS_PORT = 8099

# Default Configuration Values
DEFAULT_UPDATE_INTERVAL = 30  # seconds - for energy sensors
DEFAULT_COST_CALCULATION_INTERVAL = 9  # seconds - for power and price sensors (cost calculation)
DEFAULT_DATA_RETENTION_DAYS = 365  # days
DEFAULT_PRICE_THRESHOLD = 0.20  # €/kWh
DEFAULT_BATTERY_STRATEGY_TYPE = "threshold"  # "threshold" or "schedule"
DEFAULT_FEED_IN_TARIFF = 0.08  # €/kWh - Default Einspeisevergütung

# Time Constants (in seconds)
SECONDS_PER_MINUTE = 60
SECONDS_PER_HOUR = 3600
SECONDS_PER_DAY = 86400  # 24 hours

# Housekeeping
HOUSEKEEPING_INTERVAL_SECONDS = SECONDS_PER_DAY  # Run daily
HOUSEKEEPING_ERROR_RETRY_SECONDS = SECONDS_PER_HOUR  # Retry after 1 hour on error

# UI Defaults
DEFAULT_CHART_HEIGHT = 600
MIN_UPDATE_INTERVAL = 10  # Minimum update interval in seconds
MAX_DATA_RETENTION_DAYS = 3650  # Maximum data retention (10 years)

# Time Input Limits
MIN_HOUR = 0
MAX_HOUR = 23
MIN_MINUTE = 0
MAX_MINUTE = 59

