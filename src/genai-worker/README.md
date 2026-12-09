# GenAI Worker (Python)

Creates a short summary of every document with **Google Gemini**. Consumes jobs from the RabbitMQ queue
`genai-queue` (sent by the OCR worker after a successful OCR) and sends the summary back to the REST API,
which stores it in PostgreSQL. Runs as its own container, separate from the REST API.

## Flow

```text
OCR worker ──{"documentId":5,"text":"recognized text"}──▶ genai-queue
genai-queue ──▶ GenAiQueueConsumer ──▶ GeminiClient.summarize()   (Gemini REST API, generateContent)
GenAiQueueConsumer ──{"documentId":5,"status":"SUMMARIZED","summary":"..."}──▶ genai-result-queue ──▶ REST API
                                                                         (stores the summary in PostgreSQL)
```

- The prompt asks for at most 5 sentences, in the language of the document.
- Texts longer than `GENAI_MAX_INPUT_CHARS` are truncated before they are sent.
- The message is acknowledged only after the result was sent.
- On failure the worker sends `"status":"FAILED"`. The document stays usable and only has no summary.
- Documents without recognized text are not sent to the queue at all (the OCR worker skips them).

## Structure

| Layer | Module | Exception |
|---|---|---|
| Configuration | `genai_worker/config.py` | `ConfigurationException` |
| Messaging | `genai_worker/consumer.py`, `message_parser.py` | `BrokerConnectionException`, `MessageFormatException` |
| Service agent (Gemini API) | `genai_worker/gemini_client.py` | `GenAiException` |

All exceptions extend `GenAiWorkerException` (`genai_worker/exceptions.py`).
Failed messages are rejected without requeue, so a broken message cannot loop forever.
Start and shutdown (SIGTERM) are shared with the OCR worker: [`worker-common`](../worker-common/worker_common/runner.py).

## Error handling

| Situation | Behaviour |
|---|---|
| HTTP 429 / 5xx, timeout, network error | retried up to `GEMINI_MAX_RETRIES` times, waiting 2 s, 4 s, ... |
| other HTTP errors (e.g. 400 invalid API key, 404 unknown model) | no retry, result `FAILED` |
| response without text (e.g. blocked by the safety filter) | result `FAILED`, the reason is logged |
| invalid message (no JSON, missing `documentId` or `text`) | rejected, no result (there is no document ID to report) |
| RabbitMQ connection lost | worker exits with code 1, Docker restarts it, the unacknowledged job is delivered again |

The API key and the document text are never logged, only lengths and response times.

## Configuration (environment variables)

| Variable | Default | |
|---|---|---|
| `GEMINI_API_KEY` | – | required, create one in Google AI Studio; set it in the `.env` file in the project root |
| `GEMINI_MODEL` | `gemini-3.5-flash-lite` | |
| `GEMINI_BASE_URL` | `https://generativelanguage.googleapis.com/v1beta` | |
| `GEMINI_TIMEOUT_SECONDS` | `60` | per API call |
| `GEMINI_MAX_RETRIES` | `3` | attempts per document |
| `GENAI_MAX_INPUT_CHARS` | `200000` | longer texts are truncated |
| `RABBITMQ_HOST` / `RABBITMQ_PORT` | `rabbitmq` / `5672` | |
| `RABBITMQ_USER` / `RABBITMQ_PASSWORD` | – | required |
| `RABBITMQ_CONNECT_RETRIES` / `RABBITMQ_CONNECT_RETRY_DELAY` | `10` / `3.0` | seconds between attempts |
| `GENAI_QUEUE` / `GENAI_RESULT_QUEUE` | `genai-queue` / `genai-result-queue` | |
| `LOG_LEVEL` | `INFO` | |

Invalid values stop the worker at startup with exit code 2.

## Check the result

After uploading a PDF (see the [main README](../../README.md#getting-started)):

```powershell
docker compose logs -f genai-worker
```

Expected log lines:

```text
INFO  [genai_worker] Using Gemini model 'gemini-3.5-flash-lite'
INFO  [genai_worker.consumer] Received GenAI job for document ID: 1 (11 characters)
INFO  [genai_worker.gemini_client] Gemini API responded in 850 ms (attempt 1/3)
INFO  [genai_worker.consumer] Summary created for document ID: 1 (54 characters)
```

The summary is then shown on the document's detail page and stored in the database:

```powershell
docker exec dms-postgres psql -U dms_user -d dms_db -c "SELECT id, title, summary FROM documents;"
```

## Tests

Tests run automatically during `docker compose build` (build fails if a test fails
or coverage drops below 70 %). Locally:

```bash
pip install -r requirements.txt -r requirements-dev.txt
pytest --cov=genai_worker
```
