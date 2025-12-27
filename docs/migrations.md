# Datenbank-Migrationssystem

Das miniEMS Add-on verwendet ein versionsbasiertes Migrationssystem, um Datenbankschema-Änderungen zu verwalten.

## Übersicht

Das Migrationssystem:
- Verwendet die Add-on-Version aus `config.yaml` als Basis
- Führt Migrationen automatisch beim Start aus
- Verfolgt angewendete Migrationen in der `schema_migrations` Tabelle
- Führt nur ausstehende Migrationen aus (inkrementell)

## Migrationsdatei

Alle Migrationen sind in `miniems/rootfs/usr/bin/migrations.py` definiert.

## Eine neue Migration hinzufügen

### 1. Migration-Funktion erstellen

Erstellen Sie eine neue Funktion mit dem Format:
```python
def migration_X_Y_Z_description(cursor: sqlite3.Cursor):
    """
    Migration X.Y.Z: Beschreibung der Änderung

    Detaillierte Beschreibung was diese Migration macht.
    """
    print("Running migration X.Y.Z: Beschreibung")

    # Ihre Migrations-Logik hier
    cursor.execute("ALTER TABLE ...")

    print("  - Migration X.Y.Z completed successfully")
```

### 2. Migration zur Liste hinzufügen

Fügen Sie die Migration zur `MIGRATIONS` Liste hinzu (in aufsteigender Versionsreihenfolge):

```python
MIGRATIONS: List[Tuple[str, Callable, str]] = [
    ("1.0.0", migration_1_0_0_initial_schema, "Initial database schema"),
    ("1.7.0", migration_1_7_0_power_to_energy_sensors, "Convert from power sensors to energy sensors"),
    ("X.Y.Z", migration_X_Y_Z_description, "Ihre neue Migration"),  # <-- Hier hinzufügen
]
```

### 3. Version aktualisieren

Aktualisieren Sie `CURRENT_VERSION` in `migrations.py`:
```python
CURRENT_VERSION = "X.Y.Z"  # Neue Version
```

Und aktualisieren Sie die Version in `config.yaml`:
```yaml
version: "X.Y.Z"
```

## Migrations-Best Practices

1. **Idempotenz**: Migrationen sollten mehrfach ausgeführt werden können, ohne Fehler zu verursachen
   - Verwenden Sie `CREATE TABLE IF NOT EXISTS` statt `CREATE TABLE`
   - Verwenden Sie `CREATE INDEX IF NOT EXISTS` statt `CREATE INDEX`

2. **Datenverlust vermeiden**: Wenn möglich, migrieren Sie Daten statt sie zu löschen
   - Verwenden Sie `ALTER TABLE` wenn möglich
   - Erstellen Sie Backup-Tabellen wenn nötig

3. **Transaktionen**: Jede Migration wird in einer Transaktion ausgeführt
   - Bei Fehler wird automatisch ein Rollback durchgeführt
   - Verwenden Sie `cursor.execute()` für SQL-Befehle

4. **Logging**: Verwenden Sie `print()` für wichtige Schritte
   - Nutzer sehen diese Meldungen in den Logs

5. **Versionsnummern**: Verwenden Sie semantische Versionierung (MAJOR.MINOR.PATCH)
   - MAJOR: Breaking changes
   - MINOR: Neue Features (rückwärtskompatibel)
   - PATCH: Bugfixes

## Beispiel-Migrationen

### Einfache Schema-Änderung

```python
def migration_1_8_0_add_new_column(cursor: sqlite3.Cursor):
    """Migration 1.8.0: Add new column to energy_readings"""
    print("Running migration 1.8.0: Add new column")

    # Check if column already exists
    cursor.execute("PRAGMA table_info(energy_readings)")
    columns = [col[1] for col in cursor.fetchall()]

    if 'new_column' not in columns:
        cursor.execute("ALTER TABLE energy_readings ADD COLUMN new_column REAL")
        print("  - Added new_column to energy_readings")
    else:
        print("  - Column new_column already exists")

    print("  - Migration 1.8.0 completed successfully")
```

### Komplexe Migration mit Datenmigration

```python
def migration_1_9_0_restructure_table(cursor: sqlite3.Cursor):
    """Migration 1.9.0: Restructure table with data migration"""
    print("Running migration 1.9.0: Restructure table")

    # Create new table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS energy_readings_new (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp DATETIME NOT NULL,
            -- neue Struktur
        )
    """)

    # Migrate data
    cursor.execute("""
        INSERT INTO energy_readings_new (timestamp, ...)
        SELECT timestamp, ... FROM energy_readings
    """)

    # Replace old table
    cursor.execute("DROP TABLE energy_readings")
    cursor.execute("ALTER TABLE energy_readings_new RENAME TO energy_readings")

    print("  - Migration 1.9.0 completed successfully")
```

## Migrationen manuell ausführen

Migrationen werden automatisch beim Start des Add-ons ausgeführt. Sie können sie auch manuell ausführen:

```bash
python3 /usr/bin/migrations.py
```

## Aktuelle Migrationen

- **1.0.0**: Initial database schema
  - Erstellt `cost_calculations` Tabelle
  - Basis-Schema

- **1.7.0**: Convert from power sensors to energy sensors
  - Konvertiert `energy_readings` Tabelle von Power-Sensoren zu Energie-Sensoren
  - Alte Daten werden gelöscht (da Sensor-Typ sich ändert)

## Fehlerbehandlung

Wenn eine Migration fehlschlägt:
1. Die Transaktion wird automatisch zurückgerollt
2. Ein Fehler wird geloggt
3. Das Add-on startet nicht (verhindert inkonsistente Datenbank)

Um einen Fehler zu beheben:
1. Prüfen Sie die Logs: `ha addons logs local_miniems`
2. Beheben Sie den Fehler in der Migrations-Funktion
3. Starten Sie das Add-on neu

## Migrationen zurücksetzen

Um eine Migration zurückzusetzen, entfernen Sie den Eintrag aus der `schema_migrations` Tabelle:

```sql
DELETE FROM schema_migrations WHERE version = 'X.Y.Z';
```

**Warnung**: Dies sollte nur in Entwicklungsumgebungen verwendet werden!




