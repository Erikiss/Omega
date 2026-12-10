; Same order as lib_omega.metta: initLogger only configures logging when src/config is imported before src/log,
; and the plugin reads the token counts from the provider's log line.
!(import! &self ./tests/lib/utils)
!(import! &self ./src/utils)
!(import! &self ../src/helper.py)
!(import! &self ../src/config.py)
!(import! &self ./src/config)
!(import! &self ../src/logger.py)
!(import! &self ./src/log)
!(import! &self ../src/plugin.py)
!(import! &self ./src/plugin)
!(import! &self ../src/providers.py)
!(import! &self ./src/skills)
!(import! &self ./res/protokoll_probe.py)

; used by getPromptExtensions
(= (commchannel) irc)
(= (memoryDirectory) (joinPath ((projectRootDirectory) "memory")))
!(import! &self ./src/loop)

!(initLogger)

; The plugin wraps the providers registered before it and writes below memoryDirectory,
; so the test registers a stand-in provider and points the memory at an empty directory first.
!(test (py-call (protokoll_probe.vorbereiten "an")) True)

; The list comes from Python as in the agent: with src/skills imported, a literal (metta ...) would be
; read as a call of the metta skill.
!(test (loadPlugins (py-call (protokoll_probe.plugins))) (()))

!(test (py-call (protokoll_probe.zaehle (getSkills) "protokoll-bericht")) 1)
!(test (py-call (protokoll_probe.zaehle (getSkills) "notiz")) 1)
!(test (contains-text (getPromptExtensions) "PROTOKOLL:") True)

; py-call hands Python strings back as symbols
!(test (notiz "Probe") NOTIZ-GESPEICHERT)
!(test (contains-text (protokoll-bericht "2001-01-01") "gibt es kein Protokoll") True)

; One call through llmProviderChat ends up in the journal with loop iteration, trigger, tokens and note.
!(test (progn (heartbeat 7) (py-call (protokoll_probe.aufruf "[1] [2] Hallo"))) 1)
!(test (py-call (protokoll_probe.letzte "iteration")) 7)
!(test (py-call (protokoll_probe.letzte "trigger")) human)
!(test (py-call (protokoll_probe.letzte "input_tokens")) 12000)
!(test (py-call (protokoll_probe.letzte "note")) Probe-Notiz)
!(test (contains-text (protokoll-bericht "heute") "1 Zyklus, 12.000 Eingabe-Tokens, im Schnitt 12.000 je Zyklus, 100 Ausgabe-Tokens") True)

; Idle rounds without a call make the next call a wake-up, and the one after that a follow-up.
!(test (progn (heartbeat 8) (heartbeat 9) (heartbeat 10)
              (py-call (protokoll_probe.aufruf "[NO NEW USER INPUT. CONTINUE AUTONOMOUS WORK.]")))
       1)
!(test (py-call (protokoll_probe.letzte "trigger")) wake)
!(test (progn (heartbeat 11)
              (py-call (protokoll_probe.aufruf "[NO NEW USER INPUT. CONTINUE AUTONOMOUS WORK.]")))
       1)
!(test (py-call (protokoll_probe.letzte "trigger")) auto)
!(test (py-call (protokoll_probe.letzte "cause")) wake)
