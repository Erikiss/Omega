"""Hilfen für tests/src_protokoll.metta: ein Provider-Stellvertreter und ein Blick in das geschriebene Protokoll."""

import json
import logging
import os
import tempfile

import providers

_ordner = None


class _Anbieter(providers.LLMProvider):
    """Antwortet wie ein echter Provider: Verbrauch als Logzeile, dazu ein Werkzeug-Aufruf."""

    def chat(self, request):
        logging.getLogger("lib_llm_ext").info(
            "[LLM_USAGE] provider=Probe model=claude-opus-4-8 finish_reason=tool_calls "
            "prompt_tokens=12000 cached_tokens=None completion_tokens=100 reasoning_tokens=None ")
        aufruf = providers.LLMToolCall().with_id("call_1").with_name("notiz").with_arguments({"text": "Probe-Notiz"})
        return providers.LLMResponse().add_tool_call(aufruf)


def vorbereiten(werkzeuge="an"):
    """Vor dem Laden des Plugins: Gedächtnis in einen leeren Ordner legen und einen Provider registrieren.
    werkzeuge schaltet notiz und protokoll-bericht ein oder aus (wie OMEGA_protokollNotizen/-Bericht)."""
    global _ordner
    _ordner = tempfile.mkdtemp(prefix="omega-protokoll-")
    os.environ["OMEGA_memoryDirectory"] = _ordner
    os.environ["OMEGA_protokollNotizen"] = os.environ["OMEGA_protokollBericht"] = str(werkzeuge)
    providers.registerLLMProvider("Probe", _Anbieter())
    return True


def plugins():
    """Die Plugin-Liste in der Form, in der sie plugin.listPlugins an loadPlugins übergibt."""
    return [["metta", "protokoll", "./plugins/protokoll"]]


def zaehle(skills, name):
    """Wie oft ein Werkzeug in (getSkills) steht – als Text gefragt, denn ein Funktionsname als Argument
    ließe PeTTa die aufgerufene MeTTa-Funktion spezialisieren."""
    return sum(1 for skill in skills if str(skill[0]) == str(name))


def aufruf(nachricht):
    """Ein LLM-Aufruf auf Omegas eigenem Weg (llmProviderStart, llmProviderChat); gibt die Zahl der Aufrufe zurück."""
    providers.llmProviderStart("Probe")
    system = providers.llmRequestMessage("system", "PROMPT")
    anfrage = providers.llmRequest(system, [providers.llmRequestMessage("user", str(nachricht))], 6000, "medium", [])
    return len(providers.llmProviderChat(anfrage).calls)


def letzte(feld):
    """Ein Feld der zuletzt geschriebenen Protokollzeile (Zahlen bleiben Zahlen, Text kommt in MeTTa als Symbol an)."""
    ordner = os.path.join(_ordner, "protokoll")
    with open(os.path.join(ordner, sorted(os.listdir(ordner))[-1]), encoding="utf-8") as f:
        zeilen = f.read().splitlines()
    return json.loads(zeilen[-1]).get(str(feld))
