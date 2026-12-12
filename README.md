# HA Alexa Bridge

**Home Assistant komplett mit Alexa verbinden – Geräte, Automationen, Langzeit-Statistiken und Home Assistant Assist, ganz ohne Nabu Casa Abo.**

HA Alexa Bridge kombiniert eine **HACS-kompatible Home Assistant Custom Integration** (`custom_components/alexa_bridge`) mit einer **abhängigkeitsfreien AWS-Lambda-Brücke** (`aws_lambda/lambda_function.py`) für sowohl einen **Alexa Smart Home Skill (v3)** als auch einen **Alexa Custom Skill (v1.0)**.

---

## Highlights

- **Smart Home Skill v3 (ohne Aufrufnamen):** *„Alexa, schalte das Wohnzimmerlicht auf 40 Prozent“* – unterstützt Lichter (Helligkeit, Farbe, Farbtemperatur), Schalter, Thermostate, Rollläden/Tore, Schlösser, Alarmanlagen, Lüfter, Mediaplayer, Staubsauger, Sensoren, Binärsensoren, Szenen, Skripte und Automationen.
- **Custom Skill (*„Alexa, frag mein zuhause …“*):**
  - Geräte & Raumübersichten (*„Welche Lichter sind an?“*, *„Welche Fenster sind offen?“*)
  - Automationen auslösen, aktivieren/deaktivieren & Verlauf abfragen (*„Wann lief Gute Nacht zuletzt?“*)
  - **Statistik-Engine** auf Basis von Home Assistant **Long-Term Statistics & History** (*„Wie hoch war mein Stromverbrauch gestern / letzte Woche / diesen Monat?“*, Min/Max/Durchschnitt/Häufigkeit, individuelle Statistik-Aliase)
  - **Home Assistant Assist Integration:** Freie Fragen und KI-Konversationen direkt über `conversation.process`
- **Proactive State Updates:** Sofortige Status-Synchronisation (`ChangeReport` & `AddOrUpdateReport`) an das Alexa Event Gateway – inklusive Unterstützung für Alexa-Routinen auf Tür-/Fenster- und Bewegungsmeldern.
- **PIN-Schutz & Brute-Force-Sperre:** PBKDF2-gehashte PIN-Abfrage für sensible Aktionen (z. B. Tür aufschließen, Alarmanlage entschärfen, geschützte Automationen), HMAC-signierte Zwischenspeicherung und `alexa_bridge_pin_lockout`-Event bei Fehlversuchen.
- **mTLS-ready für Nginx Proxy Manager:** Unterstützt Client-Zertifikate direkt in der AWS Lambda **plus** optionalen Lambda-Function-URL-OAuth-Proxy, sodass bestehende mTLS-geschützte Proxies ohne neue öffentliche Ausnahmen weiterlaufen.
- **Keine externen PyPI-Abhängigkeiten:** Sowohl Integration (`requirements: []`) als auch AWS Lambda nutzen ausschließlich Python-Standardbibliothek & Home-Assistant-Bordmittel.

---

## Architektur

```
┌───────────────────────────┐
│        Amazon Alexa       │
│  Smart Home │ Custom Skill│
└──────┬──────┴──────┬──────┘
       │             │
       ▼             ▼
┌───────────────────────────┐       mTLS (Client-Zertifikat + TLS 1.2+)
│   AWS Lambda (eu-west-1)  ├───────────────────────────────────────────┐
│  lambda_function.py       │                                           │
│  + optional /oauth/token  │                                           ▼
└───────────────────────────┘                           ┌──────────────────────────────┐
                                                        │  Reverse Proxy (z. B. NPM)   │
                                                        └───────────────┬──────────────┘
                                                                        │
                                                                        ▼
                                                        ┌──────────────────────────────┐
                                                        │ Home Assistant Integration   │
                                                        │ custom_components/           │
                                                        │   alexa_bridge/              │
                                                        │  ├─ /api/alexa_bridge/       │
                                                        │  ├─ Recorder LTS & History   │
                                                        │  ├─ Assist (conversation)    │
                                                        │  └─ Proactive Event Gateway  │
                                                        └──────────────────────────────┘
```

---

## Projektstruktur

```text
.
├── custom_components/alexa_bridge/   # HACS-kompatible Home Assistant Integration
│   ├── __init__.py
│   ├── assist.py
│   ├── config_flow.py
│   ├── const.py
│   ├── custom_skill.py
│   ├── entity_resolver.py
│   ├── http_views.py
│   ├── manifest.json
│   ├── proactive.py
│   ├── security.py
│   ├── smart_home.py
│   ├── statistics_engine.py
│   ├── strings.json
│   └── translations/ (de.json, en.json)
├── aws_lambda/                       # Einheitliche AWS Lambda Bridge (0 Abhängigkeiten)
│   ├── lambda_function.py
│   ├── build_zip.sh
│   └── .env.example
├── alexa_skills/                     # Sprachmodelle & Skill-Manifest-Vorlagen
│   ├── custom_skill/
│   │   ├── interaction_model_de_DE.json
│   │   ├── interaction_model_en_US.json
│   │   └── skill_manifest_template.json
│   └── smart_home_skill/
│       └── skill_manifest_template.json
├── deploy/                           # Hilfsskripte für mTLS & NPM
│   ├── certs/generate_lambda_client_cert.sh
│   └── npm/
│       ├── mtls_zero_exposure_notes.md
│       └── npm_optional_token_location.conf
├── docs/
│   ├── SETUP_DE.md                   # Ausführliche Schritt-für-Schritt-Anleitung
│   ├── VOICE_COMMANDS_DE.md          # Übersicht aller Sprachbefehle
│   └── SECURITY.md                   # Sicherheitskonzept & Datenschutz
├── tests/                            # Vollständige Unit-Test-Suite (unittest)
├── hacs.json
└── LICENSE
```

---

## Schnellstart

1. **Integration installieren:** Über HACS (benutzerdefiniertes Repository) oder durch Kopieren von `custom_components/alexa_bridge` in deinen Home Assistant `custom_components`-Ordner.
2. **Integration einrichten:** In Home Assistant unter *Einstellungen → Geräte & Dienste → HA Alexa Bridge* Domains, Automations-Modus, Assist und optionale PIN festlegen.
3. **Lambda deployen:** `./aws_lambda/build_zip.sh` ausführen, ZIP in AWS Lambda (`eu-west-1`) hochladen und Umgebungsvariablen (siehe `aws_lambda/.env.example`) setzen.
4. **Alexa Skills anlegen:** Smart Home Skill & Custom Skill (`interaction_model_de_DE.json`) in der Amazon Developer Console erstellen, mit derselben Lambda ARN verbinden und Account Linking verknüpfen.

Die vollständige Anleitung inkl. mTLS-Client-Zertifikaten und Proaktiven Status-Updates findest du in [`docs/SETUP_DE.md`](docs/SETUP_DE.md).

---

## Entwicklung & Tests

```bash
python3 -m unittest discover -s tests -v
```

## Lizenz

MIT License — siehe [`LICENSE`](LICENSE).
