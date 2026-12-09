package com.roar.android;

final class Pcm48To16 {
    private int sum;
    private int pending;

    int convert(short[] samples, int count, short[] output) {
        int written = 0;
        for (int index = 0; index < count; index++) {
            sum += samples[index];
            if (++pending == 3) {
                output[written++] = (short) (sum / 3);
                pending = 0;
                sum = 0;
            }
        }
        return written;
    }
}
