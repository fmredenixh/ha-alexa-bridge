# Sicherheitsarchitektur (HA Alexa Bridge)

Dieses Projekt ist darauf ausgelegt, Home Assistant sicher und ohne kostenpflichtige Cloud-Zwischenanbieter mit Alexa zu verbinden – einschließlich mTLS-geschützter Reverse Proxies.

---

## 1. Transportsicherheit & mTLS

- **TLS 1.2+**: Die AWS Lambda erzwingt mindestens TLS 1.2 und prüft standardmäßig das Server-Zertifikat deiner Home-Assistant-Domain.
- **Mutual TLS (mTLS)**: Über `MTLS_CLIENT_CERT_B64` und `MTLS_CLIENT_KEY_B64` präsentiert die Lambda beim Verbindungsaufbau ein dediziertes Client-Zertifikat (gespeichert mit Dateiberechtigung `0600` in `/tmp`).
- **OAuth Proxy über Lambda Function URL (Modus A)**: Verhindert, dass `/auth/token` öffentlich ohne Client-Zertifikat auf deinem Nginx Proxy Manager freigegeben werden muss. Die Lambda prüft das `OAUTH_PROXY_CLIENT_SECRET` per Constant-Time-Vergleich (`hmac.compare_digest`) und validiert `client_id` gegen eine feste Allowlist (`https://layla.amazon.com/`, etc.), bevor das Secret entfernt und der Request per mTLS an Home Assistant weitergeleitet wird.

---

## 2. Authentifizierung & Benutzerkontext

- Jeder HTTP-Endpunkt unter `/api/alexa_bridge/*` setzt `requires_auth = True` in Home Assistant voraus.
- Alexa-Aktionen verwenden den persönlichen OAuth2-Access-Token des verknüpften Home-Assistant-Benutzers; alle geschalteten Entitäten erscheinen im Home Assistant Logbuch unter diesem Benutzerkonto.
- Optional kann in Home Assistant eine Allowlist von **Custom Skill IDs** (`CONF_ALLOWED_SKILL_IDS`) gepflegt werden, sodass fremde Alexa Skills abgelehnt werden.

---

## 3. PIN-Schutz & Brute-Force-Absicherung

- **Hashing**: Die konfigurierte PIN wird niemals im Klartext gespeichert, sondern mit **PBKDF2-HMAC-SHA256** (200.000 Iterationen, 16-Byte-Zufalls-Salt) gehasht und zeitkonstant (`hmac.compare_digest`) geprüft.
- **Schutz sensibler Aktionen**: Standardmäßig (`pin_only_for_sensitive_actions = true`) bleiben *Abschließen*, *Scharfschalten* und *Zustandsabfragen* ohne PIN komfortabel nutzbar, während *Aufschließen*, *Entschärfen*, *Öffnen geschützter Rollläden/Tore* und *Ausführen geschützter Automationen* eine PIN verlangen.
- **Manipulation-sichere Session-Daten**: Bei der PIN-Abfrage im Custom Skill wird die vorgemerkte Aktion mit einer kurzen Ablaufzeit (60 Sekunden) und einer **HMAC-SHA256-Signatur** in `sessionAttributes` gesichert, sodass ein Client die vorgemerkte Aktion nicht verändern oder wiederverwenden kann.
- **Smart-Home-Direktbefehle**:
  - `Alexa.SecurityPanelController` (`Disarm`) prüft den von Alexa übermittelten 4-stelligen Sprach-PIN direkt gegen den PBKDF2-Hash in Home Assistant.
  - `Alexa.LockController` (`Unlock`) übermittelt in Alexas Smart Home v3 Protokoll keine PIN in der Directive – daher wird das Entriegeln per Smart Home bei gesetzter PIN standardmäßig blockiert und auf den PIN-geschützten Custom Skill verwiesen.
- **Sperre & Event**: Nach `N` Fehlversuchen (Standard: 3) sperrt `PinGuard` weitere Versuche temporär (Standard: 300 Sekunden) und feuert das Home-Assistant-Event `alexa_bridge_pin_lockout` auf dem Event-Bus (nutzbar für eigene Alarm-Benachrichtigungen).

---

## 4. Datenschutz & öffentliches Repository (Forgejo)

- Dieses Repository enthält **keinerlei** private Domains, IP-Adressen, Zertifikate, Secrets oder Benutzerdaten.
- Alle generierten Zertifikate (`*.pem`, `*.key`, `*.crt`, `deploy/certs/out/`), `.env`-Dateien und Build-ZIPs sind über `.gitignore` ausgeschlossen.
- Debug-Logs in `aws_lambda/lambda_function.py` maskieren automatisch Token-, Secret-, PIN- und Authorization-Felder.
