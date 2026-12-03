# Batch Processor (Python)

Imports access logs of external systems (XML files in an input folder) into PostgreSQL on a daily schedule
(default 01:00 Europe/Vienna) and archives the imported files afterwards.
Runs as its own long-running container, separate from the REST API and the workers.

```
/data/input/   access-log-*.xml        <- external systems drop their files here
      │
      ▼  daily at BATCH_SCHEDULE: parse + validate (XSD) + upsert, one transaction per file
      ├── imported  ──► /data/archive/<YYYY-MM-DD>/<file>       (or deleted / kept, BATCH_PROCESSED_ACTION)
      ├── rejected  ──► /data/error/<YYYY-MM-DD>/<file> + <file>.error.txt   (invalid content)
      └── failed    ──► stays in /data/input, retried on the next run         (e.g. database down)
```

## XML format

One file per external system and day. Each entry says how often a document was accessed.
The format is defined in [`batch_processor/parsing/access-log.xsd`](batch_processor/parsing/access-log.xsd);
every file is validated against it before anything is stored.

```xml
<?xml version="1.0" encoding="UTF-8"?>
<accessLog sourceSystem="partner-portal" date="2026-11-29">
    <entry documentId="1" accessCount="5"/>
    <entry documentId="4" accessCount="21"/>
</accessLog>
```

| Field | Rule |
|---|---|
| `sourceSystem` | required, 1-100 characters `A-Z a-z 0-9 . _ -` |
| `date` | required, `YYYY-MM-DD` |
| `entry/@documentId` | required, >= 1, at most once per file |
| `entry/@accessCount` | required, >= 0 |

Sample files: [`samples/`](samples/).

## Database

Table `document_access_log` (created by the batch processor on startup):

| Column | |
|---|---|
| `document_id`, `access_date`, `source_system` | unique together |
| `access_count` | accesses on that day |
| `source_file` | file the values came from |
| `imported_at` | time of the import |

Importing the same file again **replaces** the counts (upsert), so a repeated run never counts twice.
Each file is stored in one transaction: either the whole file is imported or nothing.

## Run and check the result

```powershell
docker compose up --build -d
docker compose logs batch-processor
```

`docker compose up` copies the sample files into the input folder (service `batch-seed`) and the
batch processor imports them right after startup (`BATCH_RUN_ON_STARTUP=true`), then waits for the schedule:

```
INFO  [batch_processor.scheduling.scheduler] Scheduler started: daily at 01:00 (Europe/Vienna)
INFO  [batch_processor.scheduling.scheduler] Running the import once on startup
INFO  [batch_processor.batch_job] Batch run started: 3 file(s) matching 'access-log-*.xml' in /data/input
INFO  [batch_processor.batch_job] Imported 'access-log-mobile-app-2026-11-29.xml': 2 entries from 'mobile-app' for 2026-11-29
INFO  [batch_processor.files.file_archiver] Archived 'access-log-mobile-app-2026-11-29.xml' to /data/archive/2026-12-03/access-log-mobile-app-2026-11-29.xml
...
INFO  [batch_processor.batch_job] Batch run finished: 3 file(s) imported, 0 rejected, 0 failed, 8 entries stored
INFO  [batch_processor.scheduling.scheduler] Next import scheduled for 2026-12-04T01:00:00+01:00
```

Database queries:

```powershell
# all imported rows
docker exec dms-postgres psql -U dms_user -d dms_db -c "SELECT document_id, access_date, source_system, access_count, source_file FROM document_access_log ORDER BY access_date, source_system, document_id;"

# total accesses per document, with the title if the document exists in the DMS
docker exec dms-postgres psql -U dms_user -d dms_db -c "SELECT l.document_id, d.title, SUM(l.access_count) AS total_accesses FROM document_access_log l LEFT JOIN documents d ON d.id = l.document_id GROUP BY l.document_id, d.title ORDER BY total_accesses DESC;"
```

Check the folders (input is empty, the files are in the archive):

```powershell
docker exec dms-batch-processor ls -R /data
```

Deliver a new file and import it without waiting until 01:00:

```powershell
docker cp my-access-log.xml dms-batch-processor:/data/input/access-log-my-system-2026-12-03.xml
docker compose restart batch-processor   # imports on startup
```

Import once and exit instead of running the scheduler (e.g. for cron or a Kubernetes CronJob):

```powershell
docker compose run --rm -e BATCH_RUN_ONCE=true batch-processor
```

## Configuration (environment variables)

| Variable | Default | |
|---|---|---|
| `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_DB` | `postgres-db` / `5432` / `dms_db` | |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | – | required |
| `BATCH_SCHEDULE` | `01:00` | daily run time(s), 24h `HH:MM`, comma-separated, e.g. `01:00,13:30` |
| `BATCH_TIMEZONE` | `Europe/Vienna` | IANA time zone of the run times (daylight saving is handled) |
| `BATCH_RUN_ON_STARTUP` | `false` (`true` in docker-compose) | additionally import once right after startup |
| `BATCH_RUN_ONCE` | `false` | import once and exit (no scheduler), exit code 1 if the database is not usable |
| `BATCH_INPUT_DIR` | `/data/input` | folder with the XML files (only the top level is read) |
| `BATCH_FILE_PATTERNS` | `*.xml` (`access-log-*.xml` in docker-compose) | glob patterns for file names, comma-separated, case-sensitive |
| `BATCH_PROCESSED_ACTION` | `archive` | `archive`, `delete` or `keep` the imported files |
| `BATCH_ARCHIVE_DIR` | `/data/archive` | archive folder, one subfolder per day; never overwrites (`name_1.xml`, ...) |
| `BATCH_ERROR_DIR` | `/data/error` | folder for rejected files; empty = rejected files stay in the input folder |
| `BATCH_MAX_FILE_BYTES` | `10485760` (10 MB) | larger files are rejected |
| `LOG_LEVEL` | `INFO` | |

Invalid values (e.g. `BATCH_SCHEDULE=1:00`, an unknown time zone, a pattern containing a path) stop the service
at startup with exit code 2 instead of being guessed.

### Design decisions

- **Own daily scheduler (standard library only)** instead of cron in the container: the configuration stays
  in environment variables, logs go to `docker compose logs`, and `docker stop` ends the wait immediately (SIGTERM).
  Runs never overlap, a failed run is logged and the service keeps running.
- **Archive only after commit**: a file is moved only after its transaction was committed. If the service
  stops in between, the file is imported again on the next run, which is harmless because the import is an upsert.
- **Rejected vs. failed**: invalid content will never succeed, so the file is set aside with a note why;
  a database problem is temporary, so the file stays and is retried.
- **New connection per run**: no idle connection has to survive the 24 hours between runs.
- **One volume for input, archive and error**: moving a file is an atomic rename on the same file system.

## Security

The files come from external systems and are treated as untrusted:

- No DTDs, no entity expansion, no network access while parsing (blocks XXE and "billion laughs" attacks).
- Every file must match the XSD before any value is used; size limit per file.
- Values are passed to SQL as parameters, never concatenated (no SQL injection).
- File names are sanitized before logging (no log injection); symlinks are not followed.
- File patterns may only match file names (no `/`, `\`, `..`), so they cannot reach files outside the input folder.
- Archived files are never overwritten; the container runs as a non-root user.

## Tests

Tests run automatically during `docker compose build` (build fails if a test fails or coverage drops below 70 %).
