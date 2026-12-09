package com.dms.rest_api.exception;

import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.springframework.beans.TypeMismatchException;
import org.springframework.core.MethodParameter;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpStatusCode;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.mock.http.MockHttpInputMessage;
import org.springframework.validation.BeanPropertyBindingResult;
import org.springframework.validation.FieldError;
import org.springframework.web.HttpRequestMethodNotSupportedException;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.server.ResponseStatusException;

import java.util.Map;

import static org.assertj.core.api.Assertions.assertThat;

/** Plain unit tests: the handler has no dependencies, so no Spring context is needed. */
class GlobalExceptionHandlerTest {

    private final GlobalExceptionHandler handler = new GlobalExceptionHandler();

    @Test
    @DisplayName("unexpected exceptions become a generic 500 without internal details")
    void unexpectedException_HidesInternalMessage() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleUnexpected(new NullPointerException("secret.internal.Field is null"));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR);
        assertThat(response.getBody())
                .containsEntry("status", 500)
                .containsEntry("message", GlobalExceptionHandler.GENERIC_ERROR_MESSAGE)
                .containsKey("timestamp");
        assertThat(response.getBody().values()).noneMatch(v -> String.valueOf(v).contains("secret"));
    }

    @Test
    @DisplayName("Spring web exceptions keep their own status code (e.g. 405)")
    void springErrorResponse_KeepsStatus() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleUnexpected(new HttpRequestMethodNotSupportedException("PATCH"));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.METHOD_NOT_ALLOWED);
        assertThat(response.getBody()).containsEntry("status", 405).containsEntry("error", "Method Not Allowed");
    }

    @Test
    @DisplayName("broker failures are reported as 503 Service Unavailable")
    void messagingException_Returns503() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleMessaging(new MessagingException("Could not dispatch OCR task"));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(response.getBody()).containsEntry("message", "Could not dispatch OCR task");
    }

    @Test
    @DisplayName("search failure without a cause does not throw inside the handler")
    void searchExceptionWithoutCause_Returns503() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleSearch(new SearchException("Search is currently unavailable", null));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(response.getBody()).containsEntry("message", "Search is currently unavailable");
    }

    @Test
    @DisplayName("too large uploads are rejected with 413")
    void maxUploadSizeExceeded_Returns413() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleMaxUploadSize(new MaxUploadSizeExceededException(20 * 1024 * 1024));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.PAYLOAD_TOO_LARGE);
        assertThat(response.getBody()).containsEntry("status", 413);
    }

    @Test
    @DisplayName("upload limit unknown (-1) still gives a readable 413 message")
    void maxUploadSizeUnknown_Returns413WithGenericMessage() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleMaxUploadSize(new MaxUploadSizeExceededException(-1));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.PAYLOAD_TOO_LARGE);
        assertThat(response.getBody()).containsEntry("message", "The file exceeds the maximum upload size.");
    }

    @Test
    @DisplayName("malformed JSON becomes 400 without echoing parser details")
    void unreadableJson_Returns400WithoutParserDetails() {
        HttpMessageNotReadableException ex = new HttpMessageNotReadableException(
                "JSON parse error: Unrecognized token 'secretValue'", new MockHttpInputMessage(new byte[0]));

        ResponseEntity<Map<String, Object>> response = handler.handleUnreadableInput(ex);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody()).containsEntry("message", "The request body is missing or not valid JSON.");
        assertThat(response.getBody().values()).noneMatch(v -> String.valueOf(v).contains("secretValue"));
    }

    @Test
    @DisplayName("search failure keeps the cause out of the client response")
    void searchExceptionWithCause_Returns503() {
        ResponseEntity<Map<String, Object>> response = handler.handleSearch(
                new SearchException("Search is currently not available", new RuntimeException("es:9200 refused")));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(response.getBody().values()).noneMatch(v -> String.valueOf(v).contains("es:9200"));
    }

    @Test
    @DisplayName("not found keeps the client-facing message")
    void resourceNotFound_Returns404() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleResourceNotFound(new ResourceNotFoundException("Document not found with ID: 7"));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.NOT_FOUND);
        assertThat(response.getBody()).containsEntry("message", "Document not found with ID: 7");
    }

    @Test
    @DisplayName("storage failures become 500 with the storage message")
    void fileStorageException_Returns500() {
        ResponseEntity<Map<String, Object>> response = handler.handleFileStorage(
                new FileStorageException("Could not read stored file: documents/a.pdf", new RuntimeException("timeout")));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.INTERNAL_SERVER_ERROR);
        assertThat(response.getBody())
                .containsEntry("status", 500)
                .containsEntry("error", "Storage Error")
                .containsEntry("message", "Could not read stored file: documents/a.pdf");
    }

    @Test
    @DisplayName("invalid input (e.g. not a PDF) becomes 400 with the reason")
    void illegalArgument_Returns400() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleIllegalArgument(new IllegalArgumentException("Only PDF files are supported."));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody())
                .containsEntry("status", 400)
                .containsEntry("error", "Bad Request")
                .containsEntry("message", "Only PDF files are supported.");
    }

    @Test
    @DisplayName("duplicate values become 409 without database details")
    void dataIntegrityViolation_Returns409WithoutDatabaseDetails() {
        DataIntegrityViolationException ex = new DataIntegrityViolationException("could not execute statement",
                new RuntimeException("duplicate key value violates unique constraint \"uk_categories_name\""));

        ResponseEntity<Map<String, Object>> response = handler.handleDataIntegrityViolation(ex);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.CONFLICT);
        assertThat(response.getBody()).containsEntry("status", 409).containsEntry("error", "Conflict");
        assertThat(response.getBody().values()).noneMatch(v -> String.valueOf(v).contains("uk_categories_name"));
    }

    @Test
    @DisplayName("bean validation errors become 400 with one message per field")
    void validationErrors_Return400WithFieldMessages() throws NoSuchMethodException {
        BeanPropertyBindingResult bindingResult = new BeanPropertyBindingResult(new Object(), "categoryRequestDto");
        bindingResult.addError(new FieldError("categoryRequestDto", "name", "Category name is required"));
        MethodParameter parameter = new MethodParameter(
                GlobalExceptionHandlerTest.class.getDeclaredMethod("validatedEndpoint", String.class), 0);

        ResponseEntity<Map<String, Object>> response =
                handler.handleValidationExceptions(new MethodArgumentNotValidException(parameter, bindingResult));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody()).containsEntry("error", "Validation Failed");
        assertThat(response.getBody().get("errors"))
                .isEqualTo(Map.of("name", "Category name is required"));
    }

    @Test
    @DisplayName("invalid path variable (e.g. /api/documents/abc) names the parameter but not the value")
    void typeMismatchWithName_Returns400WithoutValue() {
        TypeMismatchException ex = new TypeMismatchException("abc<script>", Long.class);
        ex.initPropertyName("id");

        ResponseEntity<Map<String, Object>> response = handler.handleUnreadableInput(ex);

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody()).containsEntry("message", "Parameter 'id' has an invalid value.");
        assertThat(response.getBody().values()).noneMatch(v -> String.valueOf(v).contains("<script>"));
    }

    @Test
    @DisplayName("type mismatch without parameter name still gives a readable 400")
    void typeMismatchWithoutName_Returns400WithGenericMessage() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleUnreadableInput(new TypeMismatchException("abc", Long.class));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.BAD_REQUEST);
        assertThat(response.getBody()).containsEntry("message", "A request parameter has an invalid value.");
    }

    @Test
    @DisplayName("Spring 5xx errors keep their status and their detail message")
    void springServerError_KeepsStatusAndDetail() {
        ResponseEntity<Map<String, Object>> response = handler.handleUnexpected(
                new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Upstream service down"));

        assertThat(response.getStatusCode()).isEqualTo(HttpStatus.SERVICE_UNAVAILABLE);
        assertThat(response.getBody())
                .containsEntry("error", "Service Unavailable")
                .containsEntry("message", "Upstream service down");
    }

    @Test
    @DisplayName("unknown status code without detail falls back to a generic reason")
    void springErrorWithUnknownStatus_UsesGenericReason() {
        ResponseEntity<Map<String, Object>> response =
                handler.handleUnexpected(new ResponseStatusException(HttpStatusCode.valueOf(599)));

        assertThat(response.getStatusCode().value()).isEqualTo(599);
        assertThat(response.getBody()).containsEntry("error", "Error").containsEntry("message", "Error");
    }

    /** Only used as MethodParameter for the validation test. */
    @SuppressWarnings("unused")
    private static void validatedEndpoint(String body) {
    }
}
