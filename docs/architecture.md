git# Architecture

![Semester Project Architecture](architecture-diagram.png)

> The diagram source is [`docs/architecture-diagram.svg`](architecture-diagram.svg) (the PNG is rendered from it).
> All services run with `docker compose up -d --build` from [`docker-compose.yml`](../docker-compose.yml).

---

## Overview

The Paperless Document Management System is a **monorepo** of several services that run together with Docker Compose.
Users upload PDF documents. The system then:

1. stores the file in **RustFS** (S3-compatible object storage),
2. stores the metadata in **PostgreSQL**,
3. runs **OCR** on it asynchronously (via **RabbitMQ**),
4. indexes the extracted text in **Elasticsearch** for full-text search,
5. creates a **summary** with **Google Gemini**.

Separately, a **batch processor** imports daily XML access logs from external systems into PostgreSQL.

Two integration styles are used:

| Style | Where | Why |
|---|---|---|
| **Synchronous HTTP (REST)** | Browser / mobile app → nginx → REST API | the user waits for an answer (list, upload, search, edit) |
| **Asynchronous messaging (RabbitMQ)** | REST API ↔ OCR worker ↔ GenAI worker | OCR and AI take seconds to minutes; the user should not wait, and the work can be retried or scaled |
| **Scheduled batch (files)** | external systems → volume → batch processor | external data arrives as files; processed once a day at night |

---

## Components

**Developed by us** (blue in the diagram):

| Component | Folder | Technology | Responsibility |
|---|---|---|---|
| PaperlessWebUI | [`src/web-ui`](../src/web-ui) | React + Vite, served by nginx | Web interface; nginx also proxies `/api/*` to the REST API |
| PaperlessREST | [`src/rest-api`](../src/rest-api) | Java 25, Spring Boot | REST API, business logic, stores files and metadata, sends OCR jobs, receives results |
| OcrWorker | [`src/ocr-worker`](../src/ocr-worker) | Python, Tesseract, Ghostscript | OCR of the PDFs, indexing in Elasticsearch, hands the text on to the GenAI worker |
| GenAIWorker | [`src/genai-worker`](../src/genai-worker) | Python | Creates a summary of the OCR text with Google Gemini |
| BatchProcessor | [`src/batch-processor`](../src/batch-processor) | Python, lxml, psycopg | Imports XML access logs daily at 01:00 into PostgreSQL |
| worker-common | [`src/worker-common`](../src/worker-common) | Python library | Shared start/stop logic of the Python workers (no own container) |
| Mobile App | [`src/mobile-app`](../src/mobile-app) | React Native, Expo | Smartphone client with the same features as the web UI (runs on the phone, not in Docker) |

**Existing services** (grey in the diagram):

| Service | Image | Purpose |
|---|---|---|
| PostgreSQL | `postgres:16-alpine` | relational database |
| RabbitMQ | `rabbitmq:4-management-alpine` | message broker (queues) |
| RustFS | `rustfs/rustfs:1.0.3` | S3-compatible object storage for the PDF files (replaces MinIO) |
| Elasticsearch | `elasticsearch:9.1.3` | full-text and fuzzy search |
| Kibana | `kibana:9.1.3` | web UI to look into Elasticsearch |
| Google Gemini | external cloud API | large language model for the summaries |

**One-shot init containers** (dashed; run once at startup and exit):

| Container | Purpose |
|---|---|
| `elasticsearch-setup` | sets the password of the `kibana_system` user, so Kibana can log in to Elasticsearch |
| `batch-seed` | copies the sample XML files from `src/batch-processor/samples` into the `batch-data` volume |

---

## Ports

"Container port" is used between the containers (inside the Docker network, by service name, e.g. `rest-api:8081`).
"Host port" is published on your PC (configurable in `.env`).

| Service | Container name | Container port | Host port | Open in browser |
|---|---|---|---|---|
| Web UI (nginx) | `dms-web-ui` | 80 | 80 (`WEB_UI_PORT`) | http://localhost/ |
| REST API | `dms-rest-api` | 8081 | 8080 (`REST_API_PORT`) | http://localhost:8080/api/documents |
| PostgreSQL | `dms-postgres` | 5432 | 5432 (`POSTGRES_PORT`) | – (e.g. `psql`, DBeaver) |
| RabbitMQ (AMQP) | `dms-rabbitmq` | 5672 | 5672 (`RABBITMQ_PORT`) | – |
| RabbitMQ management | `dms-rabbitmq` | 15672 | 15672 (`RABBITMQ_MANAGEMENT_PORT`) | http://localhost:15672 |
| RustFS (S3 API) | `dms-rustfs` | 9000 | 9000 (`RUSTFS_PORT`) | – |
| RustFS console | `dms-rustfs` | 9001 | 9001 (`RUSTFS_CONSOLE_PORT`) | http://localhost:9001 |
| Elasticsearch | `dms-elasticsearch` | 9200 | 9200 (`ELASTICSEARCH_PORT`) | http://localhost:9200 (user `elastic`) |
| Kibana | `dms-kibana` | 5601 | 5601 (`KIBANA_PORT`) | http://localhost:5601 |
| OCR worker | `dms-ocr-worker` | – | – | no port: only consumes from RabbitMQ |
| GenAI worker | `dms-genai-worker` | – | – | no port: only consumes from RabbitMQ |
| Batch processor | `dms-batch-processor` | – | – | no port: scheduled job |
| Mobile app (Expo dev server) | – | – | 8082 | runs on the developer PC, opened in Expo Go |
| Google Gemini | – | 443 (HTTPS) | – | `generativelanguage.googleapis.com` |

---

## Communication: who talks to whom

| From | To | Protocol / port | What |
|---|---|---|---|
| Web browser | Web UI (nginx) | HTTP :80 | loads the React app, calls `/api/*` |
| Mobile app | Web UI (nginx) | HTTP :80 `/api/*` | same REST calls as the web UI (through nginx) |
| Web UI (nginx) | REST API | HTTP → `rest-api:8081` | reverse proxy for `/api/*` (the browser only talks to one server) |
| REST API | PostgreSQL | JDBC/JPA :5432 | document metadata, categories, OCR text, summary |
| REST API | RustFS | S3 API :9000 | store, load (download) and delete PDF files |
| REST API | Elasticsearch | HTTP :9200 | full-text search, delete the search entry when a document is deleted |
| REST API | RabbitMQ | AMQP :5672 | publishes `ocr-queue`; consumes `ocr-result-queue` and `genai-result-queue` |
| OCR worker | RabbitMQ | AMQP :5672 | consumes `ocr-queue`; publishes `ocr-result-queue` and `genai-queue` |
| OCR worker | RustFS | S3 API :9000 | downloads the PDF to run OCR on it |
| OCR worker | Elasticsearch | HTTP :9200 | indexes the extracted text (index `documents`) |
| GenAI worker | RabbitMQ | AMQP :5672 | consumes `genai-queue`; publishes `genai-result-queue` |
| GenAI worker | Google Gemini | HTTPS :443 | sends the prompt with the OCR text, receives the summary |
| External systems | `batch-data` volume | files | deliver XML access logs into `/data/input` |
| Batch processor | `batch-data` volume | file system | reads `/data/input`, moves files to `/data/archive/<day>` or `/data/error/<day>` |
| Batch processor | PostgreSQL | SQL :5432 | upserts into `document_access_log`, checks document IDs against `documents` |
| Kibana | Elasticsearch | HTTP :9200 | reads indices for inspection |
| `elasticsearch-setup` | Elasticsearch | HTTP :9200 | sets the `kibana_system` password (once) |
| `batch-seed` | `batch-data` volume | file system | copies the sample XML files (once) |

### RabbitMQ queues

| Queue | Producer → Consumer | Message |
|---|---|---|
| `ocr-queue` | REST API → OCR worker | `{"documentId", "bucket", "objectKey"}`: where the PDF is stored |
| `ocr-result-queue` | OCR worker → REST API | `{"documentId", "status", "content"}`: OCR text and new status |
| `genai-queue` | OCR worker → GenAI worker | `{"documentId", "text"}`: the OCR text to summarize |
| `genai-result-queue` | GenAI worker → REST API | `{"documentId", "status", "summary"}`: the summary |

All queues are durable and messages are persistent, so jobs survive a RabbitMQ restart.
Workers acknowledge a message only after the job is done; a job that fails is rejected without requeue
(it would fail again and loop forever).

---

## Main flows

### 1. Upload a document

1. The user uploads a PDF in the web UI or mobile app → `POST /api/documents/upload` (via nginx).
2. The REST API stores the file in RustFS (bucket `dms-documents`) and saves the metadata in PostgreSQL
   with status `PENDING` (`DocumentService.storeFile`).
3. The REST API publishes an OCR job to `ocr-queue` and answers the user immediately.
4. The OCR worker downloads the PDF from RustFS, converts it to images (Ghostscript) and runs Tesseract.
5. The OCR worker indexes the text in Elasticsearch, sends the result to `ocr-result-queue`
   and the text to `genai-queue`.
6. The REST API receives the OCR result and stores the text and the status `PROCESSED` (or `FAILED`).
7. The GenAI worker sends the text to Google Gemini and publishes the summary to `genai-result-queue`.
8. The REST API stores the summary. The web UI shows it on the document detail page.

### 2. Search

`GET /api/documents/search?q=...` → the REST API asks Elasticsearch (full-text, fuzzy) for matching document IDs
and loads the documents from PostgreSQL.

### 3. Download, edit, delete

- `GET /api/documents/{id}/file` streams the PDF from RustFS.
- `PUT /api/documents/{id}` changes title or category in PostgreSQL.
- `DELETE /api/documents/{id}` removes the file (RustFS), the search entry (Elasticsearch) and the record (PostgreSQL).

### 4. Daily batch import of access logs

1. External systems deliver one XML file per system and day into the input folder (`/data/input` in the `batch-data` volume).
2. Every day at **01:00 (Europe/Vienna)**, the batch processor's own scheduler starts an import
   (also once on startup in docker-compose).
3. Each file matching `access-log-*.xml` is parsed securely and validated against
   [`access-log.xsd`](../src/batch-processor/batch_processor/parsing/access-log.xsd).
4. Valid files are stored in PostgreSQL table `document_access_log` in one transaction per file (upsert: a repeated import never counts twice)
   and then moved to `/data/archive/<day>/`.
5. Invalid files are moved to `/data/error/<day>/` together with a `.error.txt` note explaining why.

Example file ([samples](../src/batch-processor/samples)):

```xml
<accessLog sourceSystem="partner-portal" date="2026-11-29">
    <entry documentId="1" accessCount="5"/>
    <entry documentId="4" accessCount="21"/>
</accessLog>
```

---

## Data storage

| Where | What | Owner |
|---|---|---|
| PostgreSQL table `documents` | title, file name, type, size, storage path, status (`PENDING`, `PROCESSING`, `PROCESSED`, `FAILED`), OCR text, summary, category | REST API |
| PostgreSQL table `categories` | document categories | REST API |
| PostgreSQL table `document_access_log` | access counts per document, day and source system | Batch processor |
| RustFS bucket `dms-documents` | the original PDF files (`documents/<uuid>.pdf`) | REST API (write), OCR worker (read) |
| Elasticsearch index `documents` | OCR text for full-text search | OCR worker (write), REST API (search/delete) |
| RabbitMQ | jobs and results in transit | all services |

Docker volumes (data survives `docker compose down`): `postgres-data`, `rabbitmq-data`, `rustfs-data`,
`elasticsearch-data`, `batch-data`.

---

## Further details

Each service has its own README with configuration, internal structure and tests:
[REST API](../src/rest-api/README.md) ·
[Web UI](../src/web-ui/README.md) ·
[OCR worker](../src/ocr-worker/README.md) ·
[GenAI worker](../src/genai-worker/README.md) ·
[Batch processor](../src/batch-processor/README.md) ·
[Mobile app](../src/mobile-app/README.md)
