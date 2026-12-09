package com.roar.android;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

final class Transcript {
    // Android's ICU regex engine uses Unicode classes without the JVM flag.
    private static final int UNICODE = "Dalvik".equals(System.getProperty("java.vm.name"))
        ? 0 : Pattern.UNICODE_CHARACTER_CLASS;
    private static final int IGNORE_CASE = Pattern.CASE_INSENSITIVE | UNICODE;
    private static final Pattern FALSE_START = Pattern.compile(DesktopRules.FALSE_START, UNICODE);
    private static final Pattern FILLER = Pattern.compile(DesktopRules.INTERJ, IGNORE_CASE);
    private static final Pattern REPEAT = Pattern.compile(DesktopRules.COLLAPSE, IGNORE_CASE);
    private static final Pattern DASH = Pattern.compile("[ \\t]*—[ \\t]*");
    private static final Pattern EXTRA_COMMAS = Pattern.compile(",(\\s*,)+", UNICODE);
    private static final Pattern PRE_PUNCTUATION = Pattern.compile("\\s+([,.!?;:])", UNICODE);
    private static final Pattern LEADING = Pattern.compile("^[\\s,.;:!?]+", UNICODE);
    private static final Pattern SPACES = Pattern.compile("[ \\t]{2,}");
    private static final Pattern TRAILING = Pattern.compile("\\s+$", UNICODE);
    private static final Pattern WORD = Pattern.compile("\\w", UNICODE);

    private Transcript() {}

    static String clean(String text) {
        if (text == null) return "";
        Matcher starts = FALSE_START.matcher(text);
        StringBuffer trimmed = new StringBuffer();
        while (starts.find()) {
            boolean repeat = starts.group(2).toLowerCase(Locale.ROOT)
                .startsWith(starts.group(1).toLowerCase(Locale.ROOT));
            starts.appendReplacement(trimmed, repeat ? "" : Matcher.quoteReplacement(starts.group()));
        }
        starts.appendTail(trimmed);
        text = FILLER.matcher(trimmed).replaceAll("");
        text = REPEAT.matcher(text).replaceAll("$1");
        text = DASH.matcher(text).replaceAll(" ");
        text = EXTRA_COMMAS.matcher(text).replaceAll(",");
        text = PRE_PUNCTUATION.matcher(text).replaceAll("$1");
        text = LEADING.matcher(text).replaceAll("");
        text = SPACES.matcher(text).replaceAll(" ");
        text = TRAILING.matcher(text).replaceAll("");
        if (!WORD.matcher(text).find()) return "";
        for (int index = 0; index < text.length();) {
            int character = text.codePointAt(index);
            int next = index + Character.charCount(character);
            if (Character.isLetter(character)) {
                return text.substring(0, index)
                    + text.substring(index, next).toUpperCase(Locale.ROOT) + text.substring(next);
            }
            index = next;
        }
        return text;
    }
}
