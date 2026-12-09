# REST API (Java 25 / Spring Boot)

Central service of the DMS: stores documents and categories in PostgreSQL, the original files in RustFS,
starts the OCR via RabbitMQ, stores the results of the workers and searches in Elasticsearch.
Runs in Docker on port 8081, published on the host as **http://localhost:8080** (`REST_API_PORT`).
The web UI and the mobile app call it through nginx at `http://localhost/api/...`.

## Endpoints

| Method | Path | |
|---|---|---|
| `GET` | `/api/documents?categoryId=` | all documents, optionally of one category |
| `GET` | `/api/documents/search?q=` | full-text search (Elasticsearch, fuzzy) |
| `GET` | `/api/documents/{id}` | one document incl. OCR text and summary |
| `POST` | `/api/documents/upload` | multipart: `file` (PDF), optional `title`, `categoryId` |
| `GET` | `/api/documents/{id}/file` | download the original PDF |
| `PUT` | `/api/documents/{id}` | change title / category |
| `DELETE` | `/api/documents/{id}` | delete the file, search entry and database record |
| `GET` / `POST` | `/api/categories` | list / create categories |
| `GET` / `PUT` / `DELETE` | `/api/categories/{id}` | one category; deleting it deletes its documents |

Errors are returned as JSON by `GlobalExceptionHandler`: 400 invalid input, 404 not found, 409 conflict
(e.g. category name already exists), 413 file too large, 500 storage error, 503 search or queue not available.

```bash
curl -F "file=@HelloWorld.pdf" http://localhost:8080/api/documents/upload
curl "http://localhost:8080/api/documents/search?q=hello"
```

## Structure

| Layer | Package |
|---|---|
| REST controllers | `controller` |
| Business logic | `service` (`DocumentService`, `CategoryService`) |
| Service agents | `service` (`ObjectStorageService` → RustFS, `SearchService` → Elasticsearch) |
| Data access (repository pattern, JPA) | `repository`, `entity` |
| DTOs and mapping (MapStruct) | `dto`, `mapper` |
| Exceptions | `exception` |
| Queues | `config/RabbitConfig`: sends to `ocr-queue`, listens on `ocr-result-queue` and `genai-result-queue` |
| Logging | `logging` (request ID per request, document ID per queue message) |

## Configuration

All settings are in [`application.yaml`](src/main/resources/application.yaml) and are set by
`docker-compose.yml` through environment variables (`SPRING_DATASOURCE_*`, `SPRING_RABBITMQ_*`,
`DMS_STORAGE_*`, `DMS_ELASTICSEARCH_*`). The values come from the `.env` file in the project root.

## Tests

```bash
./mvnw verify      # unit tests + coverage report target/site/jacoco/index.html, fails below 70 %
```

Needs Java 25. The unit tests mock the database, RabbitMQ, RustFS and Elasticsearch, so nothing has to be running.
The integration test against the running stack is described in the [main README](../../README.md#integration-test).
