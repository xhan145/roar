# ROAR for Android

<!-- ROAR-VERSION -->
**Version:** v0.8.5
<!-- /ROAR-VERSION -->

The recovery project brings ROAR's core tap-to-dictate workflow back into source control. The 0.8.4 APK was the reference for the floating mic, offline English recognition and insertion through Android Accessibility. Java implements the Android lifecycle and imports the desktop's `cleanup.py` rules at build time.

## Build

Install JDK 17 or 21, Android SDK Platform 36 and Python 3.11 or newer. Set `JAVA_HOME` and `ANDROID_HOME` for that installation. From `android/` in PowerShell:

```powershell
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug :app:assembleDebug
```

The first build downloads the pinned Vosk English model and verifies its SHA-256 before packaging it. To use an already downloaded official model ZIP, pass `"-ProarModelZip=C:/path/to/vosk-model-small-en-us-0.15.zip"`. Set `-ProarPython` to an explicit Python executable if needed. The assembled APK is at `app/build/outputs/apk/debug/app-debug.apk`.

The debug build uses `com.roar.android.recovery` and appears as **ROAR Recovery**. It can be installed alongside the 0.8.4 APK. A release build preserves `com.roar.android`; upgrading an existing install requires the matching signing key. Keep signing keys and the supplied APK outside Git.

## Device smoke

1. Install the recovery APK on Android 8.0 or newer. Open ROAR Recovery, read the disclosure, and enable its service in Android Accessibility. Some Android builds require allowing restricted settings for a sideloaded app. Only enable it for a build you trust.
2. Allow the microphone and start the floating mic while ROAR is on screen. Wait for the model to be ready.
3. With networking disabled, focus an editable field in a separate app. Tap the mic, speak, then tap it again. Verify the text appears at the caret and respects an existing selection.
4. Start in one field, move focus or edit the field before ending dictation, and confirm nothing is inserted automatically. Open ROAR to review the transcript. Check its explicit Copy action.
5. With a password field focused, tap the mic and confirm no recording starts. Stop the floating mic and confirm the overlay and notification disappear.

This build restores the core dictation path. The supplied APK also contained additional settings, correction, snippet and profile features. Those have not been restored in this recovery build.
