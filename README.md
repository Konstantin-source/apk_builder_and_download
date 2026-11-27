# Respawn APK Builder

Schlanker Docker-Container (Flutter + Android SDK + FastAPI Web-UI), um über **Tailscale** auf Port `5335` spontan vom Handy oder Desktop Android-APKs für [`bimooo-app/mobile-app`](https://github.com/bimooo-app/mobile-app) zu bauen und direkt herunterzuladen.

## Features

- **Direkt auf Port `5335` (kein Traefik-Container auf dem Server nötig):** Der Container exponiert `5335:8080`. Optionaler BasicAuth-Schutz direkt über `AUTH_USER` / `AUTH_PASS` in `.env` (und falls du deinen eigenen Traefik auf dem Client davor schaltest, kannst du `AUTH_USER`/`AUTH_PASS` einfach leer lassen).
- **Privates GitHub-Repo:** Authentifizierung per GitHub PAT über `GIT_ASKPASS` (Token landet weder in `.git/config` noch in Logs).
- **Passend für `mobile-app`:**
  - **Dev Firebase (`respawn-732bb`)**: Standard-Build (`lib/main.dart`, `USE_EMULATOR=false`, `AndroidDebugProvider`).
  - **Firebase Emulator**: Baut mit `--dart-define=USE_EMULATOR=true` und optionalem `EMULATOR_HOST`.
  - **Dev Preview**: Baut `lib/main_development.dart` (Offline-Fake-Daten).
- **Persistente Caches & Cleanup:** `./data/gradle`, `./data/pub`, `./data/repo`, `./data/apks` bleiben erhalten; ältere APKs jenseits der letzten `KEEP_APKS` (Standard: `5`) werden automatisch gelöscht.
- **Build-Sperre & Live-Log:** Immer nur 1 Build gleichzeitig, Live-Log via Server-Sent Events (SSE).

## Einrichtung auf dem Server

1. **Repository klonen:**
   ```bash
   cd /opt/apk-builder   # oder dein Wunschpfad
   git clone https://github.com/Konstantin-source/apk_builder_and_download.git .
   cp .env.example .env
   ```

2. **`.env` anpassen:**
   - `AUTH_USER` & `AUTH_PASS` (für den Browser-Login; leer lassen, wenn kein Login gewünscht ist)
   - `GITHUB_TOKEN=github_pat_...` (dein PAT für `bimooo-app/mobile-app`)

3. **Starten:**
   ```bash
   docker compose up -d --build
   ```

4. **Über Tailscale öffnen:**
   ```text
   http://<DEINE-TAILSCALE-IP>:5335
   ```
