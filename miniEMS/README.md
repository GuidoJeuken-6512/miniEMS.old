# Home Assistant Add-on: miniEMS

_miniEMS add-on for Home Assistant - Energy Management System mit Kostenanalyse._

![Supports aarch64 Architecture][aarch64-shield]
![Supports amd64 Architecture][amd64-shield]

[aarch64-shield]: https://img.shields.io/badge/aarch64-yes-green.svg
[amd64-shield]: https://img.shields.io/badge/amd64-yes-green.svg

## About

miniEMS ist ein Home Assistant Add-on, das ein Energy Management System mit umfassender Kostenanalyse bietet. Das Add-on bietet eine moderne Web-Oberfläche, die über Home Assistant Ingress zugänglich ist, und integriert sich nahtlos in die Home Assistant Umgebung.

## Features

- 🌐 **Moderne Web-Oberfläche** - Zugänglich über Home Assistant Ingress
- ⚡ **FastAPI-basiertes Backend** - Schnell und effizient
- 🔒 **Sichere Authentifizierung** - Über Home Assistant Ingress
- 📊 **Echtzeit-Sensor-Anzeige** - Energie-Sensoren (kWh), Batterie, Strompreis
- 🔄 **Automatische Sensor-Erkennung** - Unterstützt kumulative (total) und täglich zurückgesetzte (daily) Sensoren
- ⚙️ **Automatische Einheiten-Umrechnung** - Konvertiert Wh zu kWh automatisch
- 💰 **Energiekosten-Analyse** - Vergleich mit/ohne Batterie-Strategie
- 📈 **Grafische Visualisierung** - Chart.js-basierte Diagramme
- 🗄️ **SQLite-Datenbank** - Persistente Speicherung historischer Daten
- 🔋 **Flexible Batterie-Strategien** - Schwellwert-basiert oder Zeitplan
- 📅 **Zeitplan-Konfiguration** - Mehrere Zeitslots mit individuellen Preisen
- 🏠 **Home Assistant Integration** - Sensoren als Entities verfügbar
- ✅ **Validierung** - Automatische Prüfung von Zeitplan-Konfigurationen

## Installation

1. Dieses Repository zu deiner Home Assistant Instanz hinzufügen
2. Das "miniEMS" Add-on installieren
3. Das Add-on starten
4. Die Web-Oberfläche über das Home Assistant Menü aufrufen

## Konfiguration

Das Add-on kann über das Home Assistant Add-on Konfigurations-Panel oder über die Web-Oberfläche konfiguriert werden.

### Optionen:

#### Basis-Konfiguration:

- **`ha_api_token`**: (Optional) Long-Lived Access Token für Home Assistant API-Zugriff. Falls nicht angegeben, werden automatische Tokens verwendet (funktioniert möglicherweise nicht in allen Setups).
- **`grid_energy_sensor`**: Entity ID des Sensors für Grid-Energie (kWh, kumulativ oder täglich zurückgesetzt)
- **`pv_energy_sensor`**: Entity ID des Sensors für PV-Energie (kWh, kumulativ oder täglich zurückgesetzt)
- **`battery_charge_energy_sensor`**: Entity ID des Sensors für Batterie-Lade-Energie (kWh, kumulativ oder täglich zurückgesetzt)
- **`battery_discharge_energy_sensor`**: Entity ID des Sensors für Batterie-Entlade-Energie (kWh, kumulativ oder täglich zurückgesetzt)
- **`house_energy_sensor`**: Entity ID des Sensors für Haus-Energieverbrauch (kWh, kumulativ oder täglich zurückgesetzt)
- **`battery_soc_sensor`**: Entity ID des Sensors für Batterie State of Charge (SOC)
- **`electricity_price_sensor`**: Entity ID des Sensors für den aktuellen Strompreis (z.B. in Cent/kWh oder €/kWh)
- **`update_interval`**: Aktualisierungsintervall in Sekunden (Standard: 60)

**Hinweis zu Energie-Sensoren:**

- Das System unterstützt sowohl **kumulative (total)** als auch **täglich zurückgesetzte (daily)** Energie-Sensoren
- Die Sensor-Typen werden automatisch erkannt
- Unterstützte Einheiten: **kWh**, **Wh** (wird automatisch zu kWh umgerechnet), **MWh** (wird automatisch zu kWh umgerechnet)
- Sensoren können sowohl kumulativ (kontinuierlich steigend) als auch täglich zurückgesetzt sein (Reset auf 0 um Mitternacht)

#### Batterie-Strategie:

- **`battery_strategy_type`**: Strategie-Typ (`threshold` oder `schedule`)
  - **`threshold`**: Schwellwert-basierte Strategie - Batterie wird geladen, wenn Preis unter Schwellwert liegt
  - **`schedule`**: Zeitplan-basierte Strategie - Batterie wird nach konfiguriertem Zeitplan geladen
- **`price_threshold`**: Preis-Schwellwert in €/kWh (Standard: 0.20) - Gilt für beide Strategien
- **`charge_schedule`**: (Legacy) Einfacher Zeitplan als JSON-String: `{"start": "22:00", "end": "06:00", "days": [0,1,2,3,4,5,6]}`
- **`schedule_config`**: (Neu) Flexibler Zeitplan als JSON-String mit mehreren Zeitslots

#### Zeitplan-Konfiguration (schedule_config):

Der neue flexible Zeitplan erlaubt mehrere Zeitslots mit individuellen Preisen:

```json
{
  "time_slots": [
    {
      "start": "22:00",
      "end": "06:00",
      "price": 0.15,
      "days": [0, 1, 2, 3, 4, 5, 6]
    },
    {
      "start": "12:00",
      "end": "14:00",
      "price": 0.18,
      "days": [0, 1, 2, 3, 4]
    }
  ]
}
```

**Validierung**: Der Zeitplan wird automatisch validiert:

- Alle 24 Stunden müssen abgedeckt sein
- Keine Überschneidungen zwischen Zeitslots
- Keine Lücken im Zeitplan

**Hinweis zu Energie-Sensoren:**

- Das System erkennt automatisch, ob Sensoren kumulativ (total) oder täglich zurückgesetzt (daily) sind
- Bei täglich zurückgesetzten Sensoren wird automatisch erkannt, wenn der Wert um Mitternacht auf 0 zurückgesetzt wird
- Die Berechnung passt sich automatisch an den Sensor-Typ an
- Einheiten werden automatisch normalisiert (Wh → kWh, MWh → kWh)

### Long-Lived Access Token erstellen:

**Wichtig**: In Entwicklungsumgebungen (wie devcontainer) funktioniert der automatische `SUPERVISOR_TOKEN` möglicherweise nicht für den Zugriff auf die Home Assistant Core API. Erstelle ein Long-Lived Access Token:

1. Gehe zu Home Assistant → Einstellungen → Personen → Long-Lived Access Tokens
2. Klicke auf "Token erstellen"
3. Gib einen Namen ein (z.B. "miniEMS")
4. Kopiere den Token (er wird nur einmal angezeigt!)
5. Füge ihn in das Feld "Home Assistant API Token" auf der miniEMS Konfigurationsseite ein
6. Speichere die Konfiguration
7. Aktualisiere die Konfigurationsseite - die Sensor-Dropdowns sollten nun befüllt sein

**Hinweis**: In produktiven Home Assistant Installationen sollte der automatische Token funktionieren. Falls die Dropdowns leer sind, verwende ein Long-Lived Access Token wie oben beschrieben.

### Konfigurations-Persistenz

Die Konfiguration (einschließlich Long-Lived Access Token und allen Sensor-Auswahlen) wird automatisch in `/data/sensor_config.json` gespeichert und bleibt über Add-on Updates und Neustarts erhalten. Die Konfiguration wird automatisch geladen, wenn das Add-on startet.

**Wichtig**: Nach der Konfiguration deiner Sensoren bleiben die Einstellungen erhalten, auch wenn du das Add-on aktualisierst oder neu startest. Die Konfiguration wird im persistenten `/data` Verzeichnis gespeichert.

## Zugriff

Die Web-Oberfläche ist über die Home Assistant UI zugänglich. Nach dem Start des Add-ons kannst du darauf zugreifen über:

- **Home Assistant Menü** → **miniEMS** (falls in der Sidebar konfiguriert)
- Oder direkt über den "Open Web UI" Button im Add-on Panel

## Web-Oberfläche

Die Web-Oberfläche bietet drei Hauptbereiche:

### 1. Hauptseite

- Echtzeit-Anzeige aller konfigurierten Sensoren
- Grid Energie, PV Energie, Batterie Lade-/Entlade-Energie, Haus Energie
- Batterie SOC
- Strompreis
- Automatische Aktualisierung alle 5 Sekunden

### 2. Konfiguration

- Sensor-Auswahl über Dropdown-Menüs
- Batterie-Strategie konfigurieren (Schwellwert oder Zeitplan)
- Zeitplan-Editor mit Validierung
- Mehrere Zeitslots hinzufügen/entfernen
- Wochentage-Auswahl pro Zeitslot

### 3. Energiekosten

- Kostenvergleich mit/ohne Batterie-Strategie
- Grafische Visualisierung mit Chart.js
- Zeitraum-Auswahl (heute, diese Woche, dieser Monat)
- Kostenübersicht mit Ersparnis-Berechnung

## API Endpoints

### Web-Interface:

- `GET /` - Hauptseite
- `GET /config` - Konfigurationsseite
- `GET /energy-costs` - Energiekosten-Seite

### API:

- `GET /api/health` - Health Check (gibt JSON zurück)
- `GET /api/sensors/energy` - Liste aller Energie-Sensoren (kWh)
- `GET /api/sensors/soc` - Liste aller SOC-Sensoren
- `GET /api/sensors/all` - Liste aller Sensoren
- `GET /api/sensors/values` - Aktuelle Werte aller konfigurierten Sensoren
- `GET /api/sensor/{entity_id}` - Wert eines spezifischen Sensors
- `GET /api/config` - Aktuelle Konfiguration
- `POST /api/config` - Konfiguration speichern
- `POST /api/schedule/validate` - Zeitplan validieren
- `GET /api/energy-costs/compare` - Kostenvergleich für Zeitraum
- `GET /api/energy-costs/sensors` - Liste aller Kosten-Sensoren
- `POST /api/energy-costs/calculate` - Kosten berechnen

## Home Assistant Integration

Das Add-on erstellt automatisch Sensoren in Home Assistant für die Kostenanalyse:

### Sensor-Namenskonvention:

- `sensor.miniems_cost_with_batterie_grid_load_{period}` - Kosten mit Batterie
- `sensor.miniems_cost_without_batterie_grid_load_{period}` - Kosten ohne Batterie
- `sensor.miniems_cost_savings_batterie_grid_load_{period}` - Ersparnis

### Perioden:

- `today` - Heute
- `week` - Diese Woche
- `month` - Dieser Monat

### Beispiel:

- `sensor.miniems_cost_with_batterie_grid_load_today`
- `sensor.miniems_cost_savings_batterie_grid_load_week`

Diese Sensoren werden stündlich aktualisiert und können in Home Assistant Dashboards und Automatisierungen verwendet werden.

## Datenbank

Das Add-on verwendet eine SQLite-Datenbank (`/data/energy_data.db`) zur Speicherung:

- **energy_readings**: Historische Sensordaten (Grid Energie, Battery Lade-/Entlade-Energie, PV Energie, Haus Energie, Preis, SOC)
- **cost_calculations**: Berechnete Kosten für verschiedene Szenarien und Perioden
- **schema_migrations**: Verfolgt angewendete Datenbank-Migrationen

Die Datenbank wird automatisch erstellt und verwaltet. Das System verwendet ein **versionsbasiertes Migrationssystem**, um Schema-Änderungen zu verwalten. Historische Daten können für zukünftige Analysen und Erweiterungen verwendet werden.

### Datenbank-Migrationen

Das Add-on verwendet ein automatisches Migrationssystem:

- Migrationen werden basierend auf der Add-on-Version ausgeführt
- Nur ausstehende Migrationen werden angewendet
- Alle Migrationen werden in der `schema_migrations` Tabelle dokumentiert
- Siehe [docs/migrations.md](../docs/migrations.md) für Details

## Architektur

Das Add-on verwendet eine modulare Python-Struktur:

- **`miniems_app.py`** - FastAPI Hauptanwendung
- **`config.py`** - Konfigurationsverwaltung
- **`database.py`** - SQLite Datenbank-Operationen
- **`migrations.py`** - Datenbank-Migrationssystem
- **`cost_calculation.py`** - Kostenberechnungslogik
- **`ha_integration.py`** - Home Assistant API Integration
- **`utils.py`** - Zentrale Hilfsfunktionen (Zeitplan-Validierung, Sensor-Typ-Erkennung, Einheiten-Umrechnung, etc.)

## Support

Bei Problemen oder Fragen:

1. Prüfe die Add-on Logs in Home Assistant
2. Stelle sicher, dass alle Sensoren korrekt konfiguriert sind
3. Verwende ein Long-Lived Access Token, falls Sensor-Dropdowns leer sind
4. Validiere deine Zeitplan-Konfiguration über die Web-Oberfläche

## Version

Aktuelle Version: **1.7.0**

Siehe [CHANGELOG.md](./CHANGELOG.md) für detaillierte Änderungen.
