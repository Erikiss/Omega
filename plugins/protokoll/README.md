# Omega-Plugin `protokoll`

Hält fest, wofür ein [Omega](https://github.com/singnet/Omega)-Agent Tokens verbraucht. Jeder LLM-Aufruf – ein Zyklus
der Agentenschleife – wird eine Zeile in einer Tagesdatei: Zeit, Auslöser, Modell, Tokens, geschätzte Kosten und die
Werkzeug-Aufrufe der Antwort. Mit dem Werkzeug `notiz` schreibt der Agent dazu, was er herausgefunden hat und was er
deshalb tut.

Die Dateien liegen unter `<memoryDirectory>/protokoll/JJJJ-MM-TT.jsonl`, im Container also in
`/PeTTa/repos/Omega/memory/protokoll/` und damit im Gedächtnis-Volume. Sie überstehen einen neuen Container und ein
neues Image – anders als `docker logs`. Ein Gedächtnis-Export (`/memory-export`) enthält sie nicht.

## Eine Zeile

```json
{"v":1,"ts":"2026-12-10 11:05:15","iteration":8,"trigger":"human","cause":"human","episode":"2026-12-10 11:05:15",
 "provider":"Anthropic","model":"claude-opus-4-8","input_tokens":12340,"output_tokens":85,"cost_usd":0.063825,
 "seconds":3.41,"system_chars":33120,"feedback_chars":23,
 "calls":[{"name":"notiz"},{"name":"send","args":{"content":"Dienstags um 19 Uhr."}}],
 "finish":"tool_calls","message":"[123] [45] Wann ist das nächste Training?",
 "note":"Die Auskunft nennt Dienstag 19 Uhr; ich antworte damit."}
```

| Feld | Bedeutung |
|---|---|
| `ts` | Beginn des Aufrufs, Ortszeit des Containers (dieselbe Uhr wie `history.metta`) |
| `iteration` | Nummer der Schleifenrunde seit dem Start des Agenten |
| `trigger` | `human` Nachricht eines Menschen · `wake` Weckruf nach Leerlauf · `start` erster Zyklus nach dem Start · `auto` Folgezyklus |
| `cause`, `episode` | Auslöser und Startzeit der Episode, zu der der Zyklus gehört (siehe unten) |
| `provider`, `model` | LLM-Provider laut Omega, Modell laut Verbrauchszeile |
| `input_tokens`, `output_tokens` | wie vom Provider gemeldet; dazu `cached_tokens` und `reasoning_tokens`, wenn er sie nennt |
| `cost_usd` | Schätzung: Tokens mal Listenpreis; `null` ohne Preis oder ohne Token-Zahl |
| `seconds` | Dauer des Aufrufs |
| `system_chars` | Länge des Systemprompts samt Verlaufsfenster |
| `feedback_chars` | Länge der Werkzeug-Rückgaben aus dem Zyklus davor, die dieser Aufruf mitliest |
| `calls` | Werkzeug-Aufrufe der Antwort; Argumente auf `protokollZeichen` Zeichen gekürzt |
| `message` | Anfang der Nachricht, nur bei `trigger: human` |
| `note` | Text der `notiz` aus diesem Zyklus |
| `error`, `limit` | Fehlermeldung des Aufrufs; `limit: true`, wenn die Antwort an der Ausgabegrenze abbrach |

## Auslöser und Episoden

Omega ruft das Modell nach jeder Nachricht `maxNewInputLoops`-mal hintereinander auf (Standard 50), nach jedem Start
ebenso, und im Leerlauf alle `wakeupInterval` Sekunden einmal (Standard 600). Das Protokoll fasst das zu Episoden
zusammen: Eine Episode beginnt mit einer Nachricht, einem Weckruf oder dem Start und reicht bis zum nächsten solchen
Auslöser. Damit lässt sich ablesen, was eine einzelne Nachricht gekostet hat und was der Leerlauf.

Woran das Plugin die Auslöser erkennt:

- **Nachricht:** Die letzte Nutzernachricht der Anfrage trägt nicht den Marker `NO NEW USER INPUT` der Schleife.
- **Weckruf:** Seit dem letzten Aufruf ist mindestens eine Schleifenrunde ohne LLM-Aufruf vergangen. Das zählt der
  Herzschlag der Schleife mit.
- **Start:** der erste Aufruf des Prozesses, wenn er keine Nachricht trägt.

## Notizen

Mit `protokollNotizen: an` bekommt der Agent das Werkzeug `notiz` und eine Regel im Prompt: einmal vor einer Antwort
an einen Menschen und einmal am Ende einer eigenen Arbeit über mehrere Zyklen in ein bis vier Sätzen festhalten, was
er herausgefunden hat und was er deshalb tut. Jede Notiz steht wie jeder Werkzeug-Aufruf auch in `history.metta`.

Eine Notiz ist ein Arbeitsvermerk des Modells, kein Mitschnitt seines Denkens. Den gibt es auf Omegas Weg zu Claude
nicht:

- Omega erzwingt in jedem Zyklus einen Werkzeug-Aufruf (`tool_choice: required`). Dann beginnt die Antwort mit dem
  Aufruf und enthält keinen Thinking-Block.
- Omega spricht Claude über die OpenAI-kompatible Schnittstelle an. Sie gibt Thinking nie zurück, und
  `reasoningMode` kommt dort nicht an (`reasoning_effort` wird ignoriert).

Für eine Zusammenfassung des Denkens bräuchte es einen Provider auf der nativen Messages-API mit
`thinking: {"type": "adaptive", "display": "summarized"}` und `tool_choice: auto`. Die Zusammenfassungen ließen sich
dann in dasselbe Protokoll schreiben. Quellen:
[Thinking](https://platform.claude.com/docs/en/build-with-claude/thinking),
[OpenAI SDK compatibility](https://platform.claude.com/docs/en/cli-sdks-libraries/libraries/openai-sdk).

## Auswerten

Im Chat: Das Werkzeug `protokoll-bericht` fasst einen Tag zusammen (`heute`, `gestern` oder `2026-12-10`), also
etwa „Wofür hast du gestern Tokens gebraucht?“.

Im Container, ohne den Agenten zu fragen. `omega` ist der Name des Containers; der Vereins-Bot aus
`scripts/tsc-server-einrichten.sh` heißt `omega-verein`:

```bash
sudo docker exec omega python3 /PeTTa/repos/Omega/plugins/protokoll/protokoll.py tage
sudo docker exec omega python3 /PeTTa/repos/Omega/plugins/protokoll/protokoll.py bericht gestern --details
```

`tage` gibt je Tag eine Zeile mit Zyklen, Nachrichten, Tokens und Kosten aus. `bericht` sieht so aus:

```text
Protokoll 2026-12-09: 512 Zyklen, 6.297.600 Eingabe-Tokens, im Schnitt 12.300 je Zyklus, 43.520 Ausgabe-Tokens, rund 32,58 $.
Nach Auslöser:
- Nachrichten: 7 Episoden, 350 Zyklen, 22,41 $
- Weckrufe im Leerlauf: 143 Episoden, 143 Zyklen, 9,06 $
- Start des Agenten: 1 Episode, 19 Zyklen, 1,11 $
Teuerste Episoden:
- 14:02:11 Nachricht: 50 Zyklen, 655.300 Tokens, 3,37 $
  Nachricht: [123] [45] Fasse die neuen Paper zusammen
  Notiz 14:03: Drei Paper passen zum Profil; ich sende sie mit Begründung.
Werkzeuge: pin 210, query 140, nop 96, send 23, websearch 12
Kosten sind Schätzungen aus Tokens mal Listenpreis.
```

Die Zeilen „Nachricht:“ und „Notiz“ erscheinen nur mit `--details` bzw. `protokollDetails: an`. Die Zahlen im Beispiel
sind erfunden.

Roh, zum Beispiel die zehn größten Anfragen eines Tages:

```bash
sudo docker exec omega cat /PeTTa/repos/Omega/memory/protokoll/2026-12-09.jsonl \
  | jq -c '[.ts, .trigger, .input_tokens, .feedback_chars, [.calls[].name]]' | sort -t, -k3 -n -r | head
```

## Einstellungen

In `config/config.yaml` des Images oder beim Start mit `docker run` als `name=wert` hinter dem Image-Namen.

| Einstellung | Standard | Wirkung |
|---|---|---|
| `protokollNotizen` | `an` | Werkzeug `notiz` und die Regel dazu im Prompt; `aus` schreibt nur Zahlen und Aufrufe mit |
| `protokollBericht` | `an` | Werkzeug `protokoll-bericht` für die Tagesauswertung im Chat |
| `protokollDetails` | `aus` | `an`: `protokoll-bericht` zeigt auch Nachrichtenanfänge und Notizen |
| `protokollZeichen` | `300` | so viele Zeichen je Nachricht und je Werkzeug-Argument werden gespeichert; `0` = keine Texte (Notizen bleiben) |
| `protokollTage` | `90` | ältere Tagesdateien werden gelöscht; `0` = nie |
| `protokollPreise` | leer | eigene Preise `modell=eingabe/ausgabe, …` in US-Dollar je Million Tokens |

`protokollDetails` bleibt aus, sobald der Agent in einer Gruppe ist: Sonst kann jedes Mitglied über den Bericht
Nachrichtenanfänge aus anderen Chats lesen. Die Kommandozeile mit `--details` erreicht nur, wer auf den Server kommt.
Für einen Bot, der nur Zahlen festhalten soll: `protokollZeichen: 0` und `protokollNotizen: aus`.

## Was das Plugin selbst kostet

Das Mitschreiben kostet nichts: Es liest nur mit. Die Regel im Prompt und die beiden Werkzeug-Beschreibungen sind
zusammen rund 1.000 Zeichen und gehen mit jedem Zyklus an das Modell, also grob 250 bis 400 Eingabe-Tokens mehr je
Zyklus. Dazu kommen die Ausgabe-Tokens der Notizen. Mit `protokollNotizen: aus` und `protokollBericht: aus` ändert sich
an der Anfrage nichts; ausgewertet wird dann nur über die Kommandozeile.

## Kostenschätzung im Protokoll

`cost_usd` ist eine Schätzung: Eingabe- und Ausgabe-Tokens mal Listenpreis. Die Preise der Claude-Modelle stehen in
`protokoll.py` (`PREISE`, Stand 10.12.2026, Quelle:
[Pricing](https://platform.claude.com/docs/en/about-claude/pricing)). Cache-, Batch- und Fast-Mode-Tarife sind nicht
berücksichtigt. Für andere Modelle oder nach einer Preisänderung: `protokollPreise`, zum Beispiel
`protokollPreise: "claude-opus-4-8=5/25, z-ai/glm-5.2=0.6/2.2"`. Maßgeblich bleibt die Abrechnung des Anbieters.

Die Token-Zahlen liest das Plugin aus der Logzeile `[LLM_USAGE]` des Providers. Sie fehlen (`null`), wenn ein Provider
keine solche Zeile schreibt oder eine eigene Logging-Konfiguration `INFO` für `lib_llm_ext` abschaltet.

## Einbau

In diesem Fork erledigt: Eintrag in `config/plugins-custom.yaml`, Einstellungen in `config/config.yaml`. Das Plugin
braucht nur die Standardbibliothek. Es muss im Image liegen, also nach dem Zusammenführen das Image neu bauen und den
Container neu starten; für den Vereins-Bot erledigt das `sudo bash scripts/tsc-server-einrichten.sh`.

Im Log steht beim Start `Protokoll: schreibt nach … ; Provider: …` und `Plugin protokoll is loaded`. Schlägt das
Mitschreiben fehl, etwa weil der Ordner nicht beschreibbar ist, steht einmal `Mitschreiben fehlgeschlagen` im Log und
der Agent läuft ohne Protokoll weiter.

## Tests

```bash
pytest tests/test_protokoll.py                                # Python-Hälfte
PETTA_PATH=/PeTTa sh tests/mettatest.sh                       # MeTTa-Hälfte: tests/src_protokoll*.metta
```
