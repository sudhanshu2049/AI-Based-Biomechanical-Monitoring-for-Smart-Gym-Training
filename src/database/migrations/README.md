# Athlete schema migration

Run the additive migration once before starting a camera capture:

```powershell
.\.venv\Scripts\python.exe -m src.database.migrations.add_athletes
```

It creates `athletes` if absent and adds nullable `workout_sessions.athlete_id`
with an index and a foreign key. It never updates existing sessions, so their
new athlete ID remains `NULL`. The migration can be rerun after a partial DDL
run; MySQL DDL implicitly commits each additive step. It does not drop or
recreate any table.

Create and list athlete profiles:

```powershell
.\.venv\Scripts\python.exe -m src.database.athlete_cli create --name "Athlete Name" --age 25 --height-cm 175 --weight-kg 70
.\.venv\Scripts\python.exe -m src.database.athlete_cli list
.\.venv\Scripts\python.exe -m src.database.athlete_cli sessions --athlete-id 1
.\.venv\Scripts\python.exe -m src.database.athlete_cli assign --session-id 42 --athlete-id 1
```

The camera asks the operator to choose one of the listed athletes before
opening the camera. Every new workout session receives that explicit ID.
Older sessions stay unassigned unless the `assign` command is run explicitly.
