# Beschreibung der Kostenberechnung

**Version 1.7.0** - Aktualisiert für Energie-Sensoren (kWh) mit automatischer Sensor-Typ-Erkennung

## Übersicht

Das miniEMS-System berechnet die Energiekosten für zwei Szenarien:

1. **Mit Batterie-Strategie** (tatsächliche Kosten)
2. **Ohne Batterie-Strategie** (hypothetische Kosten)

Die Berechnung erfolgt basierend auf den tatsächlich gemessenen Sensordaten, die in der SQLite-Datenbank gespeichert sind.

## Grundlegende Datenquellen

Die Berechnung verwendet folgende Energie-Sensoren (kWh):

- **Grid Energie** (`grid_energy_kwh`): Kumulative oder täglich zurückgesetzte Energie vom/zum Netz (in kWh)
- **Batterie Lade-Energie** (`battery_charge_energy_kwh`): Kumulative oder täglich zurückgesetzte Energie zum Laden der Batterie (in kWh)
- **Batterie Entlade-Energie** (`battery_discharge_energy_kwh`): Kumulative oder täglich zurückgesetzte Energie zum Entladen der Batterie (in kWh)
- **Electricity Price** (`electricity_price`): Strompreis in €/kWh oder Cent/kWh
- **Timestamp**: Zeitstempel der Messung

**Wichtig**: Das System verwendet **Energie-Sensoren (kWh)** statt Power-Sensoren (Watt). Die Sensoren können entweder:

- **Kumulativ (total)**: Werte steigen kontinuierlich (z.B. 100 kWh → 105 kWh → 110 kWh)
- **Täglich zurückgesetzt (daily)**: Werte werden um Mitternacht auf 0 zurückgesetzt (z.B. 5 kWh → 0 kWh → 2 kWh)

Das System erkennt automatisch den Sensor-Typ und passt die Berechnung entsprechend an.

## Sensor-Typ-Erkennung

Das System erkennt automatisch, ob Energie-Sensoren kumulativ (total) oder täglich zurückgesetzt (daily) sind:

### Erkennungslogik

1. **Tageswechsel-Analyse**: Das System prüft, ob Werte am Tageswechsel signifikant fallen (>50% Drop)
2. **Trend-Analyse**: Das System prüft, ob Werte überwiegend steigen (kumulativ) oder variieren (täglich)
3. **Entscheidung**:
   - Wenn Tageswechsel-Drops erkannt werden → Sensor-Typ: `"daily"`
   - Wenn Werte überwiegend steigen → Sensor-Typ: `"total"`
   - Standard (bei Unklarheit) → Sensor-Typ: `"total"` (sicherere Annahme)

### Einheiten-Normalisierung

Alle Energie-Werte werden automatisch auf kWh normalisiert:

- **kWh**: Unverändert
- **Wh**: Durch 1000 geteilt → kWh
- **MWh**: Mit 1000 multipliziert → kWh

Die Normalisierung erfolgt beim Abruf der Sensor-Werte aus Home Assistant, bevor sie in der Datenbank gespeichert werden.

## Berechnung der Energie-Differenz

Da die Sensoren Energie-Werte (kWh) liefern, wird die Differenz zwischen zwei Messungen direkt berechnet:

### Für kumulative Sensoren (total):

```
Energie_Differenz = aktueller_Wert - vorheriger_Wert
```

**Beispiel:**

- Vorheriger Wert: 100 kWh
- Aktueller Wert: 105 kWh
- Differenz: 5 kWh

### Für täglich zurückgesetzte Sensoren (daily):

```
Wenn Reset erkannt (Wert < 50% des vorherigen Werts am Tageswechsel):
    Energie_Differenz = aktueller_Wert  (Start bei 0)
Sonst:
    Energie_Differenz = aktueller_Wert - vorheriger_Wert
```

**Beispiel mit Reset:**

- Vorheriger Wert (23:59): 5 kWh
- Aktueller Wert (00:01): 0.5 kWh (Reset erkannt)
- Differenz: 0.5 kWh (täglicher Startwert)

**Beispiel ohne Reset:**

- Vorheriger Wert: 2 kWh
- Aktueller Wert: 3 kWh
- Differenz: 1 kWh

## Berechnung mit Batterie-Strategie (Tatsächliche Kosten)

### Formel

```
Kosten_mit = Σ (Grid_Import_kWh × Preis_€/kWh)
```

### Schritt-für-Schritt Berechnung

Für jeden Messpunkt in der Datenbank:

1. **Energie-Differenz berechnen**

   - Grid Energie-Differenz: `grid_energy_diff = calculate_energy_difference(grid_energy_prev, grid_energy_curr, sensor_type, ...)`
   - Berücksichtigt automatisch den Sensor-Typ (total oder daily)

2. **Grid Import berechnen**

   - Nur positive Differenzen werden als Import gezählt
   - `grid_import_kwh = max(0, grid_energy_diff)`
   - Negative Werte = Export (werden nicht in Kosten einbezogen)

3. **Preis umrechnen**

   - Falls Preis > 1.0: Umrechnung von Cent in € (`price_eur = price / 100.0`)
   - Sonst: Preis bereits in €

4. **Kosten akkumulieren**
   - `cost_with += grid_import_kwh × price_eur`

### Wichtiger Hinweis

Die Kosten "mit Batterie" sind die **tatsächlichen Kosten**, die entstehen, wenn die Batterie gemäß der konfigurierten Strategie geladen wird. Der Grid Import enthält bereits die Energie, die zum Laden der Batterie verwendet wurde.

## Berechnung ohne Batterie-Strategie (Hypothetische Kosten)

### Formel

```
Kosten_ohne = Σ (Net_Import_ohne_Batterie_kWh × Preis_€/kWh)
```

wobei:

```
Net_Import_ohne_Batterie_kWh = Grid_Import_kWh - Batterie_Laden_kWh + Batterie_Entladung_kWh
```

### Schritt-für-Schritt Berechnung

Für jeden Messpunkt:

1. **Energie-Differenzen berechnen**

   - Grid Energie-Differenz: `grid_energy_diff` (wie oben)
   - Batterie Lade-Energie-Differenz: `battery_charge_diff = calculate_energy_difference(battery_charge_prev, battery_charge_curr, sensor_type, ...)`
   - Batterie Entlade-Energie-Differenz: `battery_discharge_diff = calculate_energy_difference(battery_discharge_prev, battery_discharge_curr, sensor_type, ...)`
   - Alle Differenzen berücksichtigen automatisch den Sensor-Typ

2. **Grid Import berechnen**

   - `grid_import_kwh = max(0, grid_energy_diff)`

3. **Hypothetischen Net Import berechnen**

   - Ohne Batterie würde:
     - **Nicht** vom Netz geladen werden (Batterieladen entfernen)
     - **Stattdessen** vom Netz bezogen werden müssen (Batterieentladung hinzufügen)
   - `net_import_without_battery_kwh = grid_import_kwh - battery_charge_diff + battery_discharge_diff`
   - Sicherstellen, dass Wert nicht negativ: `max(0, net_import_without_battery_kwh)`

4. **Kosten akkumulieren**
   - `cost_without += net_import_without_battery_kwh × price_eur`

### Wichtiger Hinweis

Die Kosten "ohne Batterie" sind **hypothetisch** und zeigen, was die Kosten wären, wenn:

- Die Batterie nicht vom Netz geladen würde
- Die Energie, die die Batterie liefert, stattdessen vom Netz bezogen werden müsste

## Ersparnis

```
Ersparnis = Kosten_ohne - Kosten_mit
```

Die Ersparnis zeigt, wie viel Geld durch die Batterie-Strategie gespart wird.

## Szenario: Zeitslots mit Strompreisen

### Strategie-Typ: "schedule"

Bei der Zeitplan-basierten Strategie werden Zeitslots mit individuellen Preisen pro kWh konfiguriert.

### Batterie-Ladeentscheidung

Die Funktion `should_charge_battery()` in `utils.py` bestimmt, ob die Batterie geladen werden soll:

1. **Preis aus Zeitslot ermitteln**

   - `get_price_for_time()` findet den passenden Zeitslot für den aktuellen Zeitpunkt
   - Gibt den Preis für diesen Zeitslot zurück (oder Standard-Preis, falls kein Slot passt)

2. **Preis-Vergleich**

   - Batterie wird geladen, wenn: `schedule_price < price_threshold`
   - Der `price_threshold` ist in der Konfiguration definiert

3. **Wochentag-Prüfung**
   - Nur aktive Zeitslots für den aktuellen Wochentag werden berücksichtigt

### Kostenberechnung

**Wichtig**: Die Zeitslots werden **nur** verwendet, um zu entscheiden, **wann** die Batterie geladen werden soll. Die tatsächliche Kostenberechnung basiert auf den **real gemessenen Strompreisen** vom `electricity_price_sensor` zum Zeitpunkt der Messung.

Die Preise aus den Zeitslots dienen **nicht** als Grundlage für die Kostenberechnung selbst, sondern nur als Kriterium für die Ladeentscheidung der Batterie im "Zeitplan"-Modus.

## Beispiel-Berechnung

**Annahme**: Alle Sensoren sind kumulativ (total)

**Zeitpunkt 1 (23:00, Nachtstrom):**

- Grid Energie vorher: 100 kWh
- Grid Energie aktuell: 100.00388 kWh
- Grid Energie-Differenz: 0.00388 kWh (Import)
- Battery Charge Energie vorher: 50 kWh
- Battery Charge Energie aktuell: 50.00194 kWh
- Battery Charge Differenz: 0.00194 kWh
- Electricity Price: 0.15 €/kWh (gemessen)

**Mit Batterie:**

- Grid Import: 0.00388 kWh
- Kosten: 0.00388 × 0.15 = 0.000582 €

**Ohne Batterie:**

- Grid Import: 0.00388 kWh
- Batterie-Laden: 0.00194 kWh (wird entfernt)
- Batterie-Entladung: 0 kWh (keine Entladung)
- Net Import: 0.00388 - 0.00194 + 0 = 0.00194 kWh
- Kosten: 0.00194 × 0.15 = 0.000291 €

**Zeitpunkt 2 (14:00, Tagstrom, Batterie entlädt):**

- Grid Energie vorher: 100.00388 kWh
- Grid Energie aktuell: 100.00485 kWh
- Grid Energie-Differenz: 0.00097 kWh (Import)
- Battery Discharge Energie vorher: 30 kWh
- Battery Discharge Energie aktuell: 30.00291 kWh
- Battery Discharge Differenz: 0.00291 kWh
- Electricity Price: 0.25 €/kWh (gemessen)

**Mit Batterie:**

- Grid Import: 0.00097 kWh
- Kosten: 0.00097 × 0.25 = 0.000243 €

**Ohne Batterie:**

- Grid Import: 0.00097 kWh
- Batterie-Laden: 0 kWh
- Batterie-Entladung: 0.00291 kWh (muss vom Netz kommen)
- Net Import: 0.00097 - 0 + 0.00291 = 0.00388 kWh
- Kosten: 0.00388 × 0.25 = 0.00097 €

## Beispiel mit täglich zurückgesetzten Sensoren

**Annahme**: Grid Energie-Sensor ist täglich zurückgesetzt (daily)

**Zeitpunkt 1 (23:59, vor Tageswechsel):**

- Grid Energie: 5 kWh (täglicher Wert)

**Zeitpunkt 2 (00:01, nach Tageswechsel):**

- Grid Energie: 0.5 kWh (Reset erkannt, neuer Tag startet bei 0)
- Grid Energie-Differenz: 0.5 kWh (täglicher Startwert, nicht 0.5 - 5 = -4.5)

**Zeitpunkt 3 (00:08, später am Tag):**

- Grid Energie: 1.5 kWh
- Grid Energie-Differenz: 1.5 - 0.5 = 1.0 kWh (normale Differenz)

## Zusammenfassung

1. **Energie-Sensoren**: Das System verwendet kumulative oder täglich zurückgesetzte Energie-Sensoren (kWh) statt Power-Sensoren (Watt)
2. **Automatische Erkennung**: Sensor-Typen werden automatisch erkannt (total oder daily)
3. **Automatische Normalisierung**: Einheiten werden automatisch auf kWh normalisiert (Wh → kWh, MWh → kWh)
4. **Direkte Differenzen**: Energie-Differenzen werden direkt aus Sensor-Werten berechnet (keine Zeitintegration nötig)
5. **Mit Batterie**: Tatsächliche Kosten basierend auf gemessenem Grid Import
6. **Ohne Batterie**: Hypothetische Kosten, wenn Batterie nicht verwendet würde
7. **Zeitslots**: Bestimmen nur, wann geladen wird, nicht die tatsächlichen Preise
8. **Tatsächliche Preise**: Werden vom `electricity_price` Sensor gemessen
9. **Ersparnis**: Differenz zwischen beiden Szenarien

Die Berechnung erfolgt iterativ für jeden Messpunkt in der Datenbank und summiert die Kosten über den gesamten Zeitraum. Die Sensor-Typ-Erkennung und Einheiten-Normalisierung erfolgen automatisch und transparent.
