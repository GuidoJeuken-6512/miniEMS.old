#!/usr/bin/env python3
"""
Cleanup script to remove old power sensor configuration from JSON file
"""
import os
import json

def cleanup_config_file():
    """Remove old power sensor fields from config file"""
    config_file = "/data/sensor_config.json"

    if not os.path.exists(config_file):
        print("Config file does not exist, nothing to clean")
        return

    try:
        with open(config_file, "r") as f:
            config = json.load(f)

        # Remove old power sensor fields
        old_fields = [
            "grid_power_sensor",
            "pv_power_string1",
            "pv_power_string2",
            "pv_power_string3",
            "pv_power_sensor",
            "battery_power_sensor"
        ]

        cleaned = False
        for field in old_fields:
            if field in config:
                del config[field]
                cleaned = True
                print(f"Removed old field: {field}")

        if cleaned:
            # Save cleaned config
            temp_file = config_file + ".tmp"
            with open(temp_file, "w") as f:
                json.dump(config, f, indent=4)
            os.replace(temp_file, config_file)
            print("Config file cleaned successfully")
        else:
            print("No old fields found in config file")
    except Exception as e:
        print(f"Error cleaning config file: {e}")

if __name__ == "__main__":
    cleanup_config_file()




