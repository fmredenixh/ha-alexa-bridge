# Nginx Proxy Manager (mTLS) — Zero Public Exposure vs. Optional Bypass

Wenn deine Home-Assistant-Domain über Nginx Proxy Manager (NPM) bereits durch ein Client-Zertifikat (`ssl_client_certificate` + `ssl_verify_client optional;` mit `403`-Sperre für fremde IPs ohne Zertifikat) geschützt ist, hast du zwei Möglichkeiten für das **OAuth2 Account Linking** von Alexa:

---

## Modus A (Empfohlen): Null Änderungen an NPM (Zero Public Exposure)

Deine bestehende NPM-Konfiguration (inkl. Client-Zertifikat, lokalen LAN/VPN-Ausnahmen und beliebigen `/.well-known/...`-Pfaden) bleibt **zu 100 % unverändert**.

### Warum das funktioniert:
1. **Einmaliges Account Linking (Authorization URI `https://ha.example.com/auth/authorize`)**:
   Den Browser-Login beim Verknüpfen in der Alexa App bzw. im Browser erledigst du einmalig aus deinem **Heimnetz / VPN** oder von einem Gerät **mit deinem Client-Zertifikat**.
2. **Token-Austausch & automatischer Token-Refresh (Access Token URI)**:
   Amazon schickt die Token-Anfrage **nicht** an einen ungeschützten NPM-Endpunkt, sondern an die **AWS Lambda Function URL** (`https://<lambda-url>/oauth/token`), geschützt über ein eigenes `client_secret`.
3. **mTLS-Tunnel von Lambda zu Home Assistant**:
   Die AWS Lambda prüft `client_id` und `client_secret`, entfernt das Proxy-Secret und leitet den Request mit dem **mTLS Client-Zertifikat** (`MTLS_CLIENT_CERT_B64` / `MTLS_CLIENT_KEY_B64`) intern an `https://ha.example.com/auth/token` weiter.

**Ergebnis:**
- Kein einziger neuer Pfad auf deiner Domain ohne Client-Zertifikat erreichbar.
- Jeder API-Aufruf von Alexa zu Home Assistant (`/api/alexa_bridge/*` und `/auth/token`) ist doppelt abgesichert (OAuth2 Bearer Token + mTLS Client-Zertifikat).

### Benötigte Einstellungen für Modus A:
- **AWS Lambda**: Function URL aktivieren (`Auth type: NONE`), Umgebungsvariablen:
  - `OAUTH_PROXY_ENABLED=true`
  - `OAUTH_PROXY_CLIENT_SECRET=<zufälliger-32-byte-hex-string>`
  - `MTLS_CLIENT_CERT_B64=<base64-client-cert>`
  - `MTLS_CLIENT_KEY_B64=<base64-client-key>`
- **Alexa Developer Console (Account Linking)**:
  - **Authorization URI**: `https://ha.example.com/auth/authorize`
  - **Access Token URI**: `https://<deine-lambda-function-url>/oauth/token`
  - **Your Client ID**: `https://layla.amazon.com/` *(EU; exakt mit abschließendem `/`!)*
  - **Your Client Secret**: exakt dein `OAUTH_PROXY_CLIENT_SECRET`
  - **Client Authentication Scheme**: `HTTP Basic (Recommended)` oder `Credentials in request body` (Lambda unterstützt beide!)

---

## Modus B (Alternative): Direkter `/auth/token`-Endpunkt auf NPM

Falls du auf eine Lambda Function URL verzichten möchtest, muss NPM den Pfad `= /auth/token` ohne mTLS-Client-Zertifikat durchlassen (da Amazons OAuth-Client kein mTLS-Client-Zertifikat sendet).

**Wichtiger Nginx-Hinweis:** In deiner NPM-Konfiguration wird `if ($allow_access = 0)` auf Server-Ebene (Rewrite-Phase) ausgewertet. Daher muss die Ausnahme für `= /auth/token` ebenfalls `$allow_access` setzen, **bevor** `if ($allow_access = 0) { return 403; }` greift — ein bloßer `location = /auth/token`-Block reicht in Nginx nicht aus!

Eine passende Beispielkonfiguration findest du in [`npm_optional_token_location.conf`](npm_optional_token_location.conf).
