package com.roar.android;

import org.junit.Test;
import static org.junit.Assert.assertEquals;

public class TranscriptTest {
    @Test public void followsDesktopCleanupCases() {
        assertEquals("Hello there", Transcript.clean("Um, hello there"));
        assertEquals("I had had enough", Transcript.clean("i had had enough"));
        assertEquals("We should go to the store", Transcript.clean("we we should go to to the store"));
        assertEquals("Uh-huh", Transcript.clean("uh-huh"));
        assertEquals("That works", Transcript.clean("tha- that works"));
        assertEquals("E- mail me", Transcript.clean("e- mail me"));
        assertEquals("I think, so", Transcript.clean("I think, um, so"));
        assertEquals("", Transcript.clean("hmm."));
        assertEquals("I like it", Transcript.clean("i like it"));
        assertEquals("Hello, world", Transcript.clean("hello  ,  world"));
    }
}
