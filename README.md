# Respawn APK Builder

Schlanker Docker-Stack (Traefik + Flutter/Android SDK + FastAPI Web-UI), um über **Tailscale** auf Port `5335` spontan vom Handy oder Desktop Android-APKs für [`bimooo-app/mobile-app`](https://github.com/bimooo-app/mobile-app) zu bauen und direkt herunterzuladen.

## Features

- **Tailscale + Port `5335` + BasicAuth:** Kein öffentliches Port-Forwarding und keine Domain nötig. Traefik nimmt Anfragen auf Port `5335` an, schützt sie per BasicAuth und leitet intern an den Container-Port `8080` weiter. Der Traffic selbst ist durch Tailscale (WireGuard) verschlüsselt.
- **Privates GitHub-Repo:** Authentifizierung per GitHub PAT über `GIT_ASKPASS` (Token landet weder in `.git/config` noch in Logs).
- **Passend für `mobile-app`:**
  - **Dev Firebase (`respawn-732bb`)**: Standard-Build (`lib/main.dart`, `USE_EMULATOR=false`, `AndroidDebugProvider`).
  - **Firebase Emulator**: Baut mit `--dart-define=USE_EMULATOR=true` und optionalem `EMULATOR_HOST`.
  - **Dev Preview**: Baut `lib/main_development.dart` (Offline-Fake-Daten).
- **Persistente Caches & Cleanup:** `./data/gradle`, `./data/pub`, `./data/repo`, `./data/apks` bleiben erhalten; ältere APKs jenseits der letzten `KEEP_APKS` (Standard: `5`) werden automatisch gelöscht.
- **Build-Sperre & Live-Log:** Immer nur 1 Build gleichzeitig, Live-Log via Server-Sent Events (SSE).

## Einrichtung auf dem Server

1. **Repository auf den Server kopieren/klonen**, z. B. nach `/opt/apk-builder`:
   ```bash
   cd /opt
   git clone <dein-repo-url> apk-builder
   cd apk-builder
   cp .env.example .env
   ```

2. **GitHub PAT in `.env` eintragen** (`GITHUB_TOKEN=...`).
   - *Hinweis zur Laufzeit:* Ein **Fine-Grained PAT** läuft bei GitHub nach maximal **1 Jahr** ab (danach einfach in `.env` ersetzen und `docker compose up -d` ausführen). Ein **Classic PAT** kann theoretisch „No expiration“ haben, hat dafür aber Zugriff auf alle Repos. Alternativ läuft ein **SSH Deploy Key** nie ab.

3. **BasicAuth-Passwort-Hash erzeugen:**
   ```bash
   # Falls htpasswd nicht installiert ist: sudo apt-get install -y apache2-utils
   htpasswd -nbB admin 'dein-sicheres-passwort'
   ```
   > **Wichtig:** Jedes `$` im Hash in der `.env` als `$$` verdoppeln (z. B. `admin:$$2y$$05$$...`), damit Docker Compose es nicht als Variable interpretiert.

4. **Starten:**
   ```bash
   docker compose up -d --build
   ```

5. **Im Browser / auf dem Handy (mit aktivem Tailscale) öffnen:**
   ```
   http://<tailscale-ip-oder-hostname>:5335
   ```
   *(Optional: Falls du HTTPS über Tailscale MagicDNS möchtest, kannst du auf dem Server `tailscale serve --bg 5335` ausführen.)*
