# ROAR Android recovery implementation plan

**Goal.** Put the existing Android core workflow back in a buildable, offline Android app inside the ROAR repo.

**Source.** The approved reference is the supplied ROAR Android 0.8.4 APK plus the desktop behavior at this branch's base. Keep the original app ID for release builds and give the debug build an independent ID.

1. Add the Android Gradle project with the same minimum SDK, Vosk version and a pinned copy of the upstream English model. Build output and model weights stay out of Git.
2. Test the transcript cleanup against desktop cases and test insertion when the app, field, cursor or security state changes. Generate Android's cleanup patterns from the checked-in Python rules during the build.
3. Add foreground microphone lifecycle, floating control, offline transcription and guarded delivery. Provide an explicit copy action for review text when delivery fails.
4. Verify unit tests, lint, the assembled APK, debug identity, model files and permissions. Run device checks if available and document the smoke procedure.
