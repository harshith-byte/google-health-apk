# Android app

Kotlin, Jetpack Compose, Material 3. A thin client: it talks only to the backend
(`docs/mvp-spec.md`, section 3).

## Status (M2)

Done in the code, **not yet compiled or run** (the sandbox it was written in has no
Android SDK): project scaffold, the API client, a Settings screen (server address and
token, checked against `GET /auth/check` before saving) and a Today screen (day totals
and meals from `GET /meals`).

Still to build: Add sheet, barcode scan, photo and text logging, the Confirm screen,
recent and favourite meals, and the goal bars on Today (needs a goals endpoint on the
backend first).

## Run it

1. Start the backend (see the main README) and note its address and `APP_TOKEN`.
2. Open the `android/` folder in Android Studio (a recent stable version) and let it sync.
   If it offers to update the Android Gradle plugin or library versions, accept.
3. Run the `app` configuration on your phone or an emulator.
4. In Settings enter the server address and the token. On an emulator the computer's
   localhost is `http://10.0.2.2:8000`. Debug builds allow plain `http://`; use `https://`
   for the AWS server.

From the command line: `./gradlew assembleDebug` and `./gradlew test`.

## Layout

```
app/src/main/java/app/healthtracker/
  data/   Api.kt (response models and endpoints), ApiFactory.kt, ApiResult.kt, ServerSettings.kt
  ui/     screens, MainViewModel.kt, Format.kt, Theme.kt
  MainActivity.kt
```

When a backend response model changes, change the matching class in `data/Api.kt`.
