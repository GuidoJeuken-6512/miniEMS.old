# Analyse der Kostenberechnung und Verbesserungsvorschläge

## Aktuelle Berechnungslogik im Add-on (Stand 2026)

Die Kostenberechnung im Add-on erfolgt in der Funktion `calculate_cost_increment` (siehe `cost_calculation.py`). Die wichtigsten Schritte sind:

1. **Eingabewerte:**

   - `grid_power_w`: Aktuelle Netzleistung (Watt, positiv = Bezug, negativ = Einspeisung)
   - `electricity_price`: Strompreis (€/kWh oder Cent/kWh)
   - `feed_in_tariff`: Einspeisevergütung (€/kWh)
   - `update_interval`: Messintervall (Sekunden)

2. **Validierung:**

   - Werte werden auf Plausibilität geprüft (z.B. keine NaN, keine unrealistischen Werte).

3. **Preiseinheit:**

   - Preise > 1.0 werden als Cent/kWh interpretiert und in €/kWh umgerechnet.

4. **Delta-Berechnung:**

   - Die Zeitdifferenz zum letzten Messpunkt wird berechnet (Fallback: update_interval).
   - Bei zu großen oder zu kleinen Deltas wird die Berechnung übersprungen.

5. **Energieermittlung:**

   - Import: `grid_import_w = max(0, grid_power_w)`
   - Export: `grid_export_w = max(0, -grid_power_w)`
   - Umrechnung in kWh: `(Watt / 1000) * Zeit (h)`

6. **Kostenberechnung:**

   - Bezugskosten: `cost_import_eur = grid_import_kwh * price_eur`
   - Einspeiseerlös: `revenue_export_eur = grid_export_kwh * feed_in_tariff`
   - Nettokosten: `net_cost_eur = cost_import_eur - revenue_export_eur`

7. **Persistenz:**
   - Die berechneten Werte werden in der Datenbank gespeichert.

**Hinweis:**
_Batterie-Ladung/Entladung und Zeitzonen-Preise werden aktuell nicht explizit berücksichtigt. Die Logik ist robust gegen Ausreißer und Neustarts, aber vereinfacht gegenüber einer vollständigen Energiemanagement-Analyse._

## Vergleich: YAML-Automatisierung vs. Add-on Implementierung

### YAML-Automatisierung (Referenz)

**Stärken:**

- ✅ Präzise Zeitberechnung: Trackt alle 9 Sekunden
- ✅ Korrekte Energieberechnung: `Energie = (Leistung / 1000) × (Zeitdifferenz / 3600)`
- ✅ Berücksichtigt Battery-Ladung und -Entladung separat
- ✅ Zeitzonen-basierte Preisberechnung
- ✅ Korrekte Logik: `Netto-Import = Import - Ladung + Entladung`

**Berechnungslogik:**

```
Tatsächliche Kosten = Σ(Import_Zeitzone × Preis_Zeitzone)

Hypothetische Kosten = Σ((Import - Ladung + Entladung)_Zeitzone × Preis_Zeitzone)

Ersparnis = Hypothetische Kosten - Tatsächliche Kosten
```

### Aktuelle Add-on Implementierung

**Probleme identifiziert:**

1. **❌ Falsche Zeitberechnung**

   - Annahme: 1-Stunden-Intervalle (Zeile 587-589)
   - Realität: Datenpunkte können unterschiedliche Intervalle haben (z.B. 60 Sekunden)
   - **Folge**: Falsche Energie- und Kostenberechnung

2. **❌ Vereinfachte Battery-Logik**

   - Annahme: "50% Reduktion wenn geladen" (Zeile 596)
   - Realität: Battery-Ladung sollte vollständig vom Grid-Import abgezogen werden
   - **Folge**: Unrealistische Kostenberechnung

3. **❌ Keine Berücksichtigung von Battery-Entladung**

   - Battery-Entladung wird nicht erfasst
   - Ohne Battery müsste Entladung durch Grid-Import ersetzt werden
   - **Folge**: Falsche "ohne Battery" Berechnung

4. **❌ Keine Zeitzonen-Unterstützung**

   - Einheitlicher Preis pro Datenpunkt
   - Realität: Preise können sich über den Tag ändern
   - **Folge**: Unrealistische Kosten bei dynamischen Preisen

5. **❌ Grid Power nicht korrekt gefiltert**

   - Verwendet `grid_power` direkt (kann negativ sein = Export)
   - Sollte nur positive Werte verwenden (Import)
   - **Folge**: Export wird fälschlicherweise als kostenpflichtig behandelt

6. **❌ Battery Power nicht aufgeteilt**
   - Battery Power wird nicht in Ladung/Entladung aufgeteilt
   - Negative Werte = Ladung, Positive Werte = Entladung
   - **Folge**: Kann nicht korrekt berechnet werden

## Verbesserungsvorschläge

### 1. Korrekte Zeitberechnung

**Aktuell:**

```python
# Calculate cost for this time point (assuming 1 hour intervals)
hourly_cost = grid_power_kw * price_eur
```

**Verbessert:**

```python
# Calculate time difference from previous reading
if i > 0:
    prev_timestamp = datetime.datetime.fromisoformat(readings[i-1]["timestamp"])
    curr_timestamp = datetime.datetime.fromisoformat(timestamp)
    time_diff_seconds = (curr_timestamp - prev_timestamp).total_seconds()
    time_diff_hours = time_diff_seconds / 3600.0
else:
    # First reading: use update_interval
    time_diff_hours = config.update_interval / 3600.0

# Calculate energy: Power (kW) × Time (hours)
energy_kwh = grid_power_kw * time_diff_hours
cost = energy_kwh * price_eur
```

### 2. Korrekte Grid-Import Filterung

**Aktuell:**

```python
grid_power_kw = grid_power / 1000.0 if grid_power > 0 else 0.0
```

**Verbessert:**

```python
# Only consider positive values (import from grid)
grid_import_w = max(0, grid_power) if grid_power else 0
grid_import_kw = grid_import_w / 1000.0
```

### 3. Battery-Ladung und -Entladung trennen

**Aktuell:**

```python
# Battery power is not properly separated
```

**Verbessert:**

```python
battery_power = reading.get("battery_power", 0) or 0

# Negative = Charging, Positive = Discharging
battery_charge_w = max(0, -battery_power) if battery_power < 0 else 0
battery_discharge_w = max(0, battery_power) if battery_power > 0 else 0

battery_charge_kwh = (battery_charge_w / 1000.0) * time_diff_hours
battery_discharge_kwh = (battery_discharge_w / 1000.0) * time_diff_hours
```

### 4. Korrekte Kostenberechnung mit Battery

**Aktuell:**

```python
if should_charge and grid_power > 0:
    cost_with += hourly_cost * 0.5  # Assume 50% reduction
else:
    cost_with += hourly_cost
```

**Verbessert:**

````python
# Strategy A: With battery
# Grid import includes battery charging
grid_import_with_battery_kwh = grid_import_kw * time_diff_hours
cost_with += grid_import_with_battery_kwh * price_eur

# Strategy B: Without battery
# Remove battery charging, add battery discharging
net_import_without_battery_kwh = (
    grid_import_kw * time_diff_hours
    - battery_charge_kwh  # Would not charge from grid
    + battery_discharge_kwh  # Would need to import instead

## Kostenarten im Add-on

Im Add-on werden drei verschiedene Kosten berechnet und visualisiert:

1. **Grid-Kosten (tatsächlich)**
     - **Definition:** Tatsächliche Kosten für den Strombezug aus dem Netz, abzüglich Einspeisevergütung.
     - **Berechnung:**
         Bezugskosten: `grid_import_kwh * price_eur`
         Einspeiseerlös: `grid_export_kwh * feed_in_tariff`
         Nettokosten: `cost_import_eur - revenue_export_eur`
     - **Anzeige:** Blaue Linie im Diagramm („Grid-Kosten (tatsächlich)“)

2. **Haus-Kosten (ohne PV)**
     - **Definition:** Hypothetische Kosten, wenn der gesamte Hausverbrauch ausschließlich aus dem Netz gedeckt würde (ohne Eigenverbrauch durch PV).
     - **Berechnung:**
         `hypothetical_cost_eur = load_kwh * price_eur`
     - **Anzeige:** Rote Linie im Diagramm („Haus-Kosten“)

3. **Haus-Kosten mit PV**
     - **Definition:** Tatsächliche Kosten für den Hausverbrauch unter Berücksichtigung des Eigenverbrauchs durch PV (nur der nicht durch PV gedeckte Anteil wird berechnet).
     - **Berechnung:**
         Eigenverbrauch: `self_consumed_pv_kwh = min(pv_kwh, load_kwh)`
         `actual_cost_eur = (load_kwh - self_consumed_pv_kwh) * price_eur`
     - **Anzeige:** Grüne Linie im Diagramm („Haus-Kosten mit PV“)

---

**Verbesserungsvorschläge für alle drei Kostenarten:**
- PV-Eigenverbrauch und Hausverbrauch sollten immer mit exakten Zeitdifferenzen berechnet werden (wie bei Grid-Kosten).
- PV-Überschuss (Einspeisung) und Eigenverbrauch müssen sauber getrennt werden, um die tatsächlichen Einsparungen korrekt darzustellen.
- Dynamische Strompreise (z.B. stündlich) sollten für alle Kostenarten unterstützt werden.
- Batterie-Ladung/Entladung sollte auch in den Haus-Kosten mit PV berücksichtigt werden, um reale Eigenverbrauchsquoten und Kosten zu berechnen.


## Aktuelle Berechnungslogik im Add-on (Stand 2026)

### 5. Zeitzonen-Unterstützung (Optional, für dynamische Preise)

**Vorschlag:**

```python
def get_price_for_timestamp(timestamp: str, base_price: float, config: SensorConfig) -> float:
    """Get price for timestamp, considering time zones if configured"""
    # If time zones are configured, use them
    # Otherwise use base_price
    dt = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
    hour = dt.hour

    # Example: Low price zones
    if (2 <= hour < 6) or (12 <= hour < 16):
        return base_price * 0.8  # 20% discount
    elif 18 <= hour < 21:
        return base_price * 1.15  # 15% premium
    else:
        return base_price
````

### 6. Verbesserte Datenstruktur

**Vorschlag für `energy_readings` Tabelle:**

```sql
CREATE TABLE energy_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp DATETIME NOT NULL,
    grid_power REAL,              -- Can be negative (export)
    grid_import REAL,             -- Only positive (import)
    battery_power REAL,           -- Negative = charge, Positive = discharge
    battery_charge REAL,          -- Only positive (charge power)
    battery_discharge REAL,       -- Only positive (discharge power)
    pv_power REAL,
    electricity_price REAL,
    battery_soc REAL
);
```

## Empfohlene Implementierung

### Vollständige verbesserte `calculate_energy_costs` Funktion

```python
def calculate_energy_costs(start_date: str, end_date: str, scenario: str, config: SensorConfig):
    """Calculate energy costs for given period and scenario - IMPROVED VERSION"""
    readings = get_energy_readings(start_date, end_date)

    if not readings:
        return {
            "cost_with_strategy": 0.0,
            "cost_without_strategy": 0.0,
            "savings": 0.0,
            "data_points": []
        }

    cost_with = 0.0
    cost_without = 0.0
    data_points = []

    prev_timestamp = None

    for i, reading in enumerate(readings):
        grid_power = reading.get("grid_power", 0) or 0
        battery_power = reading.get("battery_power", 0) or 0
        price = reading.get("electricity_price")
        timestamp = reading.get("timestamp")

        if price is None:
            continue

        # Parse timestamp
        try:
            curr_timestamp = datetime.datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
        except:
            continue

        # Calculate time difference
        if prev_timestamp:
            time_diff_seconds = (curr_timestamp - prev_timestamp).total_seconds()
        else:
            # First reading: use update_interval
            time_diff_seconds = config.update_interval

        time_diff_hours = time_diff_seconds / 3600.0

        # Convert price to €/kWh
        price_eur = price
        if price > 1.0:  # Likely in Cent
            price_eur = price / 100.0

        # Grid import (only positive values)
        grid_import_w = max(0, grid_power)
        grid_import_kw = grid_import_w / 1000.0
        grid_import_kwh = grid_import_kw * time_diff_hours

        # Battery charge/discharge
        battery_charge_w = max(0, -battery_power)  # Negative = charging
        battery_discharge_w = max(0, battery_power)  # Positive = discharging

        battery_charge_kwh = (battery_charge_w / 1000.0) * time_diff_hours
        battery_discharge_kwh = (battery_discharge_w / 1000.0) * time_diff_hours

        # Strategy A: With battery (actual costs)
        # Grid import includes battery charging
        cost_with += grid_import_kwh * price_eur

        # Strategy B: Without battery (hypothetical costs)
        # Remove battery charging, add battery discharging
        net_import_without_battery_kwh = (
            grid_import_kwh
            - battery_charge_kwh  # Would not charge from grid
            + battery_discharge_kwh  # Would need to import instead
        )
        cost_without += max(0, net_import_without_battery_kwh) * price_eur

        data_points.append({
            "timestamp": timestamp,
            "cost_with": cost_with,
            "cost_without": cost_without,
            "grid_import_kwh": grid_import_kwh,
            "battery_charge_kwh": battery_charge_kwh,
            "battery_discharge_kwh": battery_discharge_kwh,
            "price": price_eur
        })

        prev_timestamp = curr_timestamp

    savings = cost_without - cost_with

    return {
        "cost_with_strategy": round(cost_with, 2),
        "cost_without_strategy": round(cost_without, 2),
        "savings": round(savings, 2),
        "data_points": data_points
    }
```

## Zusammenfassung der Verbesserungen

| Aspekt                  | Aktuell                 | Verbessert                               |
| ----------------------- | ----------------------- | ---------------------------------------- |
| **Zeitberechnung**      | ❌ Annahme 1 Stunde     | ✅ Tatsächliche Zeitdifferenz            |
| **Grid Power**          | ⚠️ Kann negativ sein    | ✅ Nur Import (positive Werte)           |
| **Battery**             | ❌ Nicht berücksichtigt | ✅ Ladung/Entladung getrennt             |
| **Kosten mit Battery**  | ❌ 50% Reduktion        | ✅ Tatsächlicher Grid-Import             |
| **Kosten ohne Battery** | ❌ Gleiche wie mit      | ✅ Import - Ladung + Entladung           |
| **Zeitzonen**           | ❌ Nicht unterstützt    | ⚠️ Optional (für zukünftige Erweiterung) |

## Prioritäten

1. **Hoch**: Zeitberechnung korrigieren
2. **Hoch**: Battery-Ladung/Entladung trennen
3. **Hoch**: Korrekte "ohne Battery" Berechnung
4. **Mittel**: Grid-Import Filterung
5. **Niedrig**: Zeitzonen-Unterstützung (optional)
