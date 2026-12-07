# Vollrun: Token-Slot-Suchprogramme in 20.000 Sitzungen

Am **7. Dezember 2026** hat der GitHub-Actions-Lauf **alle 20.000 Sitzungen** der gepinnten Trajector-Veröffentlichung verarbeitet: 18.000 zugangsbeschränkte und 2.000 öffentliche Sitzungen. Der HF-Zugang funktionierte. Es gab keinen Rückfall auf die öffentliche Stichprobe.

**Ergebnis:** 423 unterschiedliche Codefälle mit strukturellen Anhaltspunkten wurden geprüft. Keine vollständig verknüpfte Suchstruktur erfüllte die gewählten Akzeptanzregeln: **Python-Baseline 0, natives MeTTa 0**. Alle 423 Fälle bleiben `unresolved`. Dies ist kein Nachweis, dass in den Sitzungen keine Token-Slots oder Suchprogramme vorkommen.

## Nachprüfbare Laufdaten

- [GitHub-Actions-Lauf 47716316403, Versuch 2](https://github.com/Erikiss/Omega/actions/runs/47716316403/attempts/2): `completed / success`.
- Ausgeführter Omega-Commit: [`e967321627f6317b83b25bf7731b6ef1b96eaef9`](https://github.com/Erikiss/Omega/commit/e967321627f6317b83b25bf7731b6ef1b96eaef9).
- Unveränderte Ergebnisdatei: [`full_20000_summary.json`](../../experiments/token_slots/results/full_20000_summary.json).
- Eingaben: `mode=full`, `limit=0`, `budget=16384`; damit höchstens 32.768 Zeichen pro Textblock, bei längeren Blöcken Anfang und Ende.
- Native Laufzeit: SWI-Prolog 10.0.2 und PeTTa-Commit `7037f4c2ad378c52fc328004fe216d5118b674f0`.
- Der ausgeführte Commit bestand **26 Python-Tests und 17 native MeTTa-Belegtests**. Die später ergänzte Colab-Fassung hat eine zusätzliche Prüfung der erwarteten Sitzungszahl; hier wurde die Zahl 20.000 anhand des fertigen Artefakts zusätzlich kontrolliert.
- Scan und native Auswertung: **190,66 Sekunden**, ohne Installation und vorherigen Download.

| Quelle | Gepinnte Revision | Shards |
|---|---|---:|
| `publicai-dev/Trajector-SWE-20K` | `e60ff563ffe478f64bfbea5894aeb244ccfed57e` | 16 |
| `publicai-dev/Trajector-SWE-20K-sample` | `64625a28bf57a6ab0c93d3baee5e2fa5f0beab0a` | 4 |

Das heruntergeladene Actions-ZIP enthielt ausschließlich `comparison_summary.json`. Sein SHA-256 wurde gegen den von GitHub gemeldeten Digest geprüft:

```text
ZIP:  cc3a9c7bec5cf8b9261883a9201e414700130b78fdccf7d64fb943ac993f3965
JSON: 86d0261748ea8e436e0ff89aca5fda1f2a47e8f1904e62f9354f7b6283d56679
```

Die Summe der Modellzählungen beträgt ebenfalls 20.000. Alle 423 Codefälle haben ein natives Ergebnis; es gibt keine wegen abgeschnittener Ereignislisten ausgeschlossenen Fälle (`partial_evidence_cases=0`). Die Begrenzung der ursprünglichen Text- und Codefenster bleibt davon unberührt.

## Vergleich der Auswertungen

| Messgröße | Öffentlicher Pilot | Vollständiger Lauf |
|---|---:|---:|
| Verarbeitete Sitzungen | 2.000 | 20.000 |
| Unterschiedliche prüfbare Codefälle | 27 | 423 |
| Vollständig verknüpfte Fälle, Python | 0 | 0 |
| Vollständig verknüpfte Fälle, MeTTa | 0 | 0 |
| Von Python als unvollständig markiert | 2 | 20 |
| Vom MeTTa-Discoverer nominierte Fälle | 2 | 11 |
| Native `unresolved`-Fälle | 27 | 423 |

Frontend- und Regel-Hashes stimmen zwischen Pilot und Vollrun überein. Der Vollrun enthält den Pilotdatensatz; die beiden Spalten sind deshalb keine unabhängigen Stichproben. Auch die beiden Auswertungen verwenden dasselbe Python-AST-Frontend und sind keine unabhängige Replikation.

Der Discoverer sucht eine verbundene Kette aus Kandidat, Modellaufruf und Bewertung. Der Critic verlangt zusätzlich Variation und Auswahl in derselben Quelle und Schleife. **Nominiert bedeutet hier nur statischer Prüfkandidat**, nicht bestätigtes Token-Slot-Suchprogramm.

Bei 412 Codefällen entstand keine verbundene Discoverer-Kette. Für die übrigen 11 Fälle wurden insgesamt 34 einzelne Prüfungen mit fehlenden Beziehungen protokolliert: 21-mal fehlten Variation und Auswahl, 13-mal fehlte Auswahl. Diese Zahlen zählen **Prüfungen innerhalb von Fällen** und dürfen nicht als 34 verschiedene Fälle oder Sitzungen gelesen werden. Der unvollständige Python-Befund bei 20 Fällen verwendet andere Kriterien als die Discoverer-Nominierung bei 11 Fällen.

## Enthaltene Protokollmodelle

| Modellkennung im Datensatz | Sitzungen |
|---|---:|
| `claude-opus-4-8` | 5.858 |
| `claude-opus-4-7` | 5.791 |
| `claude-opus-4-6` | 4.365 |
| `claude-sonnet-4-6` | 2.916 |
| `claude-fable-5` | 634 |
| `claude-haiku-4-5` | 433 |
| `claude-opus-4-5-20251101` | 3 |
| **Summe** | **20.000** |

Dies sind Sitzungszahlen der Protokollmodelle, keine Judge- oder Rekonstrukteurmodelle. Das aggregierte Artefakt enthält keine Zuordnung der 423 Codefälle zu Modellen; aus dieser Tabelle lässt sich kein besonderer Fable- oder Opus-Effekt ableiten.

## Was dieser Befund offenlässt

Alle Sitzungen wurden gelesen, aber nicht jeder Inhalt wurde vollständig semantisch untersucht. Der Scanner extrahiert begrenzte Python-Codefragmente und erkennt bestimmte AST-Beziehungen. Dynamische Aufrufe, andere Sprachen, über mehrere Nachrichten verteilte Programme, ausgelagerte Suche und ausgelassene Textmitten können fehlen. Redaktion und Auswahl des Datensatzes begrenzen weitere Rückschlüsse.

Dieser Lauf prüft den **Suchprogramm-Teil** der Hypothese. Er sucht nicht umfassend nach beliebigen spontan verwendeten kurzen Tokenfolgen, rekonstruiert keine verborgene CoT und führt weder Verhaltens-Replays noch neuronale Eingriffe aus. Ein negativer Befund unter diesen Regeln beantwortet daher nicht die Frage, ob Agenten steuernde Tokens verwenden.

Die MeTTa-Regeln unterstützen explizite Gegenbelege, etwa zu Trainingsgewichten; der aktuelle Adapter erzeugt diese Gegenbeleg-Fakten noch nicht automatisch. Die vorliegende Auswertung zeigt fehlende Beziehungen, keine manuell bestätigten Gegenbeispiele. Zur Untersuchung der 11 nominierten Fälle wären die privaten Fallbelege aus einem lokalen oder Colab-Lauf nötig. Sie wurden von diesem Actions-Lauf nicht veröffentlicht und sind nicht Bestandteil des Ergebnisartefakts.

## Bezug zum Telegram-Bot

Der Lauf erfolgte in GitHub Actions mit nativen symbolischen Rollen, ohne Claude-API-Aufrufe. Er hat die bestehende Omega-v0.1.23-Installation auf dem Nutzer-PC nicht verändert. Für das Erklären privater Fallbelege über Telegram müssen das Audit-Workflow und der Ergebniszugriff dort bereitgestellt werden. Das vorhandene Workflow liest fertige Fälle; es startet selbst keinen Scan. Details und Colab-Export stehen in der [Experimentanleitung](token-slot-comparison.md).
