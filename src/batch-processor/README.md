# Batch Processor (Python)

Imports access logs of external systems (XML files in an input folder) into PostgreSQL.
Runs as its own container, separate from the REST API and the workers.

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

```
INFO  [batch_processor.batch_job] Batch run started: 3 file(s) matching '*.xml' in /data/input
INFO  [batch_processor.batch_job] Imported 'access-log-mobile-app-2026-11-29.xml': 2 entries from 'mobile-app' for 2026-11-29
...
INFO  [batch_processor.batch_job] Batch run finished: 3 file(s) imported, 0 failed, 8 entries stored
```

Database queries:

```powershell
# all imported rows
docker exec dms-postgres psql -U dms_user -d dms_db -c "SELECT document_id, access_date, source_system, access_count, source_file FROM document_access_log ORDER BY access_date, source_system, document_id;"

# total accesses per document, with the title if the document exists in the DMS
docker exec dms-postgres psql -U dms_user -d dms_db -c "SELECT l.document_id, d.title, SUM(l.access_count) AS total_accesses FROM document_access_log l LEFT JOIN documents d ON d.id = l.document_id GROUP BY l.document_id, d.title ORDER BY total_accesses DESC;"
```

Run the import again without restarting everything: `docker compose start batch-processor`.

## Configuration (environment variables)

| Variable | Default | |
|---|---|---|
| `POSTGRES_HOST` / `POSTGRES_PORT` / `POSTGRES_DB` | `postgres-db` / `5432` / `dms_db` | |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` | – | required |
| `BATCH_INPUT_DIR` | `/data/input` | folder with the XML files |
| `BATCH_MAX_FILE_BYTES` | `10485760` (10 MB) | larger files are rejected |
| `LOG_LEVEL` | `INFO` | |

Not yet implemented (second half of sprint 6 task 2): daily schedule, configurable filename pattern,
archiving/removing processed files. Hooks: `FILE_PATTERN` in `batch_job.py`, `TODO` in `__main__.py`,
`BatchResult.processed_files` lists the files to archive.

## Security

The files come from external systems and are treated as untrusted:

- No DTDs, no entity expansion, no network access while parsing (blocks XXE and "billion laughs" attacks).
- Every file must match the XSD before any value is used; size limit per file.
- Values are passed to SQL as parameters, never concatenated (no SQL injection).
- File names are sanitized before logging (no log injection); symlinks are not followed.
- The container runs as a non-root user and mounts the input folder read-only.

## Tests

Tests run automatically during `docker compose build` (build fails if a test fails or coverage drops below 70 %).
