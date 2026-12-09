package com.roar.android;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.ClipData;
import android.content.ClipDescription;
import android.content.ClipboardManager;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.Bundle;
import android.os.PersistableBundle;
import android.provider.Settings;
import android.view.View;
import android.view.WindowInsets;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;
import java.lang.ref.WeakReference;

public final class MainActivity extends Activity {
    private static final int CAPTURE_PERMISSIONS = 1;
    private static WeakReference<MainActivity> visible = new WeakReference<>(null);
    private TextView status;
    private Button editorButton;
    private Button microphoneButton;
    private TextView review;
    private Button copy;
    private String launchError = "";

    @Override public void onCreate(Bundle state) {
        super.onCreate(state);
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(content);
        content.setPadding(dp(24), dp(32), dp(24), dp(24));
        scroll.setOnApplyWindowInsetsListener((view, insets) -> {
            if (Build.VERSION.SDK_INT >= 30) {
                var bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                content.setPadding(dp(24) + bars.left, dp(32) + bars.top,
                    dp(24) + bars.right, dp(24) + bars.bottom);
            } else {
                content.setPadding(dp(24) + insets.getSystemWindowInsetLeft(),
                    dp(32) + insets.getSystemWindowInsetTop(), dp(24) + insets.getSystemWindowInsetRight(),
                    dp(24) + insets.getSystemWindowInsetBottom());
            }
            return insets;
        });

        var title = text(getString(R.string.app_name), 32, 0xfff4eaff);
        if (Build.VERSION.SDK_INT >= 28) title.setAccessibilityHeading(true);
        content.addView(title);
        content.addView(text("Offline English dictation", 18, 0xffdbcaef));

        status = text("", 16, 0xfff4eaff);
        status.setPadding(0, dp(24), 0, dp(12));
        status.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        content.addView(status);

        editorButton = button("Enable text insertion");
        editorButton.setOnClickListener(view -> showEditorDisclosure());
        content.addView(editorButton);

        microphoneButton = button("Start floating mic");
        microphoneButton.setOnClickListener(view -> toggleFob());
        content.addView(microphoneButton);

        review = text("", 17, 0xfff4eaff);
        review.setPadding(0, dp(24), 0, dp(12));
        content.addView(review);
        copy = button("Copy transcript");
        copy.setOnClickListener(view -> copyReview());
        content.addView(copy);
        // A transcript leaves process memory only after an explicit Copy action.
        review.setTextIsSelectable(false);

        setContentView(scroll);
        refresh();
    }

    @Override protected void onResume() {
        super.onResume();
        visible = new WeakReference<>(this);
        refresh();
    }

    @Override protected void onPause() {
        if (visible.get() == this) visible.clear();
        super.onPause();
    }

    static void refreshCurrent() {
        MainActivity activity = visible.get();
        if (activity != null) activity.refresh();
    }

    private void refresh() {
        DictationService service = DictationService.active;
        boolean editorEnabled = EditorService.active() != null;
        editorButton.setVisibility(editorEnabled ? View.GONE : View.VISIBLE);
        microphoneButton.setEnabled(editorEnabled);
        microphoneButton.setText(service == null ? "Start floating mic" : "Stop floating mic");
        status.setText(service != null ? service.message()
            : (!launchError.isEmpty() ? launchError
               : editorEnabled ? "Start the floating mic, then open an app and focus a text field."
               : "Enable text insertion to use the floating mic in other apps."));
        String fallback = service == null ? "" : service.review();
        review.setText(fallback);
        review.setVisibility(fallback.isEmpty() ? View.GONE : View.VISIBLE);
        copy.setVisibility(fallback.isEmpty() ? View.GONE : View.VISIBLE);
    }

    private void showEditorDisclosure() {
        new AlertDialog.Builder(this)
            .setTitle("Allow ROAR to insert text")
            .setMessage("When you tap the floating mic, ROAR uses Android Accessibility to check "
                + "the focused field and insert your dictation there. Recognition runs on this phone. "
                + "ROAR skips password fields and checks the field again before inserting.")
            .setNegativeButton(android.R.string.cancel, null)
            .setPositiveButton("Open Accessibility", (dialog, which) -> {
                try {
                    startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS));
                } catch (RuntimeException exception) {
                    launchError = "Open Android Settings and find ROAR under Accessibility.";
                    refresh();
                }
            })
            .show();
    }

    private void toggleFob() {
        Intent intent = new Intent(this, DictationService.class);
        if (DictationService.active != null) {
            stopService(intent);
            return;
        }
        launchError = "";
        if (EditorService.active() == null) {
            refresh();
            return;
        }
        boolean needsMic = checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED;
        boolean needsNotifications = Build.VERSION.SDK_INT >= 33
            && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED;
        if (needsMic && needsNotifications) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO,
                Manifest.permission.POST_NOTIFICATIONS}, CAPTURE_PERMISSIONS);
        } else if (needsMic) {
            requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, CAPTURE_PERMISSIONS);
        } else {
            startFob(intent);
        }
    }

    private void startFob(Intent intent) {
        try {
            startForegroundService(intent);
        } catch (RuntimeException exception) {
            launchError = "The floating mic could not start. Check ROAR's microphone access.";
            refresh();
        }
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (request != CAPTURE_PERMISSIONS) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED
                && EditorService.active() != null) {
            startFob(new Intent(this, DictationService.class));
        } else {
            launchError = "Allow microphone access to start dictation.";
            refresh();
        }
    }

    private void copyReview() {
        DictationService service = DictationService.active;
        if (service == null || service.review().isEmpty()) return;
        ClipData clip = ClipData.newPlainText("ROAR dictation", service.review());
        if (Build.VERSION.SDK_INT >= 33) {
            PersistableBundle metadata = new PersistableBundle();
            metadata.putBoolean(ClipDescription.EXTRA_IS_SENSITIVE, true);
            clip.getDescription().setExtras(metadata);
        }
        getSystemService(ClipboardManager.class).setPrimaryClip(clip);
        Toast.makeText(this, "Copied", Toast.LENGTH_SHORT).show();
    }

    private Button button(String label) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setMinHeight(dp(48));
        return button;
    }

    private TextView text(String value, int size, int color) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        return view;
    }

    private int dp(int amount) {
        return Math.round(amount * getResources().getDisplayMetrics().density);
    }
}
