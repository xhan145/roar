package com.roar.android;

import android.accessibilityservice.AccessibilityService;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.graphics.PixelFormat;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Bundle;
import android.view.Gravity;
import android.view.WindowManager;
import android.view.accessibility.AccessibilityEvent;
import android.view.accessibility.AccessibilityNodeInfo;
import android.widget.ImageButton;
import java.lang.ref.WeakReference;

public final class EditorService extends AccessibilityService {
    private static WeakReference<EditorService> connected = new WeakReference<>(null);
    private ImageButton fob;

    @Override protected void onServiceConnected() {
        connected = new WeakReference<>(this);
        refresh();
    }

    @Override public void onAccessibilityEvent(AccessibilityEvent event) {
        // Read the input focus only when the user requests dictation.
    }

    @Override public void onInterrupt() {
        if (DictationService.active != null) DictationService.active.abandonCapture();
    }

    @Override public void onDestroy() {
        if (connected.get() == this) connected.clear();
        hideOverlay();
        onInterrupt();
        MainActivity.refreshCurrent();
        super.onDestroy();
    }

    static void refresh() {
        EditorService editor = active();
        if (editor != null) editor.updateOverlay();
        MainActivity.refreshCurrent();
    }

    static EditorService active() { return connected.get(); }

    private void updateOverlay() {
        DictationService service = DictationService.active;
        if (service == null) {
            hideOverlay();
            return;
        }
        if (fob == null) {
            ImageButton button = new ImageButton(this);
            button.setImageResource(R.drawable.ic_mic);
            button.setOnClickListener(view -> {
                if (DictationService.active != null) DictationService.active.toggleCapture();
            });
            int size = dp(56);
            WindowManager.LayoutParams layout = new WindowManager.LayoutParams(size, size,
                WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
                WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE, PixelFormat.TRANSLUCENT);
            layout.gravity = Gravity.END | Gravity.CENTER_VERTICAL;
            layout.x = dp(12);
            try {
                getSystemService(WindowManager.class).addView(button, layout);
            } catch (RuntimeException exception) {
                service.overlayUnavailable();
                return;
            }
            fob = button;
        }
        fob.setEnabled(service.fobEnabled());
        fob.setContentDescription(service.fobDescription());
        fob.setColorFilter(service.isRecording() ? Color.WHITE : 0xff221833);
        GradientDrawable circle = new GradientDrawable();
        circle.setShape(GradientDrawable.OVAL);
        circle.setColor(service.isRecording() ? 0xff962e4e : 0xffc6acff);
        fob.setBackground(new RippleDrawable(ColorStateList.valueOf(0x33000000), circle, null));
    }

    private void hideOverlay() {
        if (fob != null) {
            getSystemService(WindowManager.class).removeViewImmediate(fob);
            fob = null;
        }
    }

    private int dp(int amount) {
        return Math.round(amount * getResources().getDisplayMetrics().density);
    }

    Target captureTarget() {
        AccessibilityNodeInfo editor = inputFocus();
        if (!eligible(editor)) return null;
        CharSequence text = fieldText(editor);
        int anchor = selection(editor.getTextSelectionStart(), text);
        int focus = selection(editor.getTextSelectionEnd(), text);
        if (text == null || anchor < 0 || focus < 0 || anchor > text.length() || focus > text.length()) {
            return null;
        }
        return new Target(editor, text.toString(), anchor, focus);
    }

    boolean insert(Target target, String dictation) {
        AccessibilityNodeInfo current = inputFocus();
        if (!eligible(current) || !current.equals(target.editor)) return false;
        CharSequence currentText = fieldText(current);
        if (!target.unchanged(currentText, selection(current.getTextSelectionStart(), currentText),
                selection(current.getTextSelectionEnd(), currentText))) return false;
        EditorEdit edit = EditorEdit.insert(target.text, target.anchor, target.focus, dictation);
        if (edit == null) return false;
        if (current.getMaxTextLength() >= 0 && edit.text.length() > current.getMaxTextLength()) {
            return false;
        }

        Bundle replacement = new Bundle();
        replacement.putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, edit.text);
        if (!current.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, replacement)) return false;

        // ACTION_SET_TEXT can return true even when an editor filter rejects or truncates the value.
        AccessibilityNodeInfo after = inputFocus();
        if (!eligible(after) || !after.equals(target.editor)) return false;
        CharSequence written = fieldText(after);
        if (written == null || !edit.text.contentEquals(written)) return false;
        if (after.getActionList().contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_SELECTION)) {
            Bundle caret = new Bundle();
            caret.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, edit.cursor);
            caret.putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, edit.cursor);
            after.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, caret);
        }
        return true;
    }

    private static CharSequence fieldText(AccessibilityNodeInfo editor) {
        if (editor.isShowingHintText()) return "";
        CharSequence text = editor.getText();
        return text != null && text.length() > EditorEdit.MAX_FIELD_LENGTH ? null
            : (text == null ? "" : text);
    }

    private static int selection(int offset, CharSequence text) {
        return offset == -1 && text != null && text.length() == 0 ? 0 : offset;
    }

    private AccessibilityNodeInfo inputFocus() {
        AccessibilityNodeInfo root = getRootInActiveWindow();
        AccessibilityNodeInfo editor = root == null ? null : root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT);
        return editor != null && editor.refresh() ? editor : null;
    }

    private boolean eligible(AccessibilityNodeInfo editor) {
        if (editor == null || !editor.isFocused() || !editor.isEditable()
                || !editor.isEnabled() || !editor.isVisibleToUser() || editor.getPackageName() == null
                || getPackageName().contentEquals(editor.getPackageName())) return false;
        boolean supportsEdit = editor.getActionList()
            .contains(AccessibilityNodeInfo.AccessibilityAction.ACTION_SET_TEXT);
        return EditorEdit.canEdit(editor.getInputType(), editor.isPassword(), supportsEdit);
    }

    static final class Target {
        final AccessibilityNodeInfo editor;
        final String text;
        final int anchor;
        final int focus;

        Target(AccessibilityNodeInfo editor, String text, int anchor, int focus) {
            this.editor = editor;
            this.text = text;
            this.anchor = anchor;
            this.focus = focus;
        }

        boolean unchanged(CharSequence now, int newAnchor, int newFocus) {
            return EditorEdit.unchanged(text, anchor, focus, now, newAnchor, newFocus);
        }
    }
}
