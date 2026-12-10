; Omega-Plugin „protokoll“ – schreibt je LLM-Zyklus eine Zeile ins Gedächtnis-Volume (Zeit, Auslöser, Tokens,
; geschätzte Kosten, Werkzeug-Aufrufe) und gibt dem Agenten ein Werkzeug für kurze Arbeitsnotizen.
; Einbau, Dateiformat und Auswertung: README.md in diesem Ordner.
;
; Einstellungen (config.yaml, Umgebungsvariable OMEGA_<name> oder Kommandozeile name=wert):
;   protokollNotizen  an (Standard) | aus – an: Werkzeug notiz und die Regel dazu im Prompt
;   protokollBericht  an (Standard) | aus – an: Werkzeug protokoll-bericht (Tagesauswertung im Chat)
;   protokollDetails  aus (Standard) | an – an: protokoll-bericht zeigt auch Nachrichtenanfänge und Notizen.
;                     Aus lassen, sobald der Agent in einer Gruppe ist.
;   protokollZeichen  300 – so viele Zeichen je Nachricht und je Werkzeug-Argument werden gespeichert;
;                     0 = keine Texte, nur Namen und Zahlen (Notizen bleiben)
;   protokollTage     90 – ältere Tagesdateien werden gelöscht; 0 = nie
;   protokollPreise   leer – eigene Preise „modell=eingabe/ausgabe, …“ in US-Dollar je Million Tokens

!(import! &self (library Omega ./plugins/protokoll/protokoll.py))

(= (protokollNotizen) (empty))
(= (protokollBericht) (empty))
(= (protokollDetails) (empty))
(= (protokollZeichen) (empty))
(= (protokollTage) (empty))
(= (protokollPreise) (empty))

(= (loadOmegaPlugin)
    (progn
        (configure protokollNotizen "an")
        (configure protokollBericht "an")
        (configure protokollDetails "aus")
        (configure protokollZeichen 300)
        (configure protokollTage 90)
        (configure protokollPreise "")
        (log INFO "protokoll-plugin" (strings-concat ("Protokoll: " (py-call (protokoll.einrichten)))))
        (if (py-call (protokoll.schalter (protokollBericht)))
            (add-skill
                protokoll-bericht
                "Verbrauch des Agenten an einem Tag: Zyklen, Tokens und geschätzte Kosten nach Auslöser. tag: heute, gestern oder ein Datum wie 2026-12-10."
                (tag))
            (log INFO "protokoll-plugin" "Bericht aus: kein Werkzeug protokoll-bericht"))
        (if (py-call (protokoll.schalter (protokollNotizen)))
            (progn
                (add-skill
                    notiz
                    "Kurze Arbeitsnotiz ins Protokoll: was du herausgefunden hast und was du deshalb tust, in ein bis vier Sätzen."
                    (text))
                (add-prompt-extension protokoll (py-call (protokoll.prompt_text))))
            (log INFO "protokoll-plugin" "Notizen aus: kein Werkzeug notiz"))
        (add-heartbeat-listener
            protokoll
            (|-> ($iter) (protokoll-herzschlag $iter)))
        ()))

(= (protokoll-bericht $tag)
    (py-call (protokoll.bericht $tag (protokollDetails))))

(= (notiz $text)
    (py-call (protokoll.notiz $text)))

; Läuft zu Beginn jeder Schleifenrunde: zählt mit, ob zwischen zwei LLM-Aufrufen Leerlauf war.
(= (protokoll-herzschlag $iteration)
    (py-call (protokoll.herzschlag $iteration)))
