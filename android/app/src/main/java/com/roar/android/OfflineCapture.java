package com.roar.android;

import android.annotation.SuppressLint;
import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import org.json.JSONException;
import org.json.JSONObject;
import org.vosk.Model;
import org.vosk.Recognizer;
import java.io.IOException;

/** Owns one bounded microphone session on the dictation worker. */
final class OfflineCapture implements Runnable {
    private static final int VOSK_RATE = 16_000;
    private static final int FALLBACK_RATE = 48_000;
    private static final long MAX_DURATION_MS = 90_000;

    interface Listener {
        void onRecording(OfflineCapture capture);
        void onResult(OfflineCapture capture, String text);
        void onError(OfflineCapture capture);
    }

    private final Handler main = new Handler(Looper.getMainLooper());
    private final Model model;
    private final Listener listener;
    private volatile boolean finishRequested;
    private volatile boolean cancelled;

    OfflineCapture(Model model, Listener listener) {
        this.model = model;
        this.listener = listener;
    }

    void finish() { finishRequested = true; }

    void cancel() {
        cancelled = true;
        finish();
    }

    @Override public void run() {
        if (cancelled) return;
        try {
            String text = record();
            if (!cancelled) main.post(() -> listener.onResult(this, text));
        } catch (IOException | RuntimeException | LinkageError exception) {
            if (!cancelled) main.post(() -> listener.onError(this));
        } catch (InterruptedException exception) {
            Thread.currentThread().interrupt();
            if (!cancelled) main.post(() -> listener.onError(this));
        }
    }

    private String record() throws IOException, InterruptedException {
        StringBuilder parts = new StringBuilder();
        try (Recognizer recognizer = new Recognizer(model, VOSK_RATE)) {
            AudioRecord recorder = openRecorder(VOSK_RATE);
            if (recorder == null) recorder = openRecorder(FALLBACK_RATE);
            if (recorder == null) throw new IOException("No supported microphone sample rate");
            try {
                if (cancelled) return "";
                recorder.startRecording();
                if (recorder.getRecordingState() != AudioRecord.RECORDSTATE_RECORDING) {
                    throw new IOException("Microphone did not start");
                }
                main.post(() -> listener.onRecording(this));
                int inputRate = recorder.getSampleRate();
                short[] input = new short[inputRate / 10];
                short[] resampled = new short[VOSK_RATE / 10];
                Pcm48To16 converter = new Pcm48To16();
                long deadline = SystemClock.elapsedRealtime() + MAX_DURATION_MS;
                while (!finishRequested && SystemClock.elapsedRealtime() < deadline) {
                    int count = recorder.read(input, 0, input.length, AudioRecord.READ_NON_BLOCKING);
                    if (count < 0) throw new IOException("Microphone read failed");
                    if (count == 0) {
                        Thread.sleep(10);
                    } else {
                        short[] audio = input;
                        if (inputRate == FALLBACK_RATE) {
                            count = converter.convert(input, count, resampled);
                            audio = resampled;
                        }
                        if (count > 0 && recognizer.acceptWaveForm(audio, count)) {
                            append(parts, recognizer.getResult());
                        }
                    }
                }
            } finally {
                try {
                    if (recorder.getRecordingState() == AudioRecord.RECORDSTATE_RECORDING) recorder.stop();
                } finally {
                    recorder.release();
                }
            }
            if (!cancelled) append(parts, recognizer.getFinalResult());
        }
        return parts.toString();
    }

    // DictationService checks the user-granted microphone permission before scheduling capture.
    @SuppressLint("MissingPermission")
    private static AudioRecord openRecorder(int rate) {
        int buffer = AudioRecord.getMinBufferSize(rate, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT);
        if (buffer < 1) return null;
        try {
            AudioFormat format = new AudioFormat.Builder().setSampleRate(rate)
                .setChannelMask(AudioFormat.CHANNEL_IN_MONO)
                .setEncoding(AudioFormat.ENCODING_PCM_16BIT).build();
            AudioRecord recorder = new AudioRecord.Builder().setAudioFormat(format)
                .setAudioSource(MediaRecorder.AudioSource.VOICE_RECOGNITION)
                .setBufferSizeInBytes(Math.max(buffer, rate / 2)).build();
            if (recorder.getState() == AudioRecord.STATE_INITIALIZED && recorder.getSampleRate() == rate) {
                return recorder;
            }
            recorder.release();
        } catch (IllegalArgumentException | UnsupportedOperationException exception) {
            // Try the other supported sample rate.
        }
        return null;
    }

    private static void append(StringBuilder parts, String segment) throws IOException {
        try {
            String text = new JSONObject(segment).optString("text", "");
            if (!text.isEmpty()) {
                if (parts.length() > 0) parts.append(' ');
                parts.append(text);
            }
        } catch (JSONException exception) {
            throw new IOException("Invalid offline recognition result", exception);
        }
    }
}
