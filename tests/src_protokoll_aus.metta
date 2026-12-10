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

; With both tools switched off the plugin changes nothing the model sees and still keeps the journal.
!(test (py-call (protokoll_probe.vorbereiten "aus")) True)
!(test (loadPlugins (py-call (protokoll_probe.plugins))) (()))

!(test (py-call (protokoll_probe.zaehle (getSkills) "protokoll-bericht")) 0)
!(test (py-call (protokoll_probe.zaehle (getSkills) "notiz")) 0)
!(test (contains-text (getPromptExtensions) "PROTOKOLL:") False)

!(test (progn (heartbeat 3) (py-call (protokoll_probe.aufruf "[1] [2] Hallo"))) 1)
!(test (py-call (protokoll_probe.letzte "iteration")) 3)
!(test (py-call (protokoll_probe.letzte "trigger")) human)
!(test (py-call (protokoll_probe.letzte "output_tokens")) 100)
