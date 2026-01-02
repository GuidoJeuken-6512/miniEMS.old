# Modularisierung von miniems_app.py

## Ziel
Die 3039-zeilige `miniems_app.py` Datei in logische Module aufteilen, um Wartbarkeit und Übersichtlichkeit zu verbessern.

## Aktuelle Struktur
Die Datei enthält:
- 4 Background Worker (ca. 220 Zeilen)
- 26 API-Endpunkte (ca. 1500 Zeilen)
- 4 HTML-Seiten als Python-Strings (ca. 1200 Zeilen)
- Helper-Funktionen (ca. 80 Zeilen)
- FastAPI App Setup und Lifespan (ca. 40 Zeilen)

## Geplante Module

### 1. `workers.py` - Background Workers
**Datei:** `miniems/rootfs/usr/bin/workers.py`

Enthält alle Background Worker:
- `data_collection_worker()` - Sammelt Energie-Sensordaten (30s Intervall)
- `cost_calculation_worker()` - Berechnet Kosten aus Power-Sensoren (9s Intervall)
- `cost_sensor_update_worker()` - Aktualisiert HA-Sensoren (60s Intervall)
- `housekeeping_worker()` - Datenbank-Bereinigung (täglich)

**Globale Variablen:** Worker-Status-Flags und Thread-Referenzen werden als Module-Level-Variablen exportiert.

### 2. `routes/` - API-Routes (als Paket)
**Verzeichnis:** `miniems/rootfs/usr/bin/routes/`

#### `routes/__init__.py`
Registriert alle Router in der FastAPI-App.

#### `routes/sensors.py`
API-Endpunkte für Sensoren:
- `GET /api/sensors/energy`
- `GET /api/sensors/power`
- `GET /api/sensors/soc`
- `GET /api/sensors/all`
- `GET /api/sensor/{entity_id}`
- `GET /api/sensors/values`

#### `routes/config.py`
Konfigurations-Endpunkte:
- `GET /api/config`
- `POST /api/config`
- `POST /api/schedule/validate`

#### `routes/energy_costs.py`
Energiekosten-Endpunkte:
- `GET /api/energy-costs/current`
- `GET /api/energy-costs/history`
- `GET /api/energy-costs/daily-history`
- `GET /api/energy-costs/hourly-today`
- `GET /api/energy-costs/breakdown`

**Hinweis:** Duplikate entfernen (Zeilen 2832-3006 sind Duplikate von 2832-2950).

#### `routes/logs.py`
Log-Endpunkte:
- `GET /api/logs`

#### `routes/health.py`
Health-Check:
- `GET /api/health`

### 3. `pages.py` - HTML-Seiten
**Datei:** `miniems/rootfs/usr/bin/pages.py`

Enthält alle HTML-Seiten als Funktionen, die HTML-Strings zurückgeben:
- `get_main_page()` - Hauptseite (`/`)
- `get_config_page()` - Konfigurationsseite (`/config`)
- `get_logs_page()` - Logs-Seite (`/logs`)
- `get_energy_costs_page()` - Energiekosten-Seite (`/energy-costs`)

### 4. `helpers.py` - Helper-Funktionen
**Datei:** `miniems/rootfs/usr/bin/helpers.py`

Enthält Helper-Funktionen:
- `get_bashio_config()`
- `set_bashio_config()`
- `get_ha_api_url()`
- `get_ha_token()`

### 5. `cache.py` - Sensor-Cache
**Datei:** `miniems/rootfs/usr/bin/cache.py`

Enthält Sensor-Cache-Logik:
- Cache-Dictionaries (`sensor_cache`, `sensor_cache_timestamp`)
- `CACHE_TTL` Konstante
- Cache-Funktionen für `get_sensor_values()`

## Neue Struktur von miniems_app.py

Die Hauptdatei wird auf ca. 200-300 Zeilen reduziert und enthält nur noch:
- FastAPI App-Initialisierung
- CORS-Middleware
- Lifespan-Management (startet/stoppt Workers)
- Route-Registrierung
- Icon-Endpunkt (`/icon.png`)

## Implementierungsschritte

1. **Workers extrahieren:**
   - Erstelle `workers.py` mit allen 4 Worker-Funktionen
   - Exportiere Worker-Status-Variablen
   - Importiere in `miniems_app.py`

2. **Routes extrahieren:**
   - Erstelle `routes/` Verzeichnis mit `__init__.py`
   - Erstelle separate Route-Module (sensors, config, energy_costs, logs, health)
   - Verwende FastAPI Router (`APIRouter`) für jede Route-Gruppe
   - Registriere Router in `routes/__init__.py`
   - Importiere und registriere in `miniems_app.py`

3. **HTML-Seiten extrahieren:**
   - Erstelle `pages.py` mit allen HTML-Funktionen
   - Importiere in `miniems_app.py` und verwende als Route-Handler

4. **Helper-Funktionen extrahieren:**
   - Erstelle `helpers.py` mit allen Helper-Funktionen
   - Importiere in `miniems_app.py` und Route-Modulen

5. **Cache extrahieren:**
   - Erstelle `cache.py` mit Cache-Logik
   - Verschiebe Cache-Funktionalität aus `get_sensor_values()`

6. **Bereinigung:**
   - Entferne Duplikate (z.B. doppelte `/api/energy-costs/current` Endpunkte)
   - Aktualisiere Imports in allen Modulen
   - Teste alle Endpunkte

## Vorteile

- **Wartbarkeit:** Jedes Modul hat eine klare Verantwortlichkeit
- **Übersichtlichkeit:** Hauptdatei wird von 3039 auf ~300 Zeilen reduziert
- **Testbarkeit:** Module können einzeln getestet werden
- **Erweiterbarkeit:** Neue Routes können einfach hinzugefügt werden

## Dateistruktur nach Modularisierung

```
miniems/rootfs/usr/bin/
├── miniems_app.py          (~300 Zeilen - Hauptdatei)
├── workers.py              (~220 Zeilen - Background Workers)
├── pages.py                (~1200 Zeilen - HTML-Seiten)
├── helpers.py              (~80 Zeilen - Helper-Funktionen)
├── cache.py                (~50 Zeilen - Cache-Logik)
├── routes/
│   ├── __init__.py         (~50 Zeilen - Router-Registrierung)
│   ├── sensors.py          (~150 Zeilen - Sensor-Routes)
│   ├── config.py           (~200 Zeilen - Config-Routes)
│   ├── energy_costs.py     (~250 Zeilen - Energy-Costs-Routes)
│   ├── logs.py             (~80 Zeilen - Log-Routes)
│   └── health.py           (~20 Zeilen - Health-Check)
├── config.py               (bestehend)
├── database.py             (bestehend)
├── cost_calculation.py     (bestehend)
├── ha_integration.py       (bestehend)
├── utils.py                (bestehend)
├── const.py                (bestehend)
└── migrations.py           (bestehend)
```

## Wichtige Hinweise

- Alle Imports müssen korrekt aktualisiert werden
- Globale Variablen (Worker-Status) müssen als Module-Level-Variablen exportiert werden
- FastAPI Router müssen korrekt in der Haupt-App registriert werden
- HTML-Seiten bleiben als Python-Strings (keine Template-Engine)
- Duplikate müssen entfernt werden (z.B. doppelte `/api/energy-costs/current` Endpunkte)

## To-Do Liste

1. ✅ Erstelle `workers.py` und verschiebe alle 4 Background Worker-Funktionen dorthin
2. ✅ Erstelle `helpers.py` und verschiebe Helper-Funktionen (get_bashio_config, get_ha_api_url, get_ha_token) dorthin
3. ✅ Erstelle `cache.py` und verschiebe Sensor-Cache-Logik dorthin
4. ✅ Erstelle `routes/` Verzeichnis mit `__init__.py` und einzelnen Route-Modulen (sensors, config, energy_costs, logs, health)
5. ✅ Erstelle `pages.py` und verschiebe alle HTML-Seiten-Funktionen dorthin
6. ✅ Refaktoriere `miniems_app.py`: Entferne extrahierte Code-Blöcke, importiere neue Module, registriere Router
7. ✅ Entferne doppelte API-Endpunkte (z.B. `/api/energy-costs/current` erscheint zweimal)
8. ✅ Teste alle API-Endpunkte und HTML-Seiten nach der Modularisierung

