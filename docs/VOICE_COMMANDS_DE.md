# Sprachbefehle-Übersicht (Deutsch)

Mit **HA Alexa Bridge** stehen dir sowohl **direkte Smart-Home-Befehle** (ohne Skill-Namen) als auch **erweiterte Custom-Skill-Befehle** („Alexa, frag mein zuhause …“) zur Verfügung.

---

## 1. Direkte Steuerung über den Smart Home Skill (ohne Aufrufnamen)

- **Lichter & Schalter:**
  - *„Alexa, schalte das Wohnzimmerlicht ein.“*
  - *„Alexa, dimme die Deckenlampe auf 40 Prozent.“*
  - *„Alexa, stelle die Schreibtischlampe auf Warmweiß / Blau.“*
- **Heizung / Klima:**
  - *„Alexa, stelle das Wohnzimmer-Thermostat auf 21 Grad.“*
  - *„Alexa, wie ist die Temperatur im Schlafzimmer?“*
- **Rollläden & Garagentor:**
  - *„Alexa, öffne den Rollladen im Wohnzimmer.“*
  - *„Alexa, fahre den Rollladen auf 50 Prozent.“*
- **Automationen & Szenen:**
  - *„Alexa, aktiviere Gute Nacht.“* *(im Modus `scene` oder `both`)*
  - *„Alexa, schalte die Automation Urlaubsmodus aus.“* *(im Modus `switch` oder `both`)*
- **Alarmanlage (mit 4-stelliger PIN):**
  - *„Alexa, schalte die Alarmanlage scharf.“*
  - *„Alexa, entschärfe die Alarmanlage.“* *(Alexa fragt nach deiner PIN)*

---

## 2. Custom Skill: Geräte & Räume abfragen und steuern

Starte direkt mit *„Alexa, frag mein zuhause …“* oder öffne eine Sitzung mit *„Alexa, öffne mein zuhause“*:

- **Einzelne Geräte & Attribute:**
  - *„Alexa, frag mein zuhause, wie ist der Status von Haustür?“*
  - *„Alexa, frag mein zuhause, wie warm ist es im Wohnzimmer?“*
  - *„Alexa, frag mein zuhause, wie hoch ist die Luftfeuchtigkeit im Bad?“*
- **Raum- & Bereichsübersichten:**
  - *„Alexa, frag mein zuhause, welche Lichter sind an?“*
  - *„Alexa, frag mein zuhause, welche Fenster sind offen?“*
  - *„Alexa, frag mein zuhause, welche Türen sind offen?“*
  - *„Alexa, frag mein zuhause, gib mir eine Übersicht über das Wohnzimmer.“*

---

## 3. Custom Skill: Automationen verwalten

- **Auslösen:**
  - *„Alexa, frag mein zuhause, starte die Automation Gute Nacht.“*
  - *„Alexa, frag mein zuhause, löse Kinoabend aus.“*
- **Aktivieren / Deaktivieren:**
  - *„Alexa, frag mein zuhause, schalte die Automation Bewässerung aus.“*
  - *„Alexa, frag mein zuhause, aktiviere die Automation Bewässerung.“*
- **Verlauf & Status abfragen:**
  - *„Alexa, frag mein zuhause, wann lief die Automation Gute Nacht zuletzt?“*
  - *„Alexa, frag mein zuhause, welche Automationen liefen zuletzt?“*
  - *„Alexa, frag mein zuhause, welche Automationen sind deaktiviert?“*

---

## 4. Custom Skill: Statistiken & Verbrauchsdaten abfragen

Nutzt Home Assistant **Long-Term Statistics** (mit automatischem Fallback auf die Recorder-History):

- **Energie, Solar, Wasser, Gas:**
  - *„Alexa, frag mein zuhause, wie hoch war mein Stromverbrauch heute?“*
  - *„Alexa, frag mein zuhause, wie hoch war mein Stromverbrauch gestern?“*
  - *„Alexa, frag mein zuhause, wie hoch war der Solarertrag letzte Woche?“*
  - *„Alexa, frag mein zuhause, wie hoch war der Stromverbrauch diesen Monat?“*
- **Durchschnitt, Minimum & Maximum:**
  - *„Alexa, frag mein zuhause, was war der Durchschnitt von Wohnzimmer Temperatur gestern?“*
  - *„Alexa, frag mein zuhause, was war das Maximum von Außentemperatur diese Woche?“*
  - *„Alexa, frag mein zuhause, was war das Minimum von Außentemperatur in den letzten 24 Stunden?“*
- **Häufigkeit / Zähler:**
  - *„Alexa, frag mein zuhause, wie oft wurde Bewegungsmelder Flur heute ausgelöst?“*

---

## 5. Geschützte Aktionen mit PIN-Dialog

Für geschützte Entitäten (`lock`, `alarm_control_panel` oder individuell konfigurierte Entitäten/Automationen):

1. *„Alexa, frag mein zuhause, schließe die Haustür auf.“*
2. Alexa: *„Diese Aktion ist geschützt. Bitte nenne mir deine PIN.“*
3. *„1 2 3 4“* (oder *„Meine PIN ist 1234“*)
4. Alexa bestätigt und führt den Dienst erst nach erfolgreicher Prüfung aus.

---

## 6. Home Assistant Assist (Freie Fragen & KI-Agenten)

Alle Anfragen mit dem Schlüsselwort **Assist / Assistent** werden direkt an `conversation.process` übergeben (inkl. mehrstufigem Gesprächskontext):

- *„Alexa, frag mein zuhause, frag Assist ob alle Fenster im Obergeschoss zu sind.“*
- *„Alexa, frag mein zuhause, frag den Assistenten wie viele Stunden das Bürolicht heute an war.“*
- *„Alexa, frag mein zuhause, sag dem Assistenten er soll in 10 Minuten die Kaffeemaschine ausschalten.“*
