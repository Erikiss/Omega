# Token-Slot-Suchprogramme: Python-Baseline und Omega/MeTTa vergleichen

Dieses Experiment prüft **denselben begrenzten Satz extrahierter Python-Codefragmente mit zwei Auswertungen**: dem vorhandenen AST-Detektor und nativen MeTTa-Regeln mit den Rollen *Discoverer* und *Critic*. Gesucht werden Programme, die Kandidaten konstruieren, an einem Modell bewerten und anhand einer Zielgröße verändern oder auswählen.

Der Vergleich betrifft den **Suchprogramm-Teil** des Token-Slot-Experiments. Er implementiert weder den gesamten ursprünglichen Textmotiv-Scanner neu noch eine unabhängige Suche durch sämtliche Zeichenfolgen. Ein gefundenes Suchprogramm muss außerdem nicht kurze Tokenfolgen optimieren: Es kann beispielsweise längere Prompts durchsuchen. Es wird kein aus den Protokollen extrahierter Code ausgeführt.

## Was hier „Omega“ bedeutet

Omega besitzt einen MeTTa-basierten Agentenloop, einen konfigurierten LLM-Provider und erweiterbare Workflows. Es besteht nicht grundsätzlich aus genau zwei Agenten. NAL und PLN sind zwei symbolische Inferenzbibliotheken, keine zwei Agenten.

Für **dieses Experiment** sind zwei deterministische Rollen definiert:

| Rolle/Komponente | Aufgabe | Was sie nicht behauptet |
|---|---|---|
| Gemeinsames Python-Frontend | Liest Sitzungen, extrahiert begrenzte Codefragmente und erzeugt AST-Ereignisse samt Herkunft. | Vollständige Programmanalyse aller Sprachen oder beliebiger verteilter Agentenabläufe. |
| Python-Baseline | Bewertet verbundene Suchstrukturen mit der vorhandenen Detektorheuristik. Der starke Treffer hat Score `0.93`. | `0.93` ist keine Wahrscheinlichkeit und keine gemessene Genauigkeit. |
| MeTTa-Discoverer | Verbindet Kandidat, Modellaufruf und Bewertung innerhalb desselben Falls und derselben Quelle/Schleife. Der Kandidat kann vor der Schleife angelegt sein. | Dass bloße Erwähnungen von „prompt“, „model“ und „score“ bereits einen Suchprozess beweisen. |
| MeTTa-Critic | Verlangt zusätzlich Variation und Auswahl in derselben Schleife und prüft explizite Gegenbelege. | Dass fehlende Belege das Nichtvorhandensein einer Suche beweisen. |

Die Regeln unterstützen Gegenbelege zu Modellgewichten, Modellausgaben, Batchgrößen oder Trainingsbeispielen. **Der aktuelle AST-Adapter erzeugt diese Gegenbeleg-Fakten noch nicht automatisch.** Ihre Behandlung ist durch synthetische Fälle getestet; der Datensatzlauf prüft vor allem die verbundenen Ereignisse und ihre Zuordnung zu Quellen und Schleifen. MeTTa führt die Verknüpfungs- und Prüfregeln tatsächlich aus; ein fehlender Interpreter wird nicht durch eine Python-Nachbildung ersetzt. Die Rohdatenverarbeitung bleibt bewusst in Python.

Der Vergleichsrunner startet keine zwei LLMs und benötigt keine kostenpflichtige Modell-API. Das optionale Omega-Workflow `token-slot-audit` dient dazu, bereits berechnete Fälle und ihre Belegketten in einer laufenden Omega-Instanz zu betrachten. Deren normaler Chat-Provider ist eine gesonderte Konfiguration; ein `HF_TOKEN` ersetzt keinen LLM-API-Schlüssel.

## Die Belegkette verstehen

```mermaid
flowchart TD
  A["Begrenzte Codefragmente"] --> B["Gemeinsame AST-Ereignisse"]
  B --> C["Python-Baseline"]
  B --> D["MeTTa: Discoverer → Critic"]
  C --> E["Vergleich und private Herkunftsbelege"]
  D --> E
```

Die Regeln in [`rules.metta`](../../experiments/token_slots/rules.metta) arbeiten mit Fall-, Quellen-, Schleifen- und Belegkennungen. Sie dürfen die Bewertung aus einer anderen Quelle oder die Auswahl aus einer anderen Schleife nicht zu einer scheinbar vollständigen Kette zusammensetzen. Rohtext aus Protokollen wird nicht als ausführbare MeTTa-Regel importiert.

Das Ergebnis pro Fall lautet:

| Status | Bedeutung |
|---|---|
| `linked` | Mindestens eine Kette erfüllt die dokumentierten statischen Regeln einschließlich Critic-Prüfung. |
| `unresolved` | Keine akzeptierte Belegkette wurde nachgewiesen; Gründe können fehlende Ereignisse oder Gegenbelege sein. |
| `unknown-case` | Die angefragte Fallkennung ist im Faktenbestand nicht vorhanden. |
| `partial-evidence` | Der Adapter musste Belege abschneiden. Der Fall wird nicht als vollständiger Fall zwischen den beiden Auswertungen verglichen. |

Einzelne Critic-Prüfungen unterscheiden zusätzlich fehlende Variation/Auswahl und `rejected` mit Gegenbelegen. Diese Kategorien sind Regelresultate, keine kalibrierten Wahrscheinlichkeiten. Auch ein `linked`-Fall beweist weder erfolgreiche Ausführung noch einen wirksamen Token-Slot oder einen internen Schaltkreismechanismus.

## Direkt in Colab starten

[Omega_Token_Slots_Colab.ipynb in Colab öffnen](https://colab.research.google.com/github/Erikiss/Omega/blob/codex/token-slot-omega-comparison/notebooks/Omega_Token_Slots_Colab.ipynb).

Das Notebook enthält eine ausführbare Zelle und verwendet das bereits in **Colab → Secrets** hinterlegte `HF_TOKEN`. Für dieses neue Notebook muss dessen **Notebook-Zugriff** aktiviert sein. Die Zelle lädt den Omega-Experiment-Branch, baut die native MeTTa-Laufzeit und untersucht mit **full / limit=0 alle 20.000 Sitzungen**. Eine CPU-Laufzeit genügt; eine kostenpflichtige LLM-API wird nicht verwendet.

Bei verweigertem Secret-Zugriff stoppt die Zelle mit einer konkreten Meldung. Colab-Secrets werden nicht automatisch an GitHub Actions weitergegeben. Der Token wird ausschließlich im Notebook-Prozess gelesen und anschließend ausdrücklich an den Download-Prozess übergeben. Er gehört nicht in eine Codezelle oder eine Chatnachricht.

Das Notebook zeigt die aggregierte Zusammenfassung an und stellt ein Ergebnisarchiv zum Herunterladen bereit. Standardmäßig enthält es auch strukturierte private Fall- und Herkunftsbelege und bleibt beim Nutzer; heruntergeladene Rohdatensätze werden nicht eingepackt. Für ein Archiv ausschließlich mit aggregierten Angaben lässt sich `INCLUDE_PRIVATE_EVIDENCE = False` setzen. Ein erfolgreicher unbegrenzter `full`-Lauf muss exakt 20.000 Sitzungen gezählt haben, sonst bricht der Runner ab.

## Alternativ in GitHub Actions starten

Der Workflow [`token-slot-comparison.yml`](../../.github/workflows/token-slot-comparison.yml) startet auf dem eigenen Experiment-Branch `codex/token-slot-omega-comparison` nach einem Push automatisch mit **full / limit=0**. So wird der ausdrücklich gewünschte vollständige Datensatz verarbeitet. Weitere Läufe lassen sich manuell starten, sobald GitHub den Workflow für manuelle Starts anbietet. Pull-Request-Ereignisse laden keine Datensätze und erhalten keine Dataset-Secrets.

1. Im Repository unter **Settings → Secrets and variables → Actions** muss `HF_TOKEN` hinterlegt sein. Für `full` muss das zugehörige Hugging-Face-Konto Zugang zu `publicai-dev/Trajector-SWE-20K` haben. Ein Secret in Colab oder Codespaces genügt für Actions nicht. Ein reines Actions-Environment-Secret benötigt zusätzlich eine passende `environment`-Bindung im Job; der vorliegende Job verwendet Repository-Secrets.
2. Den automatisch gestarteten Branch-Lauf unter **Actions → Token-slot comparison (native MeTTa)** verfolgen. Falls Actions in einem neuen Fork noch deaktiviert ist, muss der Repository-Inhaber es zuerst aktivieren. Für spätere manuelle Läufe **Run workflow** verwenden, sobald GitHub den Workflow dafür anbietet; ein Draft-PR allein ist kein manueller Start.
3. `mode=full` lädt die **18.000 zugangsbeschränkten und 2.000 öffentlichen Sitzungen**. `mode=sample` lädt nur die öffentliche 2.000er-Stichprobe und benötigt im Workflow kein Secret.
4. `limit=0` untersucht alle Sitzungen der ausgewählten Veröffentlichung. Ein positiver Wert begrenzt den Scan, nicht notwendigerweise den Download. Das Codefenster pro Textblock beträgt `min(60000, 2 × budget)` Zeichen: Beim Standard `budget=16384` sind das **32.768 Zeichen**. Bei längeren Blöcken werden Anfang und Ende untersucht; die Mitte bleibt ausgespart.
5. Nach erfolgreichem Lauf enthält das Artefakt `token-slot-comparison-<run_id>` ausschließlich `comparison_summary.json`.

Vor dem Datenscan führt der Workflow synthetische Python-Tests und echte MeTTa-Belegtests aus. Er baut SWI-Prolog **10.0.2** aus einer SHA-256-geprüften Quelldatei und verwendet PeTTa **v1.0.4**, Commit `7037f4c2ad378c52fc328004fe216d5118b674f0`. PeTTas optionaler MORK/FAISS-Build ist dafür nicht erforderlich. Der ausgewählte Omega-Checkout wird verwendet; der Runner lädt nicht stattdessen unbemerkt das Upstream-Repository.

Der Token steht nur dem Scan-Schritt zur Verfügung. Bei fehlender Freigabe soll `full` fehlschlagen, statt auf die öffentliche Stichprobe auszuweichen. Native Belegausgaben, Rohdaten und Zugangsdaten gehören nicht in öffentliche Job-Logs.

**Ausführungsstand vom 7. Dezember 2026:** Nach dem Hinterlegen von `HF_TOKEN` als Repository-Secret wurde [Actions-Lauf 47716316403, Versuch 2](https://github.com/Erikiss/Omega/actions/runs/47716316403/attempts/2) mit `full / limit=0` erfolgreich abgeschlossen. **20.000 Sitzungen, 423 unterschiedliche prüfbare Codefälle, 0 vollständig verknüpfte Treffer in beiden Auswertungen**; der Discoverer nominierte 11 unaufgelöste Fälle. Native Installation, 26 Python-Tests und 17 MeTTa-Belegtests waren erfolgreich. [Vollständiger Ergebnisbericht](token-slot-full-run-2026-12-07.md) und [unveränderte Zusammenfassung](../../experiments/token_slots/results/full_20000_summary.json) sind gespeichert. Der Colab-Start bleibt für einen Lauf mit privatem Belegexport verfügbar.

## Bereits ausgeführter öffentlicher Pilot

Die öffentliche Stichprobe mit **2.000 Sitzungen** wurde lokal vollständig mit dem Vergleichsrunner untersucht. Dabei wurden **27 unterschiedliche prüfbare Codefälle** extrahiert:

| Auswertung | Ergebnis |
|---|---|
| Python-Baseline | 0 starke verbundene Suchstruktur-Treffer |
| Native MeTTa-Regeln | 0 `linked`, 27 `unresolved` |

Die aggregierten Laufdaten stehen in [`public_sample_summary.json`](../../experiments/token_slots/results/public_sample_summary.json). Python-Tests einschließlich nativer Integration und die synthetischen MeTTa-Belegtests wurden ebenfalls ausgeführt. Die positiven synthetischen Fälle prüfen, dass die Regeln vollständige Ketten akzeptieren; der öffentliche Datensatzbefund blieb trotzdem unaufgelöst.

Die Übereinstimmung bei diesen Fällen ist **kein Nachweis, dass im Datensatz keine Token-Slot-Suche stattfindet**. Beide Auswertungen teilen dieselben Extraktionsgrenzen. Der Pilot allein enthält den zugangsbeschränkten 18.000er-Teil nicht; der inzwischen abgeschlossene Vollrun umfasst beide Teile und ist oben verlinkt.

## Lokal ausführen

Voraussetzungen sind Python 3.10+, SWI-Prolog 10.0.2 mit Janus/PCRE und der oben festgehaltene PeTTa-Checkout. Die vollständigen reproduzierbaren Build-Schritte stehen im Actions-Workflow. Befehle ab dem Root dieses Omega-Repositories:

```bash
python3 -m venv .venv-token-slots
source .venv-token-slots/bin/activate
python -m pip install huggingface_hub==0.36.0 pyyaml==6.0.3

# PETTA_PATH zeigt auf den PeTTa-Checkout; swipl muss im PATH liegen.
export PETTA_PATH=/ABSOLUTER/PFAD/PeTTa

python -m unittest discover -s experiments/token_slots/tests -p 'test_*.py' -v
sh "$PETTA_PATH/run.sh" experiments/token_slots/tests/proof_cases.metta

python experiments/token_slots/token_slot_audit.py \
  --mode full --cache /PFAD/hf-cache --output /PFAD/audit-full \
  --petta "$PETTA_PATH" --limit 0 --budget 16384
```

Vor diesem Vollrun `HF_TOKEN` sicher als Umgebungsvariable bereitstellen. Den Token nicht in Befehle, Quellcode, Screenshots oder Ergebnisdateien schreiben. Nur für einen ausdrücklich gewünschten öffentlichen Testlauf `--mode sample` wählen.

Vorhandene lokale Shards können ohne erneuten Download untersucht werden:

```bash
python experiments/token_slots/token_slot_audit.py \
  --mode local --data /PFAD/ZU/SHARDS --output /PFAD/audit-local \
  --petta "$PETTA_PATH" --limit 0 --budget 16384
```

## Einen fertigen Fall in Omega erklären lassen

Für eine bereits konfigurierte Omega-Instanz vor deren Start `OMEGA_SLOT_AUDIT_DIR` auf ein fertiges lokales Ergebnisverzeichnis setzen. Der Pfad muss innerhalb der in Omega zugelassenen Dateisystembereiche liegen. Der Actions-Lauf allein stellt diese privaten Falldateien nicht dauerhaft bereit.

```bash
export OMEGA_SLOT_AUDIT_DIR=/ABSOLUTER/PFAD/audit-local
```

In Omega anschließend das Workflow `token-slot-audit` laden. Falls die Instanz beim Hinzufügen des Workflows bereits lief, zuerst die Workflow-Liste aktualisieren. Die zugehörigen Werkzeuge lauten:

```metta
(workflow-refresh-list)
(workflow-load-instructions "token-slot-audit")
(token-slot-audit-case "c_FALLKENNUNG_AUS_DEM_PRIVATEN_INDEX")
(workflow-unload-instructions)
```

Die Beispielkennung ist durch eine echte `c_<hex>`-Kennung aus `case_index.json` zu ersetzen. Der Zugriff liest eine gespeicherte Belegkette; er startet keinen neuen Scan und keine neue MeTTa-Auswertung. Der laufende Omega-Chat kann diese Belegkette mit seinem konfigurierten LLM erläutern. Das ist von dem deterministischen Vergleichsrunner zu unterscheiden.

## Ergebnisse und Vergleichsgrenzen

| Datei | Verwendung |
|---|---|
| `comparison_summary.json` | Aggregierte Vergleichsergebnisse und Laufmetadaten; einzige Datei im Actions-Artefakt. |
| `case_index.json` | Private Zuordnung von Fällen zu Quelloffsets und Belegkennungen. |
| `audit_facts.metta` | Private, erzeugte symbolische Fakten für die native Auswertung. |
| `prepared_cases_private.json`, `native_private.log` | Private Zwischenstände und Interpreterausgabe; nicht für das öffentliche Actions-Artefakt. |

Private Falldateien bleiben lokal beziehungsweise im temporären Runner-Dateisystem. Actions lädt sie nicht hoch und legt auch den HF-Cache nicht als wiederherstellbares Actions-Artefakt ab. Für die spätere Prüfung einzelner Fälle ist ein lokaler Lauf mit denselben Quellrevisionen erforderlich.

Die wichtigste Vergleichsfrage lautet: **Welche Entscheidungen unterscheiden sich, obwohl beide Seiten denselben begrenzten Fragmentbestand und dasselbe AST-Frontend erhalten?** Übereinstimmung zeigt zunächst nur ähnliche Regelentscheidungen. Abweichungen liefern Fälle zur Prüfung. Ohne unabhängige menschliche Annotation sind sie weder gemessene Precision/Recall noch ein Nachweis, dass eine Seite „intelligenter“ ist.

Die gemeinsam verwendete Extraktion begrenzt beide Seiten gleich: abgeschnittene Blöcke, dynamische Aufrufe, Aliase, verstreute Programme, andere Sprachen und ausgelagerte Suche können fehlen. Die MeTTa-Regeln können durch das Frontend verlorene Beziehungen nicht wiederherstellen. Dieser Vergleich enthält außerdem keinen neuen Verhaltens-Kausaltest und keinen Richtungseingriff wie im Paper.

## Weiterführende Dateien

- [Vergleichsrunner](../../experiments/token_slots/token_slot_audit.py)
- [Native Discoverer-/Critic-Regeln](../../experiments/token_slots/rules.metta)
- [Synthetische MeTTa-Belegfälle](../../experiments/token_slots/tests/proof_cases.metta)
- [Omega-Workflow-Format](../../plugins/workflow/README.md)
- [Omega-Plugin-API](../reference-plugin-api.md)
- [Token Tells, arXiv:2611.36832](https://arxiv.org/pdf/2611.36832)
