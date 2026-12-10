"""Tests für das Plugin plugins/protokoll (Python-Hälfte). Die MeTTa-Hälfte prüft tests/src_protokoll.metta."""

import importlib.util
import json
import logging
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

import config
import providers

REPO_ROOT = Path(__file__).resolve().parents[1]
PLUGIN = REPO_ROOT / "plugins" / "protokoll" / "protokoll.py"
KEIN_MENSCH = "[NO NEW USER INPUT. CONTINUE AUTONOMOUS WORK. DO NOT REPEAT THE PREVIOUS RESPONSE.]"
VERBRAUCH = (
    "[LLM_USAGE] provider=Anthropic model={modell} finish_reason=tool_calls "
    "prompt_tokens={eingabe} cached_tokens=None completion_tokens={ausgabe} reasoning_tokens=None "
)


@pytest.fixture
def p(tmp_path, monkeypatch):
    """Frisch geladenes Plugin mit leerem Zustand; das Gedächtnis liegt in tmp_path."""
    for name in ("_CONFIG", "_COMMAND_LINE", "_CONFIG_FILE"):
        monkeypatch.setattr(config, name, {})
    monkeypatch.setenv("OMEGA_memoryDirectory", str(tmp_path))
    monkeypatch.setattr(providers, "_llmProviderRegistry", {})
    monkeypatch.setattr(providers, "_llmprovider", None)
    wurzel = logging.getLogger()
    monkeypatch.setattr(wurzel, "handlers", list(wurzel.handlers))
    monkeypatch.setattr(wurzel, "level", logging.INFO)
    spec = importlib.util.spec_from_file_location("protokoll_im_test", PLUGIN)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


class Anbieter(providers.LLMProvider):
    """Stellvertreter für einen echten Provider: loggt den Verbrauch wie lib_llm_ext und antwortet mit Aufrufen."""

    def __init__(self, aufrufe=(("pin", {"message": "Stand: geprüft"}),), eingabe=12000, ausgabe=100,
                 modell="claude-opus-4-8", fehler=None):
        self.aufrufe, self.eingabe, self.ausgabe, self.modell, self.fehler = aufrufe, eingabe, ausgabe, modell, fehler
        self.gestartet = self.gestoppt = False
        self.delegate = "innen"

    def start(self):
        self.gestartet = True

    def stop(self):
        self.gestoppt = True

    def chat(self, request):
        if self.fehler:
            raise self.fehler
        if self.eingabe is not None:
            logging.getLogger("lib_llm_ext").info(
                VERBRAUCH.format(modell=self.modell, eingabe=self.eingabe, ausgabe=self.ausgabe))
        antwort = providers.LLMResponse()
        for nummer, (name, argumente) in enumerate(self.aufrufe):
            antwort.add_tool_call(
                providers.LLMToolCall().with_name(name).with_id(f"call_{nummer}").with_arguments(argumente))
        return antwort


def anfrage(nutzer=KEIN_MENSCH, rueckgabe=None):
    nachrichten = []
    if rueckgabe is not None:
        nachrichten.append(providers.llmToolCallResponseMessage("tool", "call_0", rueckgabe))
    nachrichten.append(providers.llmRequestMessage("user", nutzer))
    system = providers.llmRequestMessage("system", "PROMPT: … HISTORY: " + "x" * 100)
    return providers.llmRequest(system, nachrichten, 6000, "medium", [])


def zeilen(tmp_path):
    dateien = sorted((tmp_path / "protokoll").glob("*.jsonl"))
    return [json.loads(zeile) for datei in dateien for zeile in datei.read_text(encoding="utf-8").splitlines()]


def test_schreibt_je_aufruf_eine_zeile_und_reicht_die_antwort_durch(p, tmp_path):
    innen = Anbieter()
    huelle = p.ProtokollProvider(innen, "Anthropic")
    p.herzschlag(41)
    bitte = anfrage("[123] [45] Was gibt es Neues?", rueckgabe="SUCCESS, RETURN: ok")

    antwort = huelle.chat(bitte)

    assert [aufruf.name for aufruf in antwort.calls] == ["pin"]
    (zeile,) = zeilen(tmp_path)
    assert zeile["v"] == 1 and zeile["iteration"] == 41
    assert zeile["trigger"] == zeile["cause"] == "human"
    assert zeile["episode"] == zeile["ts"]
    assert (zeile["provider"], zeile["model"], zeile["finish"]) == ("Anthropic", "claude-opus-4-8", "tool_calls")
    assert (zeile["input_tokens"], zeile["output_tokens"]) == (12000, 100)
    assert zeile["cost_usd"] == pytest.approx(12000 * 5e-6 + 100 * 25e-6)
    assert zeile["message"] == "[123] [45] Was gibt es Neues?"
    assert zeile["calls"] == [{"name": "pin", "args": {"message": "Stand: geprüft"}}]
    assert zeile["system_chars"] == len("PROMPT: … HISTORY: ") + 100
    assert zeile["feedback_chars"] == len("SUCCESS, RETURN: ok")
    assert "cached_tokens" not in zeile and "note" not in zeile and "error" not in zeile


def test_ausloeser_start_folgezyklus_weckruf_nachricht(p, tmp_path):
    huelle = p.ProtokollProvider(Anbieter(), "Anthropic")
    p.herzschlag(1)
    huelle.chat(anfrage())  # erster Aufruf ohne Nachricht: Start
    p.herzschlag(2)
    huelle.chat(anfrage())  # nächste Runde, gleich wieder ein Aufruf: Folgezyklus
    for runde in (3, 4, 5):  # Runden ohne Aufruf: Leerlauf
        p.herzschlag(runde)
    huelle.chat(anfrage())  # Weckruf
    p.herzschlag(6)
    huelle.chat(anfrage("[1] [2] Hallo"))  # Nachricht eines Menschen
    p.herzschlag(7)
    huelle.chat(anfrage())  # arbeitet an der Nachricht weiter

    protokoll = zeilen(tmp_path)

    assert [z["trigger"] for z in protokoll] == ["start", "auto", "wake", "human", "auto"]
    assert [z["cause"] for z in protokoll] == ["start", "start", "wake", "human", "human"]
    assert [z["iteration"] for z in protokoll] == [1, 2, 5, 6, 7]
    assert protokoll[0]["episode"] == protokoll[1]["episode"]
    assert protokoll[3]["episode"] == protokoll[4]["episode"] == protokoll[3]["ts"]
    assert "message" not in protokoll[4]


def test_ohne_herzschlag_entscheidet_die_pause(p, tmp_path, monkeypatch):
    uhr = [1_800_000_000.0]
    monkeypatch.setattr(p.time, "time", lambda: uhr[0])
    huelle = p.ProtokollProvider(Anbieter(), "Anthropic")
    huelle.chat(anfrage())
    uhr[0] += 5
    huelle.chat(anfrage())
    uhr[0] += p.LEERLAUF_SEKUNDEN
    huelle.chat(anfrage())

    assert [z["trigger"] for z in zeilen(tmp_path)] == ["start", "auto", "wake"]


def test_notiz_steht_in_der_zeile_des_zyklus(p, tmp_path):
    aufrufe = (("notiz", {"text": "Zwei Quellen nennen den 12.12.; ich antworte damit."}),
               ("send", {"content": "Der Termin ist am 12.12."}))
    p.ProtokollProvider(Anbieter(aufrufe=aufrufe), "Anthropic").chat(anfrage("[1] [2] Wann?"))

    (zeile,) = zeilen(tmp_path)

    assert zeile["note"] == "Zwei Quellen nennen den 12.12.; ich antworte damit."
    assert zeile["calls"] == [{"name": "notiz"}, {"name": "send", "args": {"content": "Der Termin ist am 12.12."}}]
    assert p.notiz("noch eine") == "NOTIZ-GESPEICHERT" and p.notiz("  ") == "NOTIZ-LEER"


def test_notiz_ohne_eingehuellten_provider_geht_nicht_verloren(p, tmp_path):
    assert p.notiz('"Ergebnis steht fest"') == "NOTIZ-GESPEICHERT"

    (zeile,) = zeilen(tmp_path)

    assert (zeile["trigger"], zeile["note"]) == ("note", "Ergebnis steht fest")


def test_lange_texte_werden_gekuerzt_und_lassen_sich_abschalten(p, tmp_path, monkeypatch):
    aufrufe = (("shell", {"cmd": "y" * 1000}), ("notiz", {"text": "bleibt"}))
    huelle = p.ProtokollProvider(Anbieter(aufrufe=aufrufe), "Anthropic")
    huelle.chat(anfrage("[1] [2] " + "z" * 1000))
    monkeypatch.setitem(config._CONFIG, "protokollZeichen", "0")  # wie aus OMEGA_protokollZeichen: ein Text
    huelle.chat(anfrage("[1] [2] geheim"))

    gekuerzt, ohne_texte = zeilen(tmp_path)

    assert len(gekuerzt["message"]) == 300 and gekuerzt["message"].endswith("…")
    assert len(gekuerzt["calls"][0]["args"]["cmd"]) == 300
    assert "message" not in ohne_texte and ohne_texte["calls"] == [{"name": "shell"}, {"name": "notiz"}]
    assert ohne_texte["note"] == "bleibt"


def test_fehler_des_providers_wird_durchgereicht_und_vermerkt(p, tmp_path):
    huelle = p.ProtokollProvider(Anbieter(fehler=RuntimeError("Leitung weg")), "Anthropic")

    with pytest.raises(RuntimeError, match="Leitung weg"):
        huelle.chat(anfrage())

    (zeile,) = zeilen(tmp_path)
    assert zeile["error"] == "RuntimeError: Leitung weg"
    assert zeile["input_tokens"] is None and zeile["cost_usd"] is None and zeile["calls"] == []


def test_fehlermeldung_und_ausgabegrenze_der_antwort_werden_vermerkt(p, tmp_path):
    class Abgeschnitten(Anbieter):
        def chat(self, request):
            antwort = providers.LLMResponse().with_error("Timeout out more than once")
            antwort.output_limit_reached = True
            return antwort

    p.ProtokollProvider(Abgeschnitten(), "Anthropic").chat(anfrage())

    (zeile,) = zeilen(tmp_path)
    assert zeile["error"] == "Timeout out more than once" and zeile["limit"] is True


def test_mitschreiben_haelt_den_agenten_nie_auf(p, tmp_path, monkeypatch, caplog):
    sperre = tmp_path / "datei-statt-ordner"
    sperre.write_text("x", encoding="utf-8")
    monkeypatch.setitem(config._CONFIG, "memoryDirectory", str(sperre))
    huelle = p.ProtokollProvider(Anbieter(), "Anthropic")

    with caplog.at_level(logging.WARNING, logger="protokoll"):
        erste, zweite = huelle.chat(anfrage()), huelle.chat(anfrage())

    assert len(erste.calls) == len(zweite.calls) == 1
    meldungen = [r for r in caplog.records if "Mitschreiben fehlgeschlagen" in r.getMessage()]
    assert len(meldungen) == 1  # einmal melden, danach still


def test_huelle_startet_stoppt_und_reicht_attribute_durch(p):
    innen = Anbieter()
    huelle = p.ProtokollProvider(innen, "Anthropic")

    huelle.start()
    huelle.stop()

    assert innen.gestartet and innen.gestoppt and huelle.delegate == "innen"
    assert isinstance(huelle, providers.LLMProvider)
    with pytest.raises(AttributeError):
        huelle.gibt_es_nicht


def test_fragt_nur_eigene_einstellungen_ab_und_nutzt_omegas_standard_fuer_das_gedaechtnis(p, tmp_path, monkeypatch):
    """Omegas Konfiguration merkt sich den ersten abgefragten Wert je Schlüssel. Das Plugin darf deshalb keinen
    fremden Schlüssel mit einem eigenen Standard abfragen – sonst gälte der danach auch für den Agenten."""
    import helper

    huelle = p.ProtokollProvider(Anbieter(), "Anthropic")
    p.herzschlag(1)
    huelle.chat(anfrage("[1] [2] Hallo"))
    p.notiz("x")
    p.bericht("heute", "aus")

    eigene = {name for name in config._CONFIG if name.startswith("protokoll")}
    assert set(config._CONFIG) - eigene <= {"memoryDirectory", "maxOutputToken", "reasoningMode"}
    assert config._CONFIG["memoryDirectory"] == str(tmp_path)

    monkeypatch.delenv("OMEGA_memoryDirectory")
    monkeypatch.setattr(config, "_CONFIG", {})
    standard = Path(helper.projectRootDirectory()) / "memory"  # so setzt ihn src/loop.metta
    assert Path(p._ordner()) == standard / "protokoll"
    assert config._CONFIG == {"memoryDirectory": str(standard)}


def test_einrichten_huellt_jeden_provider_genau_einmal(p, monkeypatch):
    erster, zweiter = Anbieter(), Anbieter()
    monkeypatch.setattr(providers, "_llmProviderRegistry", {"Anthropic": erster, "Test": zweiter})
    monkeypatch.setattr(providers, "_llmprovider", zweiter)  # lief schon, bevor das Plugin geladen wurde

    assert p.einrichten() == p.einrichten() == "aktiv"

    register = providers._llmProviderRegistry
    assert all(isinstance(huelle, p.ProtokollProvider) for huelle in register.values())
    assert register["Anthropic"]._innen is erster and register["Test"]._innen is zweiter
    assert providers._llmprovider is register["Test"]
    providers.llmProviderStart("Anthropic")
    assert erster.gestartet and len(providers.llmProviderChat(anfrage()).calls) == 1


def test_herzschlag_huellt_spaeter_registrierte_provider_ein(p, tmp_path):
    assert p.einrichten() == "ohne-provider"  # noch kein Provider da
    spaeter = Anbieter()
    providers.registerLLMProvider("Spaeter", spaeter)

    p.herzschlag(1)

    assert providers._llmProviderRegistry["Spaeter"]._innen is spaeter
    providers.llmProviderStart("Spaeter")
    providers.llmProviderChat(anfrage())
    assert [z["provider"] for z in zeilen(tmp_path)] == ["Spaeter"]
    assert p.notiz("x") == "NOTIZ-GESPEICHERT" and len(zeilen(tmp_path)) == 1  # eingehüllt: keine lose Notizzeile


def test_einrichten_ohne_provider_meldet_es(p):
    assert p.einrichten() == "ohne-provider"


@pytest.mark.parametrize("zeile, erwartet", [
    (VERBRAUCH.format(modell="claude-opus-4-8", eingabe=11, ausgabe=7),
     {"provider": "Anthropic", "model": "claude-opus-4-8", "input_tokens": 11, "output_tokens": 7,
      "cached_tokens": None, "reasoning_tokens": None, "finish": "tool_calls"}),
    ("[LLM_USAGE] provider=OpenAI model=gpt-5.5 status=completed incomplete_reason=None input_tokens=900 "
     "cached_tokens=640 output_tokens=120 reasoning_tokens=64 ",
     {"provider": "OpenAI", "model": "gpt-5.5", "input_tokens": 900, "output_tokens": 120,
      "cached_tokens": 640, "reasoning_tokens": 64, "finish": "completed"}),
    ("[LLM_USAGE] provider=ASICloud model=minimax/minimax-m3.1-flash finish_reason=None prompt_tokens=None "
     "cached_tokens=None completion_tokens=None reasoning_tokens=None ",
     {"provider": "ASICloud", "model": "minimax/minimax-m3.1-flash", "input_tokens": None, "output_tokens": None,
      "cached_tokens": None, "reasoning_tokens": None, "finish": None}),
])
def test_lies_verbrauch(p, zeile, erwartet):
    assert p.lies_verbrauch(zeile) == erwartet


@pytest.mark.parametrize("modell, eingabe, erwartet", [
    ("claude-opus-4-8", 12000, (5.0, 25.0)),
    ("claude-haiku-4-5-20251001", 12000, (1.0, 5.0)),  # Kennung mit Datum
    ("claude-haiku-5-5", 100_000, (0.10, 0.50)),
    ("claude-haiku-5-5", 100_001, (0.50, 2.50)),  # langer Prompt: höherer Tarif
    ("claude-opus-4-9", 12000, None),  # unbekannt: nicht aus einem ähnlichen Namen raten
    ("gpt-5.5", 12000, None),
    (None, 12000, None),
])
def test_preis(p, modell, eingabe, erwartet):
    assert p.preis(modell, eingabe) == erwartet


def test_eigene_preise_gehen_vor_und_unlesbares_wird_uebergangen(p, caplog):
    with caplog.at_level(logging.WARNING, logger="protokoll"):
        eigene = p.eigene_preise("gpt-5.5=1.25/10, Claude-Opus-4-8 = 4/20 ; kaputt, auch=kaputt")

    assert eigene == {"gpt-5.5": (1.25, 10.0), "claude-opus-4-8": (4.0, 20.0)}
    assert p.kosten("claude-opus-4-8", 1_000_000, 100_000, eigene) == pytest.approx(6.0)
    assert p.kosten("gpt-5.5", 1_000_000, 0, eigene) == pytest.approx(1.25)
    assert p.kosten("claude-opus-4-8", None, 5) is None and p.kosten("unbekannt", 5, 5) is None
    assert sum("nicht als modell=eingabe/ausgabe lesbar" in r.getMessage() for r in caplog.records) == 2


def test_eigene_preise_aus_der_einstellung_landen_in_der_zeile(p, tmp_path, monkeypatch):
    monkeypatch.setitem(config._CONFIG, "protokollPreise", "mein-modell=2/8")
    p.ProtokollProvider(Anbieter(modell="mein-modell", eingabe=500_000, ausgabe=10_000), "OpenAIAPI").chat(anfrage())

    assert zeilen(tmp_path)[0]["cost_usd"] == pytest.approx(1.08)


def schreibe_tag(tmp_path, tag, eintraege):
    ordner = tmp_path / "protokoll"
    ordner.mkdir(exist_ok=True)
    (ordner / f"{tag}.jsonl").write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in eintraege) + "kaputte Zeile\n", encoding="utf-8")
    return str(ordner)


def zyklus(zeit, ausloeser, ursache, episode, kosten=0.06, eingabe=12000, ausgabe=80, **mehr):
    return {"v": 1, "ts": f"2026-12-09 {zeit}", "trigger": ausloeser, "cause": ursache,
            "episode": f"2026-12-09 {episode}", "input_tokens": eingabe, "output_tokens": ausgabe,
            "cost_usd": kosten, "calls": [{"name": "pin"}], **mehr}


BEISPIELTAG = [
    zyklus("08:00:00", "wake", "wake", "08:00:00"),
    zyklus("09:15:00", "human", "human", "09:15:00", message="[1] [2] Fasse die neuen Paper zusammen",
           calls=[{"name": "query"}, {"name": "pin"}]),
    zyklus("09:15:09", "auto", "human", "09:15:00", kosten=0.21, eingabe=40000,
           note="Drei Paper passen; ich sende sie.", calls=[{"name": "notiz"}, {"name": "send"}]),
    zyklus("09:25:10", "wake", "wake", "09:25:10", kosten=None, eingabe=None, ausgabe=None),
    zyklus("23:59:58", "auto", "start", "23:59:50"),
]


def test_bericht_fasst_den_tag_zusammen_und_zeigt_ohne_details_keine_texte(p, tmp_path):
    ordner = schreibe_tag(tmp_path, "2026-12-09", BEISPIELTAG)

    text = p.bericht("gestern", "aus", ordner, heute=date(2026, 12, 10))

    assert text.splitlines()[0] == ("Protokoll 2026-12-09: 5 Zyklen, 76.000 Eingabe-Tokens, im Schnitt 15.200 je "
                                    "Zyklus, 320 Ausgabe-Tokens, rund 0,39 $.")
    assert "Für 1 Zyklus fehlt ein Preis oder die Token-Zahl" in text
    assert "- Nachrichten: 1 Episode, 2 Zyklen, 0,27 $" in text
    assert "- Weckrufe im Leerlauf: 2 Episoden, 2 Zyklen, 0,06 $" in text
    assert "- Start des Agenten: 1 Episode, 1 Zyklus, 0,06 $" in text
    assert (text.index("- 09:15:00 Nachricht: 2 Zyklen, 52.160 Tokens, 0,27 $")
            < text.index("- 08:00:00 Weckruf im Leerlauf: 1 Zyklus"))
    assert "- 23:59:50 Start: 1 Zyklus, 12.080 Tokens, 0,06 $" in text
    assert "Werkzeuge: pin 4, notiz 1, query 1, send 1" in text
    assert "Fasse die neuen Paper" not in text and "Drei Paper" not in text


def test_bericht_mit_details_zeigt_nachricht_und_notizen(p, tmp_path):
    ordner = schreibe_tag(tmp_path, "2026-12-09", BEISPIELTAG)

    text = p.bericht("2026-12-09", "an", ordner)

    assert "  Nachricht: [1] [2] Fasse die neuen Paper zusammen" in text
    assert "  Notiz 09:15: Drei Paper passen; ich sende sie." in text


def test_bericht_kennzeichnet_episoden_vom_vortag_und_notizen_ohne_zyklus(p, tmp_path):
    nach_mitternacht = dict(zyklus("00:00:03", "auto", "start", "23:59:50"), ts="2026-12-10 00:00:03")
    lose_notiz = {"v": 1, "ts": "2026-12-10 07:30:00", "trigger": "note", "cause": None, "episode": None,
                  "calls": [], "note": "Ohne Provider notiert."}
    ordner = schreibe_tag(tmp_path, "2026-12-10", [nach_mitternacht, lose_notiz])

    text = p.bericht("2026-12-10", "an", ordner)

    assert text.splitlines()[0].startswith("Protokoll 2026-12-10: 1 Zyklus, 12.000 Eingabe-Tokens")
    assert "- Start des Agenten: 1 Episode, 1 Zyklus, 0,06 $" in text
    assert "- Vortag 23:59:50 Start: 1 Zyklus" in text
    assert "Notiz ohne Zyklus 07:30: Ohne Provider notiert." in text
    assert "Ohne Provider notiert." not in p.bericht("2026-12-10", "aus", ordner)


def test_bericht_ohne_daten_und_mit_unbekanntem_tag(p, tmp_path):
    ordner = schreibe_tag(tmp_path, "2026-12-09", BEISPIELTAG)

    assert p.bericht("09.12.2026", "aus", ordner).startswith("Protokoll 2026-12-09")
    assert p.bericht("2026-12-01", "aus", ordner) == (
        "Für 2026-12-01 gibt es kein Protokoll. Vorhanden: 2026-12-09 bis 2026-12-09 (1 Tag).")
    assert p.bericht("heute", "aus", str(tmp_path / "leer"), heute=date(2026, 12, 10)) == (
        "Für 2026-12-10 gibt es kein Protokoll.")
    assert p.bericht("vorgestern", "aus", ordner).startswith("Unbekannter Tag „vorgestern“")


def test_aufraeumen_loescht_nur_alte_tagesdateien(p, tmp_path):
    ordner = tmp_path / "protokoll"
    ordner.mkdir()
    for name in ("2026-09-10.jsonl", "2026-09-11.jsonl", "2026-12-10.jsonl", "notizen.txt", "2026-13-45.jsonl"):
        (ordner / name).write_text("{}\n", encoding="utf-8")

    assert p.aufraeumen(str(ordner), 90, heute=date(2026, 12, 10)) == 1  # der 11.09. liegt genau 90 Tage zurück
    assert sorted(f.name for f in ordner.iterdir()) == [
        "2026-09-11.jsonl", "2026-12-10.jsonl", "2026-13-45.jsonl", "notizen.txt"]
    assert p.aufraeumen(str(ordner), 0, heute=date(2027, 12, 10)) == 0  # 0 = nie löschen
    assert (ordner / "2026-09-11.jsonl").exists()


def test_herzschlag_raeumt_einmal_am_tag_auf(p, tmp_path, monkeypatch):
    aufrufe = []

    def aufraeumen():
        aufrufe.append(1)
        p._z.aufgeraeumt = date.today()

    monkeypatch.setattr(p, "aufraeumen", aufraeumen)

    for runde in ("1", 2, 3.0, "keine Zahl"):
        assert p.herzschlag(runde) is True

    assert aufrufe == [1] and p._z.iteration == 3


def test_kommandozeile_laeuft_ohne_omega(p, tmp_path):
    ordner = schreibe_tag(tmp_path, "2026-12-09", BEISPIELTAG)
    befehl = [sys.executable, "-I", str(PLUGIN)]

    tabelle = subprocess.run(befehl + ["tage", "--ordner", ordner], capture_output=True, text=True, cwd=tmp_path)
    bericht = subprocess.run(befehl + ["bericht", "2026-12-09", "--ordner", ordner, "--details"],
                             capture_output=True, text=True, cwd=tmp_path)

    assert tabelle.returncode == 0 and bericht.returncode == 0, tabelle.stderr + bericht.stderr
    assert tabelle.stdout.split() == ["2026-12-09", "5", "Zyklen", "1", "Nachrichten", "76000", "Eingabe", "320",
                                      "Ausgabe", "0.39", "$"]
    assert "Notiz 09:15: Drei Paper passen" in bericht.stdout


def test_prompt_nennt_das_werkzeug(p):
    assert p.NOTIZ_WERKZEUG in p.prompt_text() and p.prompt_text().startswith("PROTOKOLL:")
