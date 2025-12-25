<!-- https://developers.home-assistant.io/docs/add-ons/presentation#keeping-a-changelog -->

## 1.5.0

- Added electricity price sensor configuration option
- Display electricity price sensor value on main dashboard
- Added new API endpoint `/api/sensors/all` to get all sensors (for price sensor selection)
- Updated configuration page to include electricity price sensor dropdown

## 1.4.0

- Replaced single PV Power sensor with three configurable PV Power Strings (String 1, 2, 3)
- Added virtual PV Power Total sensor that automatically sums all configured strings
- Fault-tolerant: Missing or unavailable strings are ignored (0 added)
- Updated dashboard to display all three strings and total
- Backward compatibility: Old `pv_power_sensor` config is automatically migrated to `pv_power_string1`

## 1.3.1

- Fixed configuration persistence issue - configuration now survives addon updates and restarts
- Improved configuration loading with automatic sync from bashio to file
- Added atomic file writes for configuration to prevent corruption
- Added startup logging for configuration status

## 1.3.0

- Added PV Power sensor configuration option
- Display PV Power sensor value on main dashboard
- Updated configuration page to include PV Power sensor selection

## 1.2.1

- Improved error messages for API token issues
- Updated documentation for development environment token requirements

## 1.2.0

- Added support for Long-Lived Access Token configuration
- Added configuration page for sensor selection
- Display configured sensor values on main dashboard
- Implemented API endpoints for sensor listing and configuration management

## 1.1.0

- Added configuration page for sensor selection
- Added three sensor dropdowns: Grid Power, Battery Power, Battery SOC
- Added sensor value display on main page
- Integrated Home Assistant API for sensor data
- Auto-refresh of sensor values every 5 seconds
- Filter sensors by type (power, SOC)

## 1.0.0

- Initial release
- Added FastAPI and Uvicorn web server
- Added Hello World web interface
- Integrated Home Assistant Ingress for web UI access
- Web interface accessible through Home Assistant menu

