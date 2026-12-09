# Paperless Document Management System
![Java](https://img.shields.io/badge/Java-25%2B-orange)
![Spring Boot](https://img.shields.io/badge/Spring%20Boot-3.5%2B-green)
![Docker](https://img.shields.io/badge/Docker-Monorepo-blue)

An automated **Document Management System** for archiving, extracting, indexing, and summarizing documents asynchronously using modern cloud-native architectures.

This repository is structured as a **Monorepo** and contains all microservices and workers required for the application lifecycle.

---

## Table of Contents
- [Architecture Overview](#architecture-overview)
- [Features](#features)
- [Tech Stack](#tech-stack)
- [Getting Started](#getting-started)
- [Project Structure](#project-structure)
- [Ports](#ports)
- [Tests](#tests)
- [Integration Test](#integration-test)


---

## Architecture Overview

The system processes uploaded PDF documents asynchronously through a queue-based pipeline:

1. **Upload & Storage**: The Web UI sends documents to the REST API server, which stores raw files in **RustFS** object storage (S3-compatible) and metadata in **PostgreSQL**.
2. **Message Queue**: An upload event is pushed to **RabbitMQ**.
3. **OCR Worker**: Picks up the message, fetches the PDF from RustFS, executes OCR text extraction via Tesseract, and sends extracted text to the queue.
4. **ElasticSearch Indexer**: Indexes extracted text for full-text and fuzzy search.
5. **GenAI Worker**: Passes extracted text to **Google Gemini** to generate an automated document summary, which is stored back into PostgreSQL.

---

## Features

-  **Document Upload & Archiving**: Secure object storage with RustFS.
-  **Full-Text & Fuzzy Search**: Powered by ElasticSearch for fast retrieval.
-  **Automated OCR Pipeline**: Asynchronous optical character recognition using Tesseract.
-  **AI-Powered Summarization**: Automatic document summaries generated via Google Gemini.
-  **Scheduled Batch Processing**: Daily background processing of external XML access log files.
-  **Cross-Platform Access**: Web UI and dedicated mobile app client.

---

## Tech Stack

- **Backend Framework**: Java 25 / Spring Boot 3.5+
- **Database**: PostgreSQL
- **Object Storage**: RustFS (S3-compatible, accessed via the AWS SDK for Java)
- **Search Engine**: ElasticSearch
- **Message Broker**: RabbitMQ
- **OCR Engine**: Tesseract / Ghostscript
- **Generative AI**: Google Gemini API
- **Containerization**: Docker & Docker Compose
- **Web UI**: Nginx / Web Frontend

---

## Getting Started

Requirements: Docker Desktop. Java 25 is only needed to run the Java tests outside of Docker.

```bash
cp .env.example .env            # once; then set GEMINI_API_KEY in .env for the summaries
docker compose up -d --build    # first start builds all images (the Python tests run during the build)
```

Then open http://localhost/, upload a PDF and search for a word from it.
The OCR result appears after a few seconds, the summary shortly after.

---

## Project Structure

```text
.
├── docker-compose.yml          # Container orchestration for all services
├── .env.example                # Configuration template (copy to .env)
├── src/
│   ├── web-ui/                 # Frontend Web Application (Nginx / Webserver)
│   ├── rest-api/               # REST API Server & Business Logic
│   ├── ocr-worker/             # Asynchronous OCR Worker + Elasticsearch indexing
│   ├── genai-worker/           # Google Gemini AI Summarization Worker
│   ├── worker-common/          # Shared start/stop logic of the Python workers
│   ├── batch-processor/        # Daily scheduled XML batch processing service
│   └── mobile-app/             # Smartphone app (React Native / Expo)
└── README.md
```

Each service has its own README with its configuration, internal structure and how to check it:

| Service | README |
|---|---|
| REST API | [src/rest-api](src/rest-api/README.md) |
| Web UI | [src/web-ui](src/web-ui/README.md) |
| OCR worker + indexing | [src/ocr-worker](src/ocr-worker/README.md) |
| GenAI worker | [src/genai-worker](src/genai-worker/README.md) |
| Batch processor (access logs) | [src/batch-processor](src/batch-processor/README.md) |
| Mobile app | [src/mobile-app](src/mobile-app/README.md) |

---

## Ports

| URL | Service |
|---|---|
| http://localhost/ | Web UI (nginx, also proxies `/api` to the REST API) |
| http://localhost:8080/api/... | REST API, e.g. `POST /api/documents/upload` |
| http://localhost:15672 | RabbitMQ management |
| http://localhost:9001 | RustFS console |
| http://localhost:5601 | Kibana |

---

## Tests

| Part | How | Details |
|---|---|---|
| REST API (unit tests + JaCoCo coverage) | `./mvnw verify` in `src/rest-api` | [REST API README](src/rest-api/README.md#tests) |
| OCR worker, GenAI worker, batch processor | run automatically during `docker compose build`, the build fails below 70 % coverage | README of each worker |
| Whole system | integration test, see below | |

---

## Integration Test

[`DocumentLifecycleIT`](src/rest-api/src/test/java/com/dms/rest_api/integration/DocumentLifecycleIT.java) walks through the epic **"archive, find and manage a document"** against the real, running stack (nothing is mocked):

1. create a category
2. upload a PDF into it (status `PENDING`, OCR job queued in RabbitMQ)
3. the OCR worker finishes: status `PROCESSED`, extracted text stored in PostgreSQL
4. full-text search (ElasticSearch) finds the document
5. download returns exactly the uploaded file from RustFS
6. *(optional)* the GenAI summary arrives
7. edit the title, list documents by category
8. delete the document, then the category; both are gone (404, no search hit)

The test builds its own sample PDF, so no fixture file is needed. It is not part of `mvn test` / the Docker build.

### HOWTO

```bash
# 1. start the whole stack and wait until the containers are up (the first start builds the images)
cp .env.example .env          # once; GEMINI_API_KEY may stay a placeholder, see IT_EXPECT_SUMMARY below
docker compose up -d --build

# 2. run the integration test (needs Java 25; Maven wrapper included)
cd src/rest-api
./mvnw test -Dtest=DocumentLifecycleIT
```

The test waits up to 60 s for the REST API and up to 3 min for the OCR result, so it can be started right after `docker compose up`. Expected result: `Tests run: 9, Failures: 0, Errors: 0` and `BUILD SUCCESS`.

Without Java 25 locally, run it in a container instead:

```bash
docker run --rm -v "$PWD/src/rest-api:/app" -w /app -e IT_BASE_URL=http://host.docker.internal:8080 \
  maven:3.9-eclipse-temurin-25-alpine mvn -B test -Dtest=DocumentLifecycleIT
```

| Environment variable | Default | Purpose |
|---|---|---|
| `IT_BASE_URL` | `http://localhost:8080` | REST API under test |
| `IT_TIMEOUT_SECONDS` | `180` | max wait for OCR (and summary) |
| `IT_EXPECT_SUMMARY` | `false` | set to `true` to also wait for the Gemini summary (needs a valid `GEMINI_API_KEY` in `.env`) |
