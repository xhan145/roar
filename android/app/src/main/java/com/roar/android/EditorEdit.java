package com.roar.android;

final class EditorEdit {
    // Android can expose a truncated 99,999-character prefix at a surrogate boundary.
    static final int MAX_FIELD_LENGTH = 99_998;
    final String text;
    final int cursor;

    private EditorEdit(String text, int cursor) {
        this.text = text;
        this.cursor = cursor;
    }

    static boolean canEdit(int inputType, boolean password, boolean supportsEditing) {
        if (password || !supportsEditing) return false;
        int kind = inputType & 0x0f;
        int variation = inputType & 0xff0;
        return kind == 1 && variation != 0x80 && variation != 0x90 && variation != 0xe0;
    }

    static EditorEdit insert(String existing, int anchor, int focus, String dictation) {
        int start = Math.min(anchor, focus);
        int end = Math.max(anchor, focus);
        if (existing == null || dictation == null || dictation.isEmpty() || start < 0
                || end > existing.length() || splitsPair(existing, start) || splitsPair(existing, end)
                || existing.length() > MAX_FIELD_LENGTH) {
            return null;
        }
        if (start == end) {
            if (start > 0 && Character.isLetterOrDigit(existing.codePointBefore(start))
                    && Character.isLetterOrDigit(dictation.codePointAt(0))) {
                dictation = " " + dictation;
            }
            if (end < existing.length() && Character.isLetterOrDigit(existing.codePointAt(end))
                    && Character.isLetterOrDigit(dictation.codePointBefore(dictation.length()))) {
                dictation += " ";
            }
        }
        if (existing.length() - (end - start) + (long) dictation.length() > MAX_FIELD_LENGTH) {
            return null;
        }
        return new EditorEdit(existing.substring(0, start) + dictation + existing.substring(end),
                start + dictation.length());
    }

    static boolean unchanged(String previous, int anchor, int focus, CharSequence now,
            int newAnchor, int newFocus) {
        return now != null && previous.contentEquals(now) && anchor == newAnchor && focus == newFocus;
    }

    private static boolean splitsPair(String text, int offset) {
        return offset > 0 && offset < text.length() && Character.isLowSurrogate(text.charAt(offset))
            && Character.isHighSurrogate(text.charAt(offset - 1));
    }
}
