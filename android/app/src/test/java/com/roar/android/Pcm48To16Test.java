package com.roar.android;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

public class Pcm48To16Test {
    @Test public void combinesSamplesAcrossReadBoundaries() {
        var converter = new Pcm48To16();
        short[] output = new short[2];
        assertEquals(0, converter.convert(new short[]{300, 600}, 2, output));
        assertEquals(2, converter.convert(new short[]{900, -32768, -32768, -32768}, 4, output));
        assertEquals(600, output[0]);
        assertEquals(-32768, output[1]);
    }
}
