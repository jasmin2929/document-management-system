package com.dms.rest_api.integration;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.MethodOrderer;
import org.junit.jupiter.api.Order;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestMethodOrder;
import org.springframework.core.io.ByteArrayResource;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.MediaType;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;
import static org.awaitility.Awaitility.await;

// Start the docker containers for the integration tests to work
@TestMethodOrder(MethodOrderer.OrderAnnotation.class)
class DocumentLifecycleIT {

    private static final String PDF_TEXT = "Quarterly invoice";
    private static final String SEARCH_TERM = "quarterly";

    private static final String BASE_URL = env("IT_BASE_URL", "http://localhost:8081");
    private static final Duration OCR_TIMEOUT = Duration.ofSeconds(Long.parseLong(env("IT_TIMEOUT_SECONDS", "180")));
    private static final boolean EXPECT_SUMMARY = Boolean.parseBoolean(env("IT_EXPECT_SUMMARY", "false"));

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final RestClient api = RestClient.builder().baseUrl(BASE_URL)
            .defaultStatusHandler(HttpStatusCode::isError, (req, res) -> { })
            .build();

    private static final byte[] PDF = textPdf(PDF_TEXT);
    private static final String CATEGORY_NAME = "IT-Invoices-" + System.currentTimeMillis();

    private static Long categoryId;
    private static Long documentId;

    @BeforeAll
    static void apiIsReachable() {
        await().atMost(Duration.ofSeconds(60)).pollInterval(Duration.ofSeconds(2))
                .ignoreExceptions()
                .untilAsserted(() -> assertThat(api.get().uri("/api/categories").retrieve().toBodilessEntity()
                        .getStatusCode().is2xxSuccessful())
                        .as("REST API at %s reachable (is `docker compose up` finished?)", BASE_URL).isTrue());
    }

    @Test
    @Order(1)
    void createCategory() {
        var res = api.post().uri("/api/categories").contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("name", CATEGORY_NAME)).retrieve().toEntity(String.class);

        assertThat(res.getStatusCode().value()).isEqualTo(201);
        JsonNode body = json(res.getBody());
        categoryId = body.get("id").asLong();
        assertThat(body.get("name").asText()).isEqualTo(CATEGORY_NAME);
    }

    @Test
    @Order(2)
    void uploadPdfIntoCategory() {
        MultiValueMap<String, Object> form = new LinkedMultiValueMap<>();
        form.add("file", new ByteArrayResource(PDF) {
            @Override public String getFilename() { return "quarterly-invoice.pdf"; }
        });
        form.add("title", "Quarterly invoice (integration test)");
        form.add("categoryId", String.valueOf(categoryId));

        var res = api.post().uri("/api/documents/upload").contentType(MediaType.MULTIPART_FORM_DATA)
                .body(form).retrieve().toEntity(String.class);

        assertThat(res.getStatusCode().value()).isEqualTo(201);
        JsonNode doc = json(res.getBody());
        documentId = doc.get("id").asLong();
        assertThat(doc.get("category").get("id").asLong()).isEqualTo(categoryId);
        assertThat(doc.get("originalFileName").asText()).isEqualTo("quarterly-invoice.pdf");
        assertThat(doc.get("fileSize").asLong()).isEqualTo(PDF.length);
        // right after the upload the OCR job is only queued
        assertThat(doc.get("status").asText()).isIn("PENDING", "PROCESSING", "PROCESSED");
    }

    @Test
    @Order(3)
    void ocrWorkerExtractsTheText() {
        JsonNode doc = await().atMost(OCR_TIMEOUT).pollInterval(Duration.ofSeconds(2))
                .until(() -> getDocument(documentId), d -> !"PENDING".equals(d.get("status").asText())
                        && !"PROCESSING".equals(d.get("status").asText()));

        assertThat(doc.get("status").asText()).as("OCR status").isEqualTo("PROCESSED");
        assertThat(doc.get("content").asText().toLowerCase()).contains(SEARCH_TERM);
    }

    @Test
    @Order(4)
    void fullTextSearchFindsTheDocument() {
        // indexing is asynchronous: ElasticSearch makes new documents searchable about a second later
        await().atMost(Duration.ofSeconds(30)).pollInterval(Duration.ofSeconds(1))
                .untilAsserted(() -> assertThat(ids(get("/api/documents/search?q=" + SEARCH_TERM)))
                        .contains(documentId));
    }

    @Test
    @Order(5)
    void downloadReturnsTheUploadedFile() {
        var res = api.get().uri("/api/documents/{id}/file", documentId).retrieve().toEntity(byte[].class);

        assertThat(res.getStatusCode().value()).isEqualTo(200);
        assertThat(res.getBody()).isEqualTo(PDF);
    }

    @Test
    @Order(6)
    void genAiSummaryArrives() {
        if (!EXPECT_SUMMARY) {
            return;
        }
        JsonNode doc = await().atMost(OCR_TIMEOUT).pollInterval(Duration.ofSeconds(3))
                .until(() -> getDocument(documentId), d -> !d.path("summary").asText("").isBlank());

        assertThat(doc.get("summary").asText()).isNotBlank();
    }

    @Test
    @Order(7)
    void editTitleAndListByCategory() {
        var res = api.put().uri("/api/documents/{id}", documentId).contentType(MediaType.APPLICATION_JSON)
                .body(Map.of("title", "Renamed by integration test")).retrieve().toEntity(String.class);

        assertThat(res.getStatusCode().value()).isEqualTo(200);
        assertThat(json(res.getBody()).get("title").asText()).isEqualTo("Renamed by integration test");

        JsonNode inCategory = get("/api/documents?categoryId=" + categoryId);
        assertThat(ids(inCategory)).containsExactly(documentId);
        assertThat(inCategory.get(0).get("title").asText()).isEqualTo("Renamed by integration test");
    }

    @Test
    @Order(8)
    void deleteDocumentRemovesItEverywhere() {
        assertThat(api.delete().uri("/api/documents/{id}", documentId).retrieve().toBodilessEntity()
                .getStatusCode().value()).isEqualTo(204);

        assertThat(api.get().uri("/api/documents/{id}", documentId).retrieve().toBodilessEntity()
                .getStatusCode().value()).isEqualTo(404);
        assertThat(api.get().uri("/api/documents/{id}/file", documentId).retrieve().toBodilessEntity()
                .getStatusCode().value()).isEqualTo(404);
        assertThat(ids(get("/api/documents/search?q=" + SEARCH_TERM))).doesNotContain(documentId);
    }

    @Test
    @Order(9)
    void deleteCategory() {
        assertThat(api.delete().uri("/api/categories/{id}", categoryId).retrieve().toBodilessEntity()
                .getStatusCode().value()).isEqualTo(204);
        assertThat(api.get().uri("/api/categories/{id}", categoryId).retrieve().toBodilessEntity()
                .getStatusCode().value()).isEqualTo(404);
        categoryId = null;
    }

    @AfterAll
    static void cleanUpAfterFailedRun() {
        if (categoryId != null) {
            api.delete().uri("/api/categories/{id}", categoryId).retrieve().toBodilessEntity();
        }
    }


    private static JsonNode get(String uri) {
        return json(api.get().uri(uri).retrieve().body(String.class));
    }

    private static JsonNode getDocument(Long id) {
        return get("/api/documents/" + id);
    }

    private static java.util.List<Long> ids(JsonNode array) {
        return java.util.stream.StreamSupport.stream(array.spliterator(), false)
                .map(d -> d.get("id").asLong()).toList();
    }

    private static JsonNode json(String body) {
        try {
            return JSON.readTree(body);
        } catch (Exception e) {
            throw new IllegalStateException("Not JSON: " + body, e);
        }
    }

    private static String env(String name, String fallback) {
        String v = System.getenv(name);
        return v == null || v.isBlank() ? fallback : v;
    }

    private static byte[] textPdf(String text) {
        String stream = "BT /F1 48 Tf 72 700 Td (" + text + ") Tj ET";
        String[] objects = {
                "<< /Type /Catalog /Pages 2 0 R >>",
                "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
                        + "/Resources << /Font << /F1 5 0 R >> >> >>",
                "<< /Length " + stream.length() + " >>\nstream\n" + stream + "\nendstream",
                "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
        };
        StringBuilder pdf = new StringBuilder("%PDF-1.4\n");
        int[] offsets = new int[objects.length];
        for (int i = 0; i < objects.length; i++) {
            offsets[i] = pdf.length();
            pdf.append(i + 1).append(" 0 obj\n").append(objects[i]).append("\nendobj\n");
        }
        int xref = pdf.length();
        pdf.append("xref\n0 ").append(objects.length + 1).append("\n0000000000 65535 f \n");
        for (int offset : offsets) {
            pdf.append(String.format("%010d 00000 n \n", offset));
        }
        pdf.append("trailer\n<< /Size ").append(objects.length + 1).append(" /Root 1 0 R >>\nstartxref\n")
                .append(xref).append("\n%%EOF\n");
        return pdf.toString().getBytes(StandardCharsets.US_ASCII);
    }
}
