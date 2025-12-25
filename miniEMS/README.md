# Home Assistant Add-on: miniEMS

_miniEMS add-on for Home Assistant._

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

[aarch64-shield]: https://img.shields.io/badge/aarch64-yes-green.svg
[amd64-shield]: https://img.shields.io/badge/amd64-yes-green.svg

## About

miniEMS is a Home Assistant add-on that provides a web interface accessible through the Home Assistant UI using Ingress. The add-on runs a FastAPI application that serves a modern web interface.

## Features

- 🌐 Web interface accessible through Home Assistant menu
- ⚡ FastAPI-based backend
- 🔒 Secure access via Home Assistant Ingress
- 📊 Health check API endpoint

## Installation

1. Add this repository to your Home Assistant instance
2. Install the "miniEMS" add-on
3. Start the add-on
4. Access the web interface through the Home Assistant menu

## Configuration

The add-on can be configured through the Home Assistant add-on configuration panel or via the web interface.

### Options:

- **`message`**: A message that will be logged when the add-on starts (default: "Hello world...")
- **`ha_api_token`**: (Optional) Long-Lived Access Token for Home Assistant API access. If not provided, automatic tokens will be used (may not work in all setups).
- **`grid_power_sensor`**: Entity ID of the sensor that indicates grid power (power sensor)
- **`pv_power_string1`**: Entity ID of the sensor for PV String 1 (power sensor, required)
- **`pv_power_string2`**: Entity ID of the sensor for PV String 2 (power sensor, optional)
- **`pv_power_string3`**: Entity ID of the sensor for PV String 3 (power sensor, optional)
- **`battery_power_sensor`**: Entity ID of the sensor that indicates battery charge/discharge (power sensor)
- **`battery_soc_sensor`**: Entity ID of the sensor that indicates battery State of Charge (SOC)
- **`electricity_price_sensor`**: Entity ID of the sensor that indicates the current electricity price (e.g., in Cent/kWh or €/kWh)

**Note**: The addon automatically calculates a virtual "PV Power Total" sensor that sums all configured PV strings. If a string is not configured or unavailable, it is ignored (0 is added), making the system fault-tolerant.

### Creating a Long-Lived Access Token:

**Important**: In development environments (like devcontainer), the automatic `SUPERVISOR_TOKEN` may not work for accessing the Home Assistant Core API. You need to create a Long-Lived Access Token:

1. Go to Home Assistant → Settings → People → Long-Lived Access Tokens
2. Click "Create Token"
3. Give it a name (e.g., "miniEMS")
4. Copy the token (it will only be shown once!)
5. Paste it into the "Home Assistant API Token" field in the miniEMS configuration page
6. Save the configuration
7. Refresh the configuration page - the sensor dropdowns should now be populated

**Note**: In production Home Assistant installations, the automatic token should work. However, if you encounter empty dropdowns, use a Long-Lived Access Token as described above.

### Configuration Persistence

The configuration (including the Long-Lived Access Token and all sensor selections) is automatically saved to `/data/sensor_config.json` and persists across addon updates and restarts. The configuration is loaded automatically when the addon starts.

**Important**: After configuring your sensors, the settings will be preserved even if you update or restart the addon. The configuration is stored in the persistent `/data` directory.

## Access

The web interface is accessible through the Home Assistant UI. After starting the add-on, you can access it via:

- **Home Assistant Menu** → **miniEMS** (if configured in the sidebar)
- Or directly via the add-on's "Open Web UI" button in the add-on panel

## API Endpoints

- `GET /` - Main web interface
- `GET /api/health` - Health check endpoint (returns JSON)
