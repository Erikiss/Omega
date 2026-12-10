# Omega-Plugin `tsc_synchron`

Verbindet einen [Omega](https://github.com/singnet/Omega)-Agenten (Telegram, Claude über die Anthropic-API) mit der
Vereinswebsite. Der Datenfluss geht in beide Richtungen:

| Richtung | Was passiert |
|---|---|
| Website → Agent | Werkzeug `vereins-auskunft`: liest `https://www.tsc-synchron.de/agent/verein.json` (jeden Morgen neu gebaut) – Trainingszeiten, Termine, Kalender-Links, Angebote, Ort, Kontakt, Tanzsport-Puls, Turnierergebnisse. Bei Terminen bietet der Bot immer „In den Kalender“ (einzelner Termin als .ics, für Android ein kurzer Google-Kalender-Link) und das Kalender-Abo an; mit `thema kalender` gibt er die Anleitung für iPhone, Android/Google und Outlook. Die Fakten kommen zusätzlich als MeTTa-Ausdrücke zurück, z. B. `(termin "2027-01-22" "party" "Tanzparty" "in Klärung")`. |
| Agent → Mitglieder | Der Herzschlag prüft höchstens einmal pro Stunde, ob es einen neuen Tanzsport-Puls gibt, und schickt ihn ab 7 Uhr einmal in die Vereinsgruppe. In derselben Runde meldet er neue, geänderte und abgesagte Termine einmal in die Gruppe, mit Link „In den Kalender“ und dem Kalender-Abo. Beim ersten Start merkt er sich nur die vorhandenen Termine. |
| Mitglieder → Agent | Fragen in der Vereinsgruppe beantwortet der Agent mit `vereins-auskunft`. Was nicht dort steht, beantwortet er nicht und verweist an den Vorstand. |
| Vorstand → Website | Optional (`tscWebsitePr: an`): „Training am 11.12. fällt aus“ – der Agent reicht die Änderung an `src/data/termine.json` als **Pull Request** ein; ein Workflow prüft ihn, führt ihn zusammen und baut die Live-Website neu (nach etwa fünf Minuten online). Abschnitt „Website-Änderungen per Pull Request“. |

Mit dem Plugin kommen Regeln in den Prompt. Der Agent erfindet nichts, speichert keine persönlichen Daten, nennt
keine Namen von Kindern und gibt sich auf Nachfrage als KI zu erkennen. Anmeldungen, Beiträge und Persönliches
verweist er an den Vorstand.

## Sicherheit: Vereinsmodus (Standard: an)

In einer Telegram-Gruppe kann jedes Mitglied dem Agenten schreiben – auch Texte, die ihn zu etwas anderem bringen
sollen. Omega gibt dem Agenten von Haus aus `shell`, `read-file` und `write-file`. Im Vereinsmodus entfernt das Plugin
diese drei Werkzeuge. Ausschalten (`tscVereinsmodus: aus`) nur für einen Agenten, mit dem allein Sie schreiben.

**Empfehlung:** eine eigene Omega-Instanz mit eigenem Telegram-Bot für den Verein (z. B. `@TSCSynchronBot`), nicht
Ihr persönlicher Agent. Dessen Gedächtnis (Verlauf, Erinnerungen) gehört sonst mit in die Vereinsgruppe.

## Einbau in Omega

1. In diesem Fork bereits erledigt (Zweig `tsc-synchron`): Plugin, Gateway-Patch, `config/plugins-custom.yaml` und Einträge in `config/config.yaml`. Die Tests liegen im Website-Repo unter `agent/omega/tsc_synchron/`.
   Der Pfad ist fest, weil die MeTTa-Datei ihre Python-Hälfte über `library Omega ./plugins/tsc_synchron/…` lädt.
2. Datei `config/plugins-custom.yaml` anlegen:
   ```yaml
   - name: tsc_synchron
     loader: metta
     location: "{REPO}/plugins/tsc_synchron"
   ```
3. In `config/config.yaml`:
   ```yaml
   customPluginsConfigPath: "repos/Omega/config/plugins-custom.yaml"   # Docker: /PeTTa/repos/Omega/config/plugins-custom.yaml
   commchannel: telegram
   provider: Anthropic
   tscPulsChat: ""          # nach Schritt 5 die Gruppen-ID eintragen, z. B. "-1001234567890"
   tscVereinsmodus: "an"
   # tscVereinUrl: "https://erikiss.github.io/tsc-synchron-vorschau/agent/verein.json"   # zum Testen mit der Vorschau
   ```
   Statt in der Datei geht jede Einstellung auch als Umgebungsvariable `OMEGA_tscPulsChat=…`.
4. Abhängigkeiten: nur `requests` (steht in `requirements.txt`). Bei Docker das Image mit dem Plugin neu bauen –
   ein nachträglich eingehängtes Plugin bekommt keine Pakete installiert.
5. Telegram: eine Vereinsgruppe anlegen, den Bot hinzufügen und als Besitzer in der Gruppe `/bind` senden. Die
   Gruppen-ID (beginnt mit `-100`) steht dann im Omega-Log. Sie kommt in `tscPulsChat`. Der Puls geht nur an Gruppen,
   die mit `/bind` freigegeben sind – Omegas Telegram-Kanal lehnt alles andere ab.

Im Log steht beim Start `Vereinsmodus: shell, read-file und write-file entfernt` und `Add skill: … vereins-auskunft`.
Wenn ein Puls rausgeht: `Tanzsport-Puls in die Vereinsgruppe gesendet`. Den zuletzt gesendeten Stand merkt sich das
Plugin in `memory/tsc_synchron/zustand.json` (dazu einen Fingerabdruck der gemeldeten Termine); Löschen der Datei schickt
den heutigen Puls noch einmal, Termine werden danach erst wieder gemerkt und nicht erneut gemeldet.

## Website-Änderungen per Pull Request (optional)

Der Vorstand schreibt dem Bot (Direktnachricht oder Gruppe), z. B.:

> Training am 11.12. fällt aus wegen der Weihnachtsfeier

Der Agent ruft `website-termin-absagen` auf, das Plugin legt auf GitHub einen Zweig `bot/termin-…` an, ändert dort
`src/data/termine.json` und öffnet einen Pull Request gegen `main`. Im Chat antwortet der Bot mit dem Link.

**Automatik (Standard):** Der Workflow „Bot-Vorschläge automatisch übernehmen“
(`.github/workflows/bot-automatik.yml`) prüft den Pull Request, führt ihn zusammen, löscht den Zweig und startet den
Neubau der Live-Website. Nach etwa fünf Minuten ist die Änderung online. Er führt nur zusammen, wenn alles stimmt:

- Zweig `bot/termin-…` im selben Repo, geöffnet vom Repo-Besitzer (mit dessen Schlüssel arbeitet der Bot),
- geändert ist nur `src/data/termine.json`,
- genau ein Termin neu oder geändert, nichts gelöscht, ID/Datum/Art/Pause unverändert, nichts in der Vergangenheit,
  übrige Datei unverändert (`scripts/pruefe-bot-aenderung.mjs`), Datei gültig (`scripts/pruefe-daten.mjs`),
- Entwurfs- und Live-Fassung lassen sich bauen.

Alle Prüfskripte stammen von `main`; aus dem Vorschlag wird nur die Termindatei übernommen. Schlägt etwas an, bleibt
der Pull Request offen, bekommt einen Kommentar, und ein Mensch entscheidet. Einen Fehler korrigiert der Vorstand
mit einer weiteren Nachricht („Training am 11.12. findet doch statt“ → Status wieder bestätigt).

**Ohne Automatik:** In GitHub unter Settings → Secrets and variables → Actions → Variables die Variable
`BOT_AUTOMATIK` = `aus` anlegen und im Plugin `tscAutomatik: "aus"` setzen. Dann führt ein Mensch zusammen, und der
tägliche Neubau stellt die Änderung am nächsten Morgen online.

| Skill | Was er vorschlägt |
|---|---|
| `website-termin-absagen (datum art grund)` | Termin auf „abgesagt“, Grund als Hinweis. Steht am Tag kein Training in den Daten (normales Wochentraining), legt er einen abgesagten Trainingseintrag an, damit die Absage auf der Terminseite und im Kalender-Abo erscheint. |
| `website-termin-neu (datum art titel uhrzeit ort hinweis)` | Neuen Termin (Status „bestätigt“). Ohne Ort nimmt er den üblichen Ort dieser Art. „19-22 Uhr“ wird zu `19–22 Uhr` mit Beginn/Ende für den Kalender. |
| `website-termin-aendern (datum art feld wert)` | Ein Feld ändern: `titel`, `uhrzeit`, `ort`, `hinweis`, `eintritt` oder `status` (bestätigt / in Klärung / abgesagt). |

Datum als `TT.MM.JJJJ`, `TT.MM.` (nächstes kommendes) oder `JJJJ-MM-TT`; nichts in der Vergangenheit, nichts weiter als
400 Tage voraus. Texte ohne Links, E-Mail-Adressen und HTML. Höchstens 10 Vorschläge pro Tag; liegt zum selben Termin
schon ein offener Vorschlag, verweist der Bot darauf statt einen zweiten zu öffnen.

**Wer darf?** Nur Telegram-Benutzer in `tscRedaktion` (IDs durch Komma getrennt); leer = nur der Bot-Besitzer. Das
Plugin liest den Absender selbst aus dem Telegram-Kanal (das Sprachmodell kann ihn nicht vorgeben) und nimmt nur
Aufträge aus den letzten 15 Minuten an. Ihre Telegram-ID zeigt z. B. der Bot `@userinfobot`. Restrisiko mit
Automatik: Schreibt direkt nach dem Vorstand ein Mitglied „sag das Training ab“, könnte der Agent das noch dem
Vorstand zuordnen – die Absage wäre dann wenige Minuten später online. Der Schaden ist begrenzt (ein Termin, jederzeit
umkehrbar, jede Änderung als Pull Request nachvollziehbar). Wer das nicht will: Bot nur per Direktnachricht des
Vorstands nutzen oder Automatik aus.

### Einrichtung

1. **Zugangsschlüssel** (GitHub → Settings → Developer settings → Fine-grained tokens): nur Repo
   `Erikiss/Interface-TSC-Synchron`, Rechte *Contents: Read and write* und *Pull requests: Read and write*, Ablauf
   z. B. 1 Jahr. Nie in den Chat oder in eine Datei im Repo schreiben.
2. **`main` schützen** (Repo → Settings → Rules → Rulesets → New branch ruleset): Ziel `main`, „Require a pull
   request before merging“ und „Block force pushes“, **keine** Ausnahmen (Bypass list leer). Dann kann auch der
   Schlüssel des Bots nichts direkt auf `main` schreiben. Ihre eigenen Änderungen gehen dann ebenfalls über Pull
   Requests. Keine „Required approvals“ und keine Pflicht-Statusprüfungen eintragen, sonst kann die Automatik nicht
   zusammenführen (sie prüft selbst). Unter Settings → General → Pull Requests muss „Allow squash merging“ an sein.
3. **Omega (Docker):** in Ihrem Omega-Fork `git apply plugins/tsc_synchron/omega-github-gateway.patch`. Der Patch
   ergänzt im nginx-Gateway einen Weg `/github/`, der den Schlüssel einsetzt – der Agentenprozess bekommt ihn nie zu
   sehen, wie bei `ANTHROPIC_API_KEY`. Freigegeben sind nur die sechs Aufrufe, die das Plugin braucht, und nur dieses
   Repo; Zusammenführen, Löschen und andere Repos lehnt der Gateway ab. Starten mit
   `TSC_GITHUB_TOKEN=… ./scripts/omega start …` (der Patch reicht die Variable an den Container weiter).
   Ohne Docker: `TSC_GITHUB_TOKEN` in der Umgebung von Omega setzen.
4. In `config/config.yaml`:
   ```yaml
   tscWebsitePr: "an"
   tscRedaktion: "123456789, 987654321"   # Telegram-IDs des Vorstands; leer = nur der Bot-Besitzer
   tscAutomatik: "an"                      # aus = ein Mensch führt zusammen (dann auch BOT_AUTOMATIK=aus)
   # tscGithubRepo: "Erikiss/Interface-TSC-Synchron"
   # tscGithubBasis: "main"
   ```
   Wer `tscGithubRepo` ändert, muss den Pfad auch im Gateway (Patch) anpassen.

Im Log erscheint `Website-Vorschläge per Pull Request eingeschaltet`. Probe: zuerst mit `BOT_AUTOMATIK=aus` dem Bot privat
schreiben „Training am <nächster Freitag> fällt aus, nur Test“ – der Pull Request kommt, danach schließen. Dann die
Variable löschen (Automatik an) und einen echten Termin ändern.

## Tests

```sh
cd agent/omega/tsc_synchron
python3 -m pytest -q                                                  # Beispieldaten
TSC_VEREIN_JSON=../../../dist/agent/verein.json python3 -m pytest -q  # mit einem frischen Website-Build
```

Die Python-Hälfte ist getestet (39 Tests, darunter: was der Bot erzeugt, besteht den Wächter der Automatik; GitHub und Telegram nachgebildet, kein Netz). Der Gateway-Patch ist mit
einem echten nginx gegen einen Testserver geprüft. Die MeTTa-Hälfte folgt den Mustern der mitgelieferten Omega-Plugins
`workflow` und `openclaw`, ist aber noch nicht in einem laufenden Omega geprüft – beim ersten Start das Log ansehen.

## Datenschutz

Das Plugin liest nur öffentliche Daten der Website und speichert nur das Datum des zuletzt gesendeten Pulses.
Bei Website-Vorschlägen steht der Wortlaut der Anfrage (ohne Absendernamen) im Pull Request im privaten Repo.
Was Mitglieder in der Gruppe schreiben, verarbeitet Omega mit Claude (Anthropic). Das gehört vor dem Start in die
Datenschutzhinweise der Gruppe bzw. des Vereins, und der Vorstand sollte zustimmen.
