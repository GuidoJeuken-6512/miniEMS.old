# Kostenarten in miniEMS

miniEMS berechnet und vergleicht drei verschiedene Kostenarten ("Kostenarten") für den Energieverbrauch eines Haushalts. Diese werden für verschiedene Zeiträume (z.B. täglich, monatlich, gesamt) aggregiert und als Sensoren in Home Assistant bereitgestellt.

## 1. Hauskosten (Hypothetisch, ohne PV/Batterie)

- **Definition:** Die reinen Stromkosten, wenn der gesamte Verbrauch aus dem Netz bezogen würde (ohne Eigenverbrauch durch PV oder Batterie).
- **Berechnung:**
  - Summe aller importierten Netz-Energie (kWh) × aktueller Strompreis (€/kWh)
  - Keine Berücksichtigung von PV-Eigenverbrauch oder Einspeisung.
- **Sensor:** `sensor.miniems_house_cost_{period}`

## 2. Hauskosten inkl. PV (Tatsächlich, mit PV-Eigenverbrauch)

- **Definition:** Die tatsächlichen Stromkosten unter Berücksichtigung des Eigenverbrauchs durch die PV-Anlage (ohne Batterie).
- **Berechnung:**
  - Netzbezug (kWh) × Strompreis (€/kWh)
  - Abzüglich: PV-Eigenverbrauch (kWh) × Strompreis (€/kWh)
  - Zuzüglich: Einspeisung (kWh) × Einspeisevergütung (Feed-in-Tarif)
- **Sensor:** `sensor.miniems_house_cost_with_pv_{period}`

## 3. Gesamtkosten (Tatsächlich, mit PV und Batterie)

- **Definition:** Die tatsächlichen Stromkosten unter Berücksichtigung von PV-Eigenverbrauch **und** Batteriespeicher.
- **Berechnung:**
  - Netzbezug (kWh) × Strompreis (€/kWh)
  - Abzüglich: PV- und Batterie-Eigenverbrauch (kWh) × Strompreis (€/kWh)
  - Zuzüglich: Einspeisung (kWh) × Einspeisevergütung (Feed-in-Tarif)
- **Sensor:** `sensor.miniems_cost_{period}`

## Zeiträume

- `{period}` steht für: `daily`, `monthly`, `total` usw.

## Datenquellen

- Sensorwerte werden aus Home Assistant gelesen (z.B. PV-Leistung, Netzbezug, Einspeisung).
- Preise und Tarife sind in der Konfiguration hinterlegt.

## Beispiel für die Berechnung (vereinfacht)

```
Hauskosten (hypothetisch) = Gesamtverbrauch × Strompreis
Hauskosten inkl. PV = Netzbezug × Strompreis - PV-Eigenverbrauch × Strompreis + Einspeisung × Einspeisevergütung
Gesamtkosten (mit PV+Batterie) = Netzbezug × Strompreis - (PV-Eigenverbrauch + Batterie-Eigenverbrauch) × Strompreis + Einspeisung × Einspeisevergütung
```

## Hinweise

- Die tatsächliche Berechnung erfolgt in `cost_calculation.py` und wird regelmäßig durch einen Hintergrund-Worker ausgeführt.
- Die aggregierten Werte werden in der SQLite-Datenbank gespeichert und für die Sensoren aufbereitet.
- Die Sensoren werden regelmäßig an Home Assistant gemeldet.

---

**Siehe auch:**

- [miniems/rootfs/usr/bin/cost_calculation.py](../miniems/rootfs/usr/bin/cost_calculation.py)
- [miniems/rootfs/usr/bin/workers.py](../miniems/rootfs/usr/bin/workers.py)
- [miniems/DOCS.md](../miniems/DOCS.md)
