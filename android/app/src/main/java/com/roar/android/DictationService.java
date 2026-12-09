package com.roar.android;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.widget.Toast;
import org.vosk.LibVosk;
import org.vosk.LogLevel;
import org.vosk.Model;
import org.vosk.android.StorageService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class DictationService extends Service implements OfflineCapture.Listener {
    static final String STOP = "com.roar.android.STOP";
    private static final int NOTIFICATION = 1;
    private static final String CHANNEL = "dictation";

    static DictationService active;

    private enum State { LOADING, READY, STARTING, RECORDING, FINISHING, ERROR }

    private final ExecutorService audio = Executors.newSingleThreadExecutor();
    private State state = State.LOADING;
    private String message = "Preparing the offline model…";
    private String review = "";
    private Model model;
    private OfflineCapture capture;
    private EditorService.Target target;

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent == null || STOP.equals(intent.getAction())) {
            stopSelf();
            return START_NOT_STICKY;
        }
        if (active == this) return START_NOT_STICKY;
        if (EditorService.active() == null || checkSelfPermission(Manifest.permission.RECORD_AUDIO)
                != PackageManager.PERMISSION_GRANTED) {
            stopSelf();
            return START_NOT_STICKY;
        }
        NotificationManager manager = getSystemService(NotificationManager.class);
        manager.createNotificationChannel(new NotificationChannel(CHANNEL, "ROAR dictation",
                NotificationManager.IMPORTANCE_LOW));
        try {
            if (Build.VERSION.SDK_INT >= 30) {
                startForeground(NOTIFICATION, notification(), ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE);
            } else {
                startForeground(NOTIFICATION, notification());
            }
        } catch (RuntimeException exception) {
            Toast.makeText(this, "Open ROAR and check microphone access.", Toast.LENGTH_LONG).show();
            stopSelf();
            return START_NOT_STICKY;
        }
        active = this;
        EditorService.refresh();
        try {
            LibVosk.setLogLevel(LogLevel.WARNINGS);
        } catch (RuntimeException | LinkageError exception) {
            change(State.ERROR, "Offline recognition is unavailable on this device.");
            return START_NOT_STICKY;
        }
        StorageService.unpack(this, "model", "roar-vosk-0.15", loaded -> {
            if (active != this) {
                loaded.close();
                return;
            }
            model = loaded;
            change(State.READY, "Open a text field, then tap the floating mic.");
        }, error -> {
            if (active == this) change(State.ERROR, "The offline model could not start. Stop and start ROAR to retry.");
        });
        return START_NOT_STICKY;
    }

    private Notification notification() {
        PendingIntent settings = PendingIntent.getActivity(this, 0,
            new Intent(this, MainActivity.class), PendingIntent.FLAG_IMMUTABLE);
        PendingIntent stop = PendingIntent.getService(this, 1,
            new Intent(this, DictationService.class).setAction(STOP), PendingIntent.FLAG_IMMUTABLE);
        return new Notification.Builder(this, CHANNEL)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(message)
            .setSmallIcon(R.drawable.ic_mic)
            .setContentIntent(settings)
            .setOngoing(true)
            .addAction(new Notification.Action.Builder(null, "Stop floating mic", stop).build())
            .build();
    }

    private void change(State next, String explanation) {
        state = next;
        message = explanation;
        getSystemService(NotificationManager.class).notify(NOTIFICATION, notification());
        EditorService.refresh();
    }

    String message() { return message; }
    String review() { return review; }
    boolean fobEnabled() { return state == State.READY || state == State.RECORDING; }
    boolean isRecording() { return state == State.RECORDING; }
    String fobDescription() {
        return switch (state) {
            case READY -> "Start dictation";
            case RECORDING -> "Stop dictation";
            case LOADING -> "Preparing the offline model";
            case STARTING -> "Starting the microphone";
            case FINISHING -> "Finishing dictation";
            case ERROR -> "Open ROAR to retry";
        };
    }

    void toggleCapture() {
        if (state == State.RECORDING) {
            change(State.FINISHING, "Finishing offline dictation…");
            capture.finish();
        } else if (state == State.READY) {
            begin();
        }
    }

    private void begin() {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            change(State.READY, "Open ROAR and allow microphone access.");
            return;
        }
        EditorService editor = EditorService.active();
        target = editor == null ? null : editor.captureTarget();
        if (target == null) {
            Toast.makeText(this, "Focus a supported text field first.", Toast.LENGTH_SHORT).show();
            return;
        }

        review = "";
        capture = new OfflineCapture(model, this);
        change(State.STARTING, "Starting the microphone…");
        audio.execute(capture);
    }

    @Override public void onRecording(OfflineCapture session) {
        if (session == capture) {
            change(State.RECORDING, "Listening. Tap the floating mic to stop.");
        }
    }

    @Override public void onError(OfflineCapture session) {
        if (session == capture) {
            error("Microphone unavailable. Check access and try again.");
        }
    }

    @Override public void onResult(OfflineCapture session, String raw) {
        if (session != capture) return;
        EditorService.Target initial = target;
        String text = Transcript.clean(raw);
        releaseCapture();
        if (text.isEmpty()) {
            change(State.READY, "No speech recognized. Tap to try again.");
            return;
        }
        EditorService current = EditorService.active();
        if (current != null && initial != null && current.insert(initial, text)) {
            change(State.READY, "Inserted. Tap the floating mic to dictate again.");
        } else {
            review = text;
            change(State.READY, "Could not confirm insertion. Open ROAR to review your text.");
            Toast.makeText(this, "Open ROAR to review your text.", Toast.LENGTH_SHORT).show();
        }
    }

    private void error(String explanation) {
        releaseCapture();
        change(State.READY, explanation);
        Toast.makeText(this, explanation, Toast.LENGTH_SHORT).show();
    }

    void abandonCapture() {
        if (capture != null) error("Dictation stopped because text insertion was disconnected.");
        if (active == this && EditorService.active() == null) stopSelf();
    }

    void overlayUnavailable() {
        message = "The floating mic could not open. Check Accessibility settings and try again.";
        MainActivity.refreshCurrent();
    }

    private void releaseCapture() {
        if (capture != null) capture.cancel();
        capture = null;
        target = null;
    }

    @Override public void onDestroy() {
        releaseCapture();
        if (model != null) audio.execute(model::close);
        audio.shutdown();
        review = "";
        if (active == this) {
            active = null;
            stopForeground(STOP_FOREGROUND_REMOVE);
            EditorService.refresh();
        }
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
