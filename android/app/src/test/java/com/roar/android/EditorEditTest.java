package com.roar.android;

import org.junit.Test;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertNull;

public class EditorEditTest {
    @Test public void insertsIntoAnEmptyField() {
        var edit = EditorEdit.insert("", 0, 0, "Hello");
        assertEquals("Hello", edit.text);
        assertEquals(5, edit.cursor);
    }

    @Test public void replacesSelectionAndPreservesSurroundingText() {
        var edit = EditorEdit.insert("hello to you", 6, 8, "from");
        assertEquals("hello from you", edit.text);
        assertEquals(10, edit.cursor);
    }

    @Test public void avoidsSplittingSurrogatePairs() {
        assertNull(EditorEdit.insert("a🐈b", 2, 2, "hello"));
        var edit = EditorEdit.insert("a🐈b", 1, 3, "cat");
        assertEquals("acatb", edit.text);
        assertEquals(4, edit.cursor);
    }

    @Test public void refusesMissingOrInvalidCursorAndOversizeFields() {
        assertNull(EditorEdit.insert("abc", -1, -1, "hello"));
        assertNull(EditorEdit.insert("abc", 0, 15, "hello"));
        assertNull(EditorEdit.insert("abc", 2, 2, ""));
        assertNull(EditorEdit.insert("x".repeat(100_000), 0, 0, "hello"));
        assertNull(EditorEdit.insert("x".repeat(99_999), 0, 100, "hello"));
    }

    @Test public void refusesPasswordInputTypes() {
        assertEquals(false, EditorEdit.canEdit(0x81, false, true));
        assertEquals(false, EditorEdit.canEdit(0x91, false, true));
        assertEquals(false, EditorEdit.canEdit(0xe1, false, true));
        assertEquals(false, EditorEdit.canEdit(0x12, false, true));
        assertEquals(false, EditorEdit.canEdit(2, false, true));
        assertEquals(false, EditorEdit.canEdit(3, false, true));
        assertEquals(false, EditorEdit.canEdit(4, false, true));
        assertEquals(false, EditorEdit.canEdit(1, true, true));
        assertEquals(false, EditorEdit.canEdit(1, false, false));
        assertEquals(true, EditorEdit.canEdit(1, false, true));
    }

    @Test public void skipsInsertionAfterTextOrSelectionChanges() {
        assertEquals(true, EditorEdit.unchanged("draft", 5, 5, "draft", 5, 5));
        assertEquals(false, EditorEdit.unchanged("draft", 5, 5, "draft!", 5, 5));
        assertEquals(false, EditorEdit.unchanged("draft", 5, 5, "draft", 3, 3));
        assertEquals(false, EditorEdit.unchanged("draft", 5, 5, null, 5, 5));
    }
}
