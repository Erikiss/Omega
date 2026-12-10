; Omega-Plugin „tsc_synchron“ – Vereinsauskunft und Tanzsport-Puls für den Telegram-Agenten des
; TSC Synchron Chemnitz. Einbau und Einstellungen: README.md in diesem Ordner.
;
; Einstellungen (config.yaml, Umgebungsvariable OMEGA_<name> oder Kommandozeile name=wert):
;   tscVereinUrl     Adresse der Vereinsauskunft (Standard: https://www.tsc-synchron.de/agent/verein.json)
;   tscPulsChat      Telegram-Gruppe für den täglichen Puls, z. B. -1001234567890; leer = kein Versand
;   tscVereinsmodus  an (Standard) | aus – an: Werkzeuge shell, read-file und write-file werden entfernt,
;                    weil in der Vereinsgruppe jeder Teilnehmer dem Agenten schreiben kann.
;   tscWebsitePr     aus (Standard) | an – an: der Vorstand kann per Chat Terminänderungen als Pull Request
;                    vorschlagen (Skills website-termin-absagen/-neu/-aendern, Modul tsc_website.py)
;   tscAutomatik     an (Standard) | aus – an: Vorschläge werden nach automatischen Prüfungen übernommen und
;                    sind nach wenigen Minuten live (Workflow bot-automatik.yml); aus: ein Mensch führt zusammen
;   tscGithubRepo    Repo der Website (Standard: Erikiss/Interface-TSC-Synchron)
;   tscGithubBasis   Zielzweig der Pull Requests (Standard: main)
;   tscRedaktion     Telegram-Benutzer-IDs, die Änderungen anstoßen dürfen, durch Komma getrennt;
;                    leer = nur der Bot-Besitzer

!(import! &self (library Omega ./plugins/tsc_synchron/tsc_synchron.py))
!(import! &self (library Omega ./plugins/tsc_synchron/tsc_website.py))

(= (tscVereinUrl) (empty))
(= (tscPulsChat) (empty))
(= (tscVereinsmodus) (empty))
(= (tscWebsitePr) (empty))
(= (tscAutomatik) (empty))
(= (tscGithubRepo) (empty))
(= (tscGithubBasis) (empty))
(= (tscRedaktion) (empty))

(= (loadOmegaPlugin)
    (progn
        (configure tscVereinUrl "https://www.tsc-synchron.de/agent/verein.json")
        (configure tscPulsChat "")
        (configure tscVereinsmodus "an")
        (configure tscWebsitePr "aus")
        (configure tscAutomatik "an")
        (configure tscGithubRepo "Erikiss/Interface-TSC-Synchron")
        (configure tscGithubBasis "main")
        (configure tscRedaktion "")
        (add-skill
            vereins-auskunft
            "Öffentliche Auskunft des Tanzsportclubs Synchron Chemnitz von der Vereinswebsite. thema: training, termine, kalender (Links, um Termine in den eigenen Kalender zu übernehmen oder zu abonnieren), angebote, ort, kontakt, puls (Tanzsport-Puls des Tages), ergebnisse (Deutsche Meisterschaften, WDSF) oder alles."
            (thema))
        (add-prompt-extension tsc-synchron (py-call (tsc_synchron.prompt_text)))
        (if (py-call (tsc_synchron.vereinsmodus_aktiv (tscVereinsmodus)))
            (progn
                (remove-skill shell)
                (remove-skill read-file)
                (remove-skill write-file)
                (log INFO "tsc-synchron-plugin" "Vereinsmodus: shell, read-file und write-file entfernt"))
            (log WARN "tsc-synchron-plugin" "Vereinsmodus aus: der Agent behält shell und Dateizugriff"))
        (if (py-call (tsc_website.website_pr_aktiv (tscWebsitePr)))
            (progn
                (py-call (tsc_website.beobachte))
                (add-skill
                    website-termin-absagen
                    "Nur auf Bitte des Vorstands: schlägt vor, einen Termin der Vereinswebsite abzusagen (Pull Request, automatisch geprüft). datum TT.MM.JJJJ, art training, party, veranstaltung oder leerer Text, grund kurzer Text oder leer."
                    (datum art grund))
                (add-skill
                    website-termin-neu
                    "Nur auf Bitte des Vorstands: schlägt einen neuen Termin für die Vereinswebsite vor (Pull Request). datum, art (training/party/veranstaltung), titel, uhrzeit z. B. 19–22 Uhr, ort und hinweis jeweils Text oder leer."
                    (datum art titel uhrzeit ort hinweis))
                (add-skill
                    website-termin-aendern
                    "Nur auf Bitte des Vorstands: schlägt vor, ein Feld eines Website-Termins zu ändern (Pull Request). feld: titel, uhrzeit, ort, hinweis, eintritt oder status (bestätigt/in Klärung/abgesagt)."
                    (datum art feld wert))
                (add-prompt-extension tsc-website (py-call (tsc_website.prompt_text)))
                (log INFO "tsc-synchron-plugin" "Website-Vorschläge per Pull Request eingeschaltet"))
            ())
        (add-heartbeat-listener
            tsc-synchron
            (|-> ($iter) (tsc-runde $iter)))
        ()))

(= (vereins-auskunft $thema)
    (py-call (tsc_synchron.auskunft $thema (tscVereinUrl))))

(= (website-termin-absagen $datum $art $grund)
    (py-call (tsc_website.termin_absagen $datum $art $grund (tscGithubRepo) (tscGithubBasis) (tscRedaktion) (tscAutomatik))))

(= (website-termin-neu $datum $art $titel $uhrzeit $ort $hinweis)
    (py-call (tsc_website.termin_neu $datum $art $titel $uhrzeit $ort $hinweis (tscGithubRepo) (tscGithubBasis) (tscRedaktion) (tscAutomatik))))

(= (website-termin-aendern $datum $art $feld $wert)
    (py-call (tsc_website.termin_aendern $datum $art $feld $wert (tscGithubRepo) (tscGithubBasis) (tscRedaktion) (tscAutomatik))))

(= (tsc-runde $iteration)
    (progn
        (tsc-website-beobachten)
        (tsc-puls-pruefen $iteration)))

; Der Telegram-Kanal kann nach dem Plugin geladen werden: Einhängen daher in jeder Runde versuchen
; (die Python-Seite tut es nur einmal).
(= (tsc-website-beobachten)
    (if (py-call (tsc_website.website_pr_aktiv (tscWebsitePr)))
        (py-call (tsc_website.beobachte))
        False))

; Läuft zu Beginn jeder Schleifenrunde; die Python-Seite lädt höchstens einmal pro Stunde.
(= (tsc-puls-pruefen $iteration)
    (let $status (py-call (tsc_synchron.puls_pruefen (tscVereinUrl) (tscPulsChat)))
        (if (== $status "gesendet")
            (log INFO "tsc-synchron-plugin" "Tanzsport-Puls in die Vereinsgruppe gesendet")
            ())))
