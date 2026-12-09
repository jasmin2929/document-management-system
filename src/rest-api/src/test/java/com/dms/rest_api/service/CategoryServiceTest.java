package com.dms.rest_api.service;

import com.dms.rest_api.dto.CategoryRequestDto;
import com.dms.rest_api.dto.CategoryResponseDto;
import com.dms.rest_api.entity.Category;
import com.dms.rest_api.entity.Document;
import com.dms.rest_api.exception.ResourceNotFoundException;
import com.dms.rest_api.mapper.CategoryMapper;
import com.dms.rest_api.repository.CategoryRepository;
import com.dms.rest_api.repository.DocumentRepository;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.InjectMocks;
import org.mockito.InOrder;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;

import java.util.List;
import java.util.Optional;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyLong;
import static org.mockito.BDDMockito.given;
import static org.mockito.Mockito.*;

@ExtendWith(MockitoExtension.class)
class CategoryServiceTest {

    @Mock
    private CategoryRepository categoryRepository;

    @Mock
    private CategoryMapper categoryMapper;

    @Mock
    private DocumentRepository documentRepository;

    @Mock
    private ObjectStorageService objectStorageService;

    @Mock
    private SearchService searchService;

    @InjectMocks
    private CategoryService categoryService;

    private Category invoices;
    private CategoryResponseDto invoicesDto;

    @BeforeEach
    void setUp() {
        invoices = Category.builder().id(10L).name("Invoices").build();
        invoicesDto = CategoryResponseDto.builder().id(10L).name("Invoices").build();
    }

    private static CategoryRequestDto request(String name) {
        CategoryRequestDto dto = new CategoryRequestDto();
        dto.setName(name);
        return dto;
    }

    @Test
    @DisplayName("findAll() maps every category to a DTO")
    void findAll_ReturnsAllCategories() {
        given(categoryRepository.findAll()).willReturn(List.of(invoices));
        given(categoryMapper.toDto(invoices)).willReturn(invoicesDto);

        assertThat(categoryService.findAll()).containsExactly(invoicesDto);
    }

    @Test
    @DisplayName("findById() returns the category")
    void findById_Existing_ReturnsDto() {
        given(categoryRepository.findById(10L)).willReturn(Optional.of(invoices));
        given(categoryMapper.toDto(invoices)).willReturn(invoicesDto);

        assertThat(categoryService.findById(10L)).isEqualTo(invoicesDto);
    }

    @Test
    @DisplayName("findById() with unknown ID throws ResourceNotFoundException")
    void findById_Unknown_Throws() {
        given(categoryRepository.findById(99L)).willReturn(Optional.empty());

        assertThatThrownBy(() -> categoryService.findById(99L))
                .isInstanceOf(ResourceNotFoundException.class)
                .hasMessageContaining("99");
    }

    @Test
    @DisplayName("findById(null) throws ResourceNotFoundException without a database call")
    void findById_Null_Throws() {
        assertThatThrownBy(() -> categoryService.findById(null))
                .isInstanceOf(ResourceNotFoundException.class);
        verifyNoInteractions(categoryRepository);
    }

    @Test
    @DisplayName("findEntityById(null) means 'no category' and returns null")
    void findEntityById_Null_ReturnsNull() {
        assertThat(categoryService.findEntityById(null)).isNull();
        verifyNoInteractions(categoryRepository);
    }

    @Test
    @DisplayName("create() saves the mapped entity and returns it as DTO")
    void create_SavesCategory() {
        CategoryRequestDto dto = request("Invoices");
        Category unsaved = Category.builder().name("Invoices").build();
        given(categoryMapper.toEntity(dto)).willReturn(unsaved);
        given(categoryRepository.save(unsaved)).willReturn(invoices);
        given(categoryMapper.toDto(invoices)).willReturn(invoicesDto);

        assertThat(categoryService.create(dto)).isEqualTo(invoicesDto);
        verify(categoryRepository).save(unsaved);
    }

    @Test
    @DisplayName("update() applies the new name to the existing category")
    void update_Existing_SavesChanges() {
        CategoryRequestDto dto = request("Bills");
        given(categoryRepository.findById(10L)).willReturn(Optional.of(invoices));
        given(categoryRepository.save(invoices)).willReturn(invoices);
        given(categoryMapper.toDto(invoices)).willReturn(invoicesDto);

        categoryService.update(10L, dto);

        verify(categoryMapper).updateEntityFromDto(dto, invoices);
        verify(categoryRepository).save(invoices);
    }

    @Test
    @DisplayName("update() with unknown ID throws and saves nothing")
    void update_Unknown_Throws() {
        given(categoryRepository.findById(99L)).willReturn(Optional.empty());

        assertThatThrownBy(() -> categoryService.update(99L, request("Bills")))
                .isInstanceOf(ResourceNotFoundException.class);
        verify(categoryRepository, never()).save(any());
    }

    @Test
    @DisplayName("delete() removes files and search entries of the category's documents, then the category")
    void delete_WithDocuments_CleansUpStorageAndSearch() {
        Document first = Document.builder().id(1L).title("a").storagePath("documents/a.pdf").category(invoices).build();
        Document second = Document.builder().id(2L).title("b").storagePath("documents/b.pdf").category(invoices).build();
        given(categoryRepository.existsById(10L)).willReturn(true);
        given(documentRepository.findByCategoryId(10L)).willReturn(List.of(first, second));

        categoryService.delete(10L);

        verify(objectStorageService).deleteQuietly("documents/a.pdf");
        verify(objectStorageService).deleteQuietly("documents/b.pdf");
        verify(searchService).deleteQuietly(1L);
        verify(searchService).deleteQuietly(2L);
        // the files are removed before the database rows (cascade) disappear
        InOrder order = inOrder(objectStorageService, categoryRepository);
        order.verify(objectStorageService, times(2)).deleteQuietly(any());
        order.verify(categoryRepository).deleteById(10L);
    }

    @Test
    @DisplayName("delete() of an empty category only deletes the category")
    void delete_Empty_DeletesCategory() {
        given(categoryRepository.existsById(10L)).willReturn(true);
        given(documentRepository.findByCategoryId(10L)).willReturn(List.of());

        categoryService.delete(10L);

        verify(categoryRepository).deleteById(10L);
        verifyNoInteractions(objectStorageService, searchService);
    }

    @Test
    @DisplayName("delete() with unknown ID throws and deletes nothing")
    void delete_Unknown_Throws() {
        given(categoryRepository.existsById(99L)).willReturn(false);

        assertThatThrownBy(() -> categoryService.delete(99L))
                .isInstanceOf(ResourceNotFoundException.class);
        verify(categoryRepository, never()).deleteById(anyLong());
        verifyNoInteractions(documentRepository, objectStorageService, searchService);
    }
}
