# Installations- und Einrichtungsanleitung (HA Alexa Bridge)

Diese Anleitung führt dich Schritt für Schritt durch die komplette Einrichtung von **HA Alexa Bridge** – inklusive **Smart Home Skill**, **Custom Skill**, **mTLS-Client-Zertifikat für Nginx Proxy Manager**, **Proactive State Updates**, **PIN-Schutz** und **Home Assistant Assist**.

---

## Überblick über die Architektur

```
  Alexa (Smart Home Skill) ──┐
                             ├──► AWS Lambda (eu-west-1 / Ireland)
  Alexa (Custom Skill) ──────┘        │
                                      │ HTTPS + mTLS Client-Zertifikat
                                      ▼
                            Nginx Proxy Manager (ha.example.com)
                                      │
                                      ▼
                            Home Assistant (/api/alexa_bridge/*)
                              ├── Smart Home v3 (Geräte, Szenen, Automationen)
                              ├── Custom Skill (Statistiken, Assist, PIN-Dialog)
                              └── Proactive Events ──► Alexa Event Gateway (EU)
```

**Kosten:**
- Home Assistant Custom Integration: **0 €**
- Amazon Developer Account: **0 €** (solange die Skills privat bleiben und nicht im Skill Store veröffentlicht werden)
- AWS Lambda: **0 €** im dauerhaften AWS Free Tier (1 Million Aufrufe/Monat kostenlos; ein typischer Haushalt verbraucht < 10.000 Aufrufe/Monat)

---

## Schritt 1: Home Assistant Integration installieren (HACS oder manuell)

### Variante A: Über HACS (empfohlen)
1. Öffne in Home Assistant **HACS → Integrationen → Menü (⋮) → Benutzerdefinierte Repositories**.
2. Füge die URL deines Forgejo-Repositories ein (z. B. `https://forgejo.example.com/your-user/ha-alexa-bridge`) und wähle als Kategorie **Integration**.
3. Suche nach **HA Alexa Bridge** und klicke auf **Herunterladen**.
4. Starte Home Assistant neu.

### Variante B: Manuelle Installation
1. Kopiere den Ordner `custom_components/alexa_bridge` in das Verzeichnis `<HA-Config>/custom_components/alexa_bridge`.
2. Starte Home Assistant neu.

### Integration in Home Assistant konfigurieren
1. Gehe zu **Einstellungen → Geräte & Dienste → Integration hinzufügen**.
2. Suche nach **HA Alexa Bridge**.
3. Wähle im Dialog:
   - **Hauptsprache**: `Deutsch (de-DE)`
   - **Freigegebene Domains**: Gewünschte Domains auswählen (z. B. `light`, `switch`, `climate`, `cover`, `lock`, `alarm_control_panel`, `automation`, `scene`, `script`, `sensor`, `binary_sensor`)
   - **Automationen im Smart Home Skill**: `scene` (als Alexa-Szene auslösbar), `switch` (aktivieren/deaktivieren) oder `both` (beides)
   - **Home Assistant Assist aktivieren**: aktivieren für freie Fragen
   - **Optionale Sicherheits-PIN**: 4–8 Ziffern eingeben (z. B. für Schlösser/Alarmanlage) – wird als PBKDF2-SHA256-Hash gespeichert.
4. Über **Konfigurieren** kannst du später jederzeit Entitäten ein-/ausschließen, **Statistik-Aliase** (z. B. `stromverbrauch=sensor.gesamtverbrauch_kwh`) pflegen, PIN-Regeln anpassen und LWA-Daten hinterlegen.

---

## Schritt 2: mTLS-Client-Zertifikat für AWS Lambda erzeugen *(nur bei Client-Zertifikatsschutz in NPM)*

Wenn dein Nginx Proxy Manager bereits `ssl_client_certificate /data/custom_ssl/ca.crt;` mit `ssl_verify_client optional;` erzwingt:

1. Führe auf einem System mit Zugriff auf deine NPM-CA (`ca.crt` und `ca.key`) das Hilfsskript aus:
   ```bash
   chmod +x deploy/certs/generate_lambda_client_cert.sh
   ./deploy/certs/generate_lambda_client_cert.sh \
     --ca-cert /pfad/zu/ca.crt \
     --ca-key /pfad/zu/ca.key
   ```
2. Das Skript erstellt das Zertifikat im ignorierten Verzeichnis `deploy/certs/out/` und gibt dir zwei fertige einzeilige Base64-Werte aus:
   - `MTLS_CLIENT_CERT_B64=...`
   - `MTLS_CLIENT_KEY_B64=...`
3. Bewahre diese Ausgaben sicher für Schritt 3 auf und **committe niemals** Dateien aus `deploy/certs/out/`!

> **Wichtig zu Nginx Proxy Manager:**
> Bei Verwendung von **Modus A (Lambda Function URL OAuth Proxy)** musst du an deiner bestehenden NPM-Konfiguration **nichts ändern**! Details findest du in [`deploy/npm/mtls_zero_exposure_notes.md`](../deploy/npm/mtls_zero_exposure_notes.md).

---

## Schritt 3: Einheitliche AWS Lambda Funktion erstellen

1. Baue das Lambda-ZIP lokal:
   ```bash
   chmod +x aws_lambda/build_zip.sh
   ./aws_lambda/build_zip.sh
   ```
   Dadurch entsteht `aws_lambda/dist/ha_alexa_bridge_lambda.zip`.

2. Öffne die **AWS Lambda Console** und wähle zwingend die passende Region für Europa:
   - **Europa (Irland) — `eu-west-1`** *(für `de-DE` / EU Alexa Skills erforderlich!)*
   - *(Hinweis: Für Nordamerika `us-east-1`, für Fernost `us-west-2`)*

3. Klicke auf **Create function (Funktion erstellen)**:
   - **Name**: `ha-alexa-bridge`
   - **Runtime**: `Python 3.12` (oder `Python 3.13` / `3.14`)
   - **Architecture**: `arm64` oder `x86_64`

4. Lade unter **Code → Upload from → .zip file** die Datei `aws_lambda/dist/ha_alexa_bridge_lambda.zip` hoch.

5. Stelle unter **Configuration → General configuration → Edit** das **Timeout** auf **10 Sekunden** (Standard 3s ist bei Cold-Starts oft zu knapp).

6. Setze unter **Configuration → Environment variables** folgende Variablen:
   | Variable | Wert |
   | --- | --- |
   | `HA_BASE_URL` | `https://ha.example.com` *(deine Domain ohne Slash am Ende)* |
   | `REQUEST_TIMEOUT` | `8.0` |
   | `DEFAULT_LOCALE` | `de-DE` |
   | `MTLS_CLIENT_CERT_B64` | *(nur bei mTLS)* Ausgabe aus Schritt 2 |
   | `MTLS_CLIENT_KEY_B64` | *(nur bei mTLS)* Ausgabe aus Schritt 2 |
   | `OAUTH_PROXY_ENABLED` | `true` *(empfohlen bei mTLS — Modus A)* |
   | `OAUTH_PROXY_CLIENT_SECRET` | Zufälliger sicherer String, z. B. `openssl rand -hex 32` |
   | `OAUTH_ALLOWED_CLIENT_IDS` | `https://layla.amazon.com/,https://pitangui.amazon.com/,https://alexa.amazon.co.jp/` |

7. *(Nur bei Modus A mit mTLS)* Aktiviere eine **Lambda Function URL**:
   - **Configuration → Function URL → Create function URL**
   - **Auth type**: `NONE` *(die Authentifizierung erfolgt über `OAUTH_PROXY_CLIENT_SECRET` und `client_id`-Whitelist)*
   - Notiere dir die erzeugte URL, z. B. `https://xyz123.lambda-url.eu-west-1.on.aws/`.

8. Füge unter **Configuration → Permissions → Resource-based policy** *(oder über „Add trigger“)* später die Trigger für **Alexa Smart Home** und **Alexa Skills Kit** hinzu (mit den jeweiligen Skill IDs aus Schritt 4 & 5).

9. Notiere dir oben rechts die **Function ARN** (z. B. `arn:aws:lambda:eu-west-1:123456789012:function:ha-alexa-bridge`).

---

## Schritt 4: Alexa Smart Home Skill anlegen (direkte Steuerung ohne Aufrufnamen)

1. Öffne die [Amazon Developer Console – Alexa](https://developer.amazon.com/alexa/console/ask) (melde dich mit **demselben Amazon-Konto** an, das auf deinen Echo-Geräten genutzt wird!).
2. Klicke auf **Create Skill**:
   - **Skill name**: `Home Assistant Smart Home`
   - **Primary locale**: `German (DE)`
   - **Type of experience**: `Smart Home`
   - **Model**: `Smart Home` (`Payload version: v3`)
3. Kopiere auf der **Build / Smart Home**-Seite deine **Your Skill ID** (z. B. `amzn1.ask.skill....`).
4. Gehe in **AWS Lambda → Add trigger → Alexa Smart Home** und trage diese Skill ID ein.
5. Trage in der Alexa Developer Console unter **Smart Home service endpoint → Europe** deine **Lambda ARN** ein und speichere.
6. Öffne links **Account Linking** und aktiviere **Do you allow users to create an account or link to an existing account with you?** mit:
   - **Authorization Grant Type**: `Auth Code Grant`
   - **Your Web Authorization URI**: `https://ha.example.com/auth/authorize`
   - **Access Token URI**:
     - Bei mTLS (Modus A): `https://<deine-lambda-url>/oauth/token`
     - Ohne mTLS (oder Modus B): `https://ha.example.com/auth/token`
   - **Your Client ID**: `https://layla.amazon.com/` *(Wichtig: Für Europa exakt mit abschließendem `/`!)*
   - **Your Client Secret**:
     - Bei Modus A: dein `OAUTH_PROXY_CLIENT_SECRET`
     - Ohne Proxy: ein beliebiger zufälliger String
   - **Client Authentication Scheme**: `HTTP Basic (Recommended)`
   - **Scope**: leer lassen (oder `smart_home`)
   - **Domain List**: `ha.example.com`
7. **Speichern** nicht vergessen!

---

## Schritt 5: Alexa Custom Skill anlegen (Automationen, Statistiken, Assist, PIN)

1. Erstelle einen zweiten Skill in der Alexa Developer Console:
   - **Skill name**: `Home Assistant Zuhause`
   - **Primary locale**: `German (DE)`
   - **Type of experience**: `Other` → `Custom`
   - **Hosting**: `Provision your own`
2. Gehe zu **Build → JSON Editor**:
   - Kopiere den gesamten Inhalt aus [`alexa_skills/custom_skill/interaction_model_de_DE.json`](../alexa_skills/custom_skill/interaction_model_de_DE.json) hinein.
   - Klicke auf **Save** und anschließend auf **Build Model** (warte, bis der Build erfolgreich abgeschlossen ist).
3. Gehe zu **Build → Endpoint → AWS Lambda ARN**:
   - Trage unter **Default Region** (und **Europe**) dieselbe **Lambda ARN** aus Schritt 3 ein.
   - Kopiere deine Custom Skill ID (`amzn1.ask.skill....`).
4. Füge in **AWS Lambda → Add trigger → Alexa Skills Kit** diese Custom Skill ID hinzu.
5. Konfiguriere unter **Account Linking** exakt dieselben Werte wie in Schritt 4.6!
6. *(Optional empfohlen)* Trage die Custom Skill ID in Home Assistant unter **HA Alexa Bridge → Konfigurieren → PIN-Schutz & Skill-Sicherheit → Erlaubte Custom-Skill-IDs** ein.

---

## Schritt 6: Skills in der Alexa App verknüpfen (Account Linking)

> **Hinweis bei mTLS:** Da `Your Web Authorization URI` auf `https://ha.example.com/auth/authorize` zeigt, öffne diesen Verknüpfungsschritt auf einem Gerät in deinem **Heimnetz / VPN** oder mit installiertem **Client-Zertifikat**.

1. Öffne die **Alexa App** (oder `https://alexa.amazon.de`) → **Mehr → Skills & Spiele → Meine Skills → Entwickler** (ganz nach rechts wischen).
2. Wähle **Home Assistant Smart Home** → **Zur Verwendung aktivieren**.
3. Melde dich mit deinem Home Assistant Benutzerkonto an. Danach sucht Alexa automatisch deine Geräte.
4. Wiederhole den Vorgang für **Home Assistant Zuhause** (`mein zuhause`).

---

## Schritt 7: Proaktive Status-Updates aktivieren *(optional, empfohlen)*

Damit Alexa Statusänderungen (z. B. Licht am Wandschalter betätigt, Fenster geöffnet, Schloss verriegelt) sofort in der Alexa App anzeigt und als **Alexa-Routine-Auslöser** (z. B. Bewegungsmelder/Türkontakt) nutzen kann:

1. Aktiviere in der Alexa Developer Console beim **Smart Home Skill** unter **Permissions**:
   - **Send Alexa Events** einschalten.
2. Kopiere ganz unten auf derselben Seite unter **Alexa Skill Messaging**:
   - **Client ID** (`amzn1.application-oa2-client....`)
   - **Client Secret**
3. Trage beide Werte in Home Assistant unter **HA Alexa Bridge → Konfigurieren → Proaktive Status-Updates (LWA)** ein:
   - **Proaktive Status-Updates aktivieren**: `An`
   - **Alexa-Region**: `Europe (api.eu.amazonalexa.com)`
   - **Alexa Skill Client ID (LWA)** & **Client Secret** speichern.
4. **Wichtig:** Deaktiviere den **Home Assistant Smart Home**-Skill in der Alexa App einmal und aktiviere/verknüpfe ihn direkt neu. Erst beim Neu-Verknüpfen sendet Amazon das `AcceptGrant`-Ereignis an Home Assistant!

---

## Schritt 8: Testen & Fehlerbehebung

### Gesundheitscheck von Home Assistant
Rufe im Heimnetz (oder mit Bearer Token) auf:
```bash
curl -s -H "Authorization: Bearer DEIN_HA_TOKEN" https://ha.example.com/api/alexa_bridge/health
```
Erwartete Antwort:
```json
{
  "status": "ok",
  "version": "1.0.0",
  "exposed_entities": 42,
  "smart_home_endpoints": 38,
  "proactive_enabled": true,
  "proactive_authorized": true,
  "pin_configured": true,
  "assist_enabled": true
}
```

### Häufige Fehler & Lösungen
| Problem | Ursache & Lösung |
| --- | --- |
| `Error: invalid client id or redirect uri` beim Verknüpfen | In der Alexa Console fehlt der abschließende Slash `/` bei `https://layla.amazon.com/`. |
| `403 Forbidden` im Lambda CloudWatch Log | mTLS-Client-Zertifikat fehlt oder passt nicht zur `ca.crt` auf dem NPM, oder `OAUTH_PROXY_ENABLED` ist aus. |
| Alexa findet keine Geräte | Prüfe `exposed_domains` in den Integrations-Optionen und ob Lambda in `eu-west-1` läuft. |
| Statistiken sagen „keine Daten“ | Prüfe, ob die Entität im Home Assistant `recorder` aufgezeichnet wird und ggf. einen Statistik-Alias besitzt. |
| `AcceptGrant` schlägt fehl | LWA Client ID / Client Secret falsch oder `Send Alexa Events` im Smart Home Skill nicht aktiviert. |
