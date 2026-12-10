"""Omega-Plugin „protokoll“: hält fest, wofür der Agent Tokens verbraucht.

Je LLM-Aufruf (ein Zyklus der Agentenschleife) schreibt das Plugin eine Zeile nach
`<memoryDirectory>/protokoll/JJJJ-MM-TT.jsonl`: Zeit, Auslöser, Modell, Tokens, geschätzte Kosten und die
Werkzeug-Aufrufe der Antwort. Mit dem Werkzeug `notiz` hält der Agent zusätzlich in ein paar Sätzen fest, was er
herausgefunden hat und was er deshalb tut. `protokoll-bericht` fasst einen Tag zusammen.

Wie es mitliest:
  * `einrichten()` legt sich um jeden registrierten LLM-Provider (Schnittstelle start/stop/chat). Anfrage und
    Antwort gehen unverändert durch.
  * Die Token-Zahlen stehen nicht in der Antwort, sondern in der Logzeile `[LLM_USAGE] …` des Providers; ein
    Logging-Handler liest sie während des Aufrufs mit.
  * Der Herzschlag der Schleife zählt mit, ob zwischen zwei Aufrufen Leerlauf war. Dann ist der nächste Aufruf
    ein Weckruf und kein Folgezyklus.

Das Protokoll darf den Agenten nie aufhalten: Fehler beim Mitschreiben werden einmal geloggt und sonst verschluckt.

Ohne Omega, z. B. im Container:
    python3 plugins/protokoll/protokoll.py tage
    python3 plugins/protokoll/protokoll.py bericht gestern --details
"""

import importlib
import importlib.util
import json
import logging
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta

logger = logging.getLogger("protokoll")


def _omega_providers():
    """Omegas src/providers.py mit dem Provider-Register; None außerhalb des Agenten.

    Ohne src im Suchpfad fände Python unter demselben Namen den Ordner providers/ der Provider-Plugins. Der wird
    hier nicht importiert, damit er den Namen nicht für alle anderen belegt.
    """
    modul = sys.modules.get("providers")
    if modul is None:
        try:
            fundstelle = importlib.util.find_spec("providers")
        except (ImportError, ValueError):
            fundstelle = None
        if fundstelle is None or not str(fundstelle.origin or "").endswith("providers.py"):
            return None
        try:
            modul = importlib.import_module("providers")
        except Exception:  # noqa: BLE001 – z. B. ohne Omegas config-Modul
            return None
    return modul if isinstance(getattr(modul, "_llmProviderRegistry", None), dict) else None


_Basis = getattr(_omega_providers(), "LLMProvider", object)

SCHEMA = 1
NOTIZ_WERKZEUG = "notiz"
KEIN_MENSCH = "NO NEW USER INPUT"  # so markiert src/loop.metta Zyklen ohne neue Nachricht
VERBRAUCH = "[LLM_USAGE]"  # Logzeile aus providers/lib_llm_ext.py
LEERLAUF_SEKUNDEN = 120  # nur ohne Herzschlag: so lange Pause gilt als Leerlauf
NOTIZ_ZEICHEN = 2000
STANDARD_ZEICHEN = 300
STANDARD_TAGE = 90

# Listenpreise der Claude-API in US-Dollar je Million Tokens (Eingabe, Ausgabe), Stand 10.12.2026,
# https://platform.claude.com/docs/en/about-claude/pricing – ohne Cache-, Batch- und Fast-Mode-Tarife.
# Andere Modelle oder eigene Preise: Einstellung protokollPreise.
PREISE = {
    "claude-fable-5-2": (8.0, 40.0),
    "claude-mythos-5-2": (8.0, 40.0),
    "claude-fable-5-1": (10.0, 50.0),
    "claude-mythos-5-1": (10.0, 50.0),
    "claude-fable-5": (10.0, 50.0),
    "claude-mythos-5": (10.0, 50.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-opus-5": (5.0, 25.0),
    "claude-opus-4-8": (5.0, 25.0),
    "claude-opus-4-7": (5.0, 25.0),
    "claude-opus-4-6": (5.0, 25.0),
    "claude-opus-4-5": (5.0, 25.0),
    "claude-opus-4-1": (15.0, 75.0),
    "claude-opus-4": (15.0, 75.0),
    "claude-sonnet-5-5": (2.0, 10.0),
    "claude-sonnet-5": (2.0, 10.0),
    "claude-sonnet-4-6": (3.0, 15.0),
    "claude-sonnet-4-5": (3.0, 15.0),
    "claude-sonnet-4": (3.0, 15.0),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.0, 5.0),
}
HAIKU_55 = "claude-haiku-5-5"
HAIKU_55_LANG = (0.50, 2.50)  # Claude Haiku 5.5 bei Prompts über 100.000 Tokens
HAIKU_55_SCHWELLE = 100_000

AUSLOESER = {"human": "Nachricht", "wake": "Weckruf im Leerlauf", "start": "Start", "auto": "Folgezyklus"}
URSACHEN = (("human", "Nachrichten"), ("wake", "Weckrufe im Leerlauf"), ("start", "Start des Agenten"))


class _Zustand:
    def __init__(self):
        self.aktiv = False  # mindestens ein Provider ist eingehüllt
        self.horcher = None
        self.iteration = None
        self.schlag_gesehen = False
        self.schlaege_seit_aufruf = 0
        self.aufrufe = 0
        self.episode = None  # Startzeit der laufenden Episode
        self.ursache = None  # ihr Auslöser: human, wake oder start
        self.letztes_ende = None
        self.verbrauch = None  # zuletzt mitgelesene [LLM_USAGE]-Zeile
        self.gewarnt = False
        self.aufgeraeumt = None


_z = _Zustand()
_sperre = threading.Lock()


# ---------------------------------------------------------------------------
# Einstellungen


def _text(wert) -> str:
    """MeTTa übergibt Symbole und Zeichenketten; beides als schlichten Text behandeln."""
    return str(wert if wert is not None else "").strip().strip('"')


def schalter(wert) -> bool:
    """an/aus aus config.yaml, OMEGA_<name> oder der Kommandozeile."""
    return _text(wert).lower() in ("an", "true", "1", "ja", "on", "yes")


def _konfig(schluessel, standard):
    try:
        from config import config_get_by_key

        wert = config_get_by_key(schluessel, standard)
    except Exception:  # noqa: BLE001 – ohne Omega (Kommandozeile, Tests)
        wert = os.environ.get(f"OMEGA_{schluessel}", standard)
    return standard if wert is None else wert


def _ganzzahl(wert, standard: int) -> int:
    try:
        return int(float(_text(wert)))
    except (TypeError, ValueError):
        return standard


def _ordner() -> str:
    """<memoryDirectory>/protokoll. Der Standard ist derselbe wie in src/loop.metta (<Repo>/memory): Omegas
    Konfiguration merkt sich den ersten abgefragten Wert, und ein anderer würde ihn für alle verstellen."""
    standard = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "memory")
    return os.path.join(os.path.abspath(_text(_konfig("memoryDirectory", standard)) or standard), "protokoll")


def _zeichen() -> int:
    return max(0, _ganzzahl(_konfig("protokollZeichen", STANDARD_ZEICHEN), STANDARD_ZEICHEN))


def eigene_preise(angabe) -> dict:
    """„modell=eingabe/ausgabe, …“ in US-Dollar je Million Tokens; Unlesbares wird übergangen."""
    preise = {}
    for teil in _text(angabe).replace(";", ",").split(","):
        if not teil.strip():
            continue
        try:
            name, werte = teil.split("=", 1)
            eingabe, ausgabe = werte.split("/", 1)
            preise[name.strip().lower()] = (float(eingabe), float(ausgabe))
        except ValueError:
            logger.warning("protokollPreise: „%s“ ist nicht als modell=eingabe/ausgabe lesbar", teil.strip())
    return preise


def preis(modell, eingabe_tokens=0, eigene=None):
    """(Eingabe, Ausgabe) in US-Dollar je Million Tokens oder None, wenn das Modell unbekannt ist."""
    name = _text(modell).lower()
    if eigene and name in eigene:
        return eigene[name]
    kopf, _, datum = name.rpartition("-")
    if name not in PREISE and len(datum) == 8 and datum.isdigit():  # z. B. claude-haiku-4-5-20251001
        name = kopf
    if name == HAIKU_55 and (eingabe_tokens or 0) > HAIKU_55_SCHWELLE:
        return HAIKU_55_LANG
    return PREISE.get(name)


def kosten(modell, eingabe_tokens, ausgabe_tokens, eigene=None):
    """Geschätzte Kosten eines Aufrufs in US-Dollar; None ohne Preis oder ohne Token-Zahlen."""
    satz = preis(modell, eingabe_tokens, eigene)
    if satz is None or eingabe_tokens is None or ausgabe_tokens is None:
        return None
    return round((eingabe_tokens * satz[0] + ausgabe_tokens * satz[1]) / 1_000_000, 6)


# ---------------------------------------------------------------------------
# Mitlesen


_FELD = re.compile(r"(\w+)=(\S+)")


def lies_verbrauch(zeile: str) -> dict:
    """Die Felder einer [LLM_USAGE]-Zeile; Chat-Completions und Responses-API heißen verschieden."""
    felder = dict(_FELD.findall(zeile))

    def zahl(*namen):
        for name in namen:
            if felder.get(name, "").isdigit():
                return int(felder[name])
        return None

    def wort(*namen):
        for name in namen:
            if felder.get(name) not in (None, "None"):
                return felder[name]
        return None

    return {
        "provider": wort("provider"),
        "model": wort("model"),
        "input_tokens": zahl("prompt_tokens", "input_tokens"),
        "output_tokens": zahl("completion_tokens", "output_tokens"),
        "cached_tokens": zahl("cached_tokens"),
        "reasoning_tokens": zahl("reasoning_tokens"),
        "finish": wort("finish_reason", "incomplete_reason", "status"),
    }


class _Horcher(logging.Handler):
    """Merkt sich die letzte [LLM_USAGE]-Zeile. Sie fällt im selben Thread an wie der Aufruf."""

    def emit(self, record):
        try:
            text = record.getMessage()
            if VERBRAUCH in text:
                _z.verbrauch = lies_verbrauch(text)
        except Exception:  # noqa: BLE001 – ein Logging-Handler darf nie werfen
            pass


def _horche():
    if _z.horcher is None:
        _z.horcher = _Horcher()
    wurzel = logging.getLogger()
    if _z.horcher not in wurzel.handlers:  # auch nach einer neuen Logging-Konfiguration
        wurzel.addHandler(_z.horcher)


def _stempel(zeit: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(zeit))


def _kurz(text, grenze: int) -> str:
    text = str(text if text is not None else "")
    return text if len(text) <= grenze else text[: max(0, grenze - 1)] + "…"


def _nachrichten(request, rolle: str) -> list:
    return [m for m in (getattr(request, "messages", None) or []) if getattr(m, "role", None) == rolle]


def _vorher(request, jetzt: float) -> dict:
    """Vor dem Aufruf: Auslöser bestimmen und merken, was von der Anfrage ins Protokoll soll."""
    nutzer = _nachrichten(request, "user")
    letzte = str(getattr(nutzer[-1], "content", "") or "") if nutzer else ""
    mensch = bool(letzte.strip()) and KEIN_MENSCH not in letzte
    if _z.schlag_gesehen:
        leerlauf = _z.schlaege_seit_aufruf >= 2  # mindestens eine Runde ohne LLM-Aufruf
    else:
        leerlauf = _z.letztes_ende is not None and jetzt - _z.letztes_ende >= LEERLAUF_SEKUNDEN
    if mensch:
        ausloeser = "human"
    elif _z.aufrufe == 0:
        ausloeser = "start"
    elif leerlauf:
        ausloeser = "wake"
    else:
        ausloeser = "auto"
    if ausloeser != "auto":
        _z.episode, _z.ursache = _stempel(jetzt), ausloeser
    _z.aufrufe += 1
    _z.schlaege_seit_aufruf = 0
    _z.verbrauch = None
    system = _nachrichten(request, "system")
    return {
        "zeit": jetzt,
        "ausloeser": ausloeser,
        "nachricht": letzte if mensch else "",
        "system_zeichen": sum(len(str(getattr(m, "content", "") or "")) for m in system),
        "rueckgabe_zeichen": sum(len(str(getattr(m, "content", "") or "")) for m in _nachrichten(request, "tool")),
    }


def _aufrufe(antwort, grenze: int):
    """Werkzeug-Aufrufe der Antwort und der Text der Notizen darunter."""
    liste, notizen = [], []
    for aufruf in getattr(antwort, "calls", None) or []:
        argumente = getattr(aufruf, "arguments", None)
        argumente = argumente if isinstance(argumente, dict) else {}
        eintrag = {"name": str(getattr(aufruf, "name", ""))}
        if eintrag["name"] == NOTIZ_WERKZEUG:
            notizen.extend(str(wert) for wert in argumente.values() if str(wert).strip())
        elif grenze > 0 and argumente:
            eintrag["args"] = {str(k): _kurz(v, grenze) for k, v in argumente.items()}
        if getattr(aufruf, "error", None):
            eintrag["error"] = _kurz(aufruf.error, 300)
        liste.append(eintrag)
    return liste, _kurz("\n".join(notizen), NOTIZ_ZEICHEN)


def _eintrag(kennung: str, vorher: dict, antwort, fehler, ende: float) -> dict:
    verbrauch = _z.verbrauch or {}
    grenze = _zeichen()
    modell = verbrauch.get("model")  # nicht aus der Konfiguration lesen: das legte dort einen Standardwert fest
    eingabe, ausgabe = verbrauch.get("input_tokens"), verbrauch.get("output_tokens")
    aufrufe, notiz = _aufrufe(antwort, grenze)
    eintrag = {
        "v": SCHEMA,
        "ts": _stempel(vorher["zeit"]),
        "iteration": _z.iteration,
        "trigger": vorher["ausloeser"],
        "cause": _z.ursache,
        "episode": _z.episode,
        "provider": kennung,
        "model": modell,
        "input_tokens": eingabe,
        "output_tokens": ausgabe,
        "cost_usd": kosten(modell, eingabe, ausgabe, eigene_preise(_konfig("protokollPreise", ""))),
        "seconds": round(ende - vorher["zeit"], 2),
        "system_chars": vorher["system_zeichen"],
        "feedback_chars": vorher["rueckgabe_zeichen"],
        "calls": aufrufe,
    }
    for name in ("cached_tokens", "reasoning_tokens", "finish"):
        if verbrauch.get(name) is not None:
            eintrag[name] = verbrauch[name]
    if vorher["nachricht"] and grenze > 0:
        eintrag["message"] = _kurz(vorher["nachricht"], grenze)
    if notiz:
        eintrag["note"] = notiz
    if getattr(antwort, "output_limit_reached", False):
        eintrag["limit"] = True
    meldung = fehler if fehler is not None else getattr(antwort, "error", None)
    if meldung:
        eintrag["error"] = _kurz(meldung, 300)
    return eintrag


def _schreibe(eintrag: dict) -> None:
    ordner = _ordner()
    with _sperre:
        os.makedirs(ordner, exist_ok=True)
        with open(os.path.join(ordner, eintrag["ts"][:10] + ".jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(eintrag, ensure_ascii=False, separators=(",", ":")) + "\n")


def _sicher(funktion, *argumente):
    """Mitschreiben ohne Risiko für die Schleife: ein Fehler wird einmal gemeldet, dann still übergangen."""
    try:
        return funktion(*argumente)
    except Exception as fehler:  # noqa: BLE001
        if not _z.gewarnt:
            _z.gewarnt = True
            logger.warning("Protokoll: Mitschreiben fehlgeschlagen (%s: %s); der Agent läuft weiter",
                           type(fehler).__name__, fehler)
        return None


class ProtokollProvider(_Basis):
    """Hülle um einen LLM-Provider: reicht alles durch und schreibt je Aufruf eine Protokollzeile."""

    def __init__(self, innen, kennung: str):
        self._innen = innen
        self._kennung = str(kennung)

    def start(self) -> None:
        return self._innen.start()

    def stop(self) -> None:
        return self._innen.stop()

    def chat(self, request):
        vorher = _sicher(self._vor, request)
        try:
            antwort = self._innen.chat(request)
        except BaseException as fehler:
            _sicher(self._nach, vorher, None, f"{type(fehler).__name__}: {fehler}")
            raise
        _sicher(self._nach, vorher, antwort, None)
        return antwort

    def _vor(self, request):
        _horche()
        return _vorher(request, time.time())

    def _nach(self, vorher, antwort, fehler) -> None:
        ende = time.time()
        _z.letztes_ende = ende
        if vorher is not None:
            _schreibe(_eintrag(self._kennung, vorher, antwort, fehler, ende))

    def __getattr__(self, name):  # z. B. .delegate: alles Weitere beantwortet der eigentliche Provider
        if name.startswith("__") or "_innen" not in self.__dict__:
            raise AttributeError(name)
        return getattr(self._innen, name)


# ---------------------------------------------------------------------------
# Aufrufe aus protokoll.metta


def _huelle_ein() -> list:
    """Jeden registrierten Provider einhüllen, der es noch nicht ist; gibt die Kennungen aller Provider zurück."""
    omega = _omega_providers()
    if omega is None:
        return []
    register = omega._llmProviderRegistry
    for kennung, anbieter in list(register.items()):
        if not isinstance(anbieter, ProtokollProvider):
            register[kennung] = ProtokollProvider(anbieter, kennung)
    laufend = getattr(omega, "_llmprovider", None)
    if laufend is not None and not isinstance(laufend, ProtokollProvider):  # wurde vor dem Einhüllen gestartet
        for huelle in register.values():
            if getattr(huelle, "_innen", None) is laufend:
                omega._llmprovider = huelle
    _z.aktiv = bool(register)
    return sorted(register)


def einrichten() -> str:
    """Beim Laden des Plugins: alle bis dahin registrierten Provider einhüllen, Verbrauch mitlesen."""
    if _omega_providers() is None:
        logger.error("Protokoll: Omegas Provider-Register nicht gefunden; es wird nichts mitgeschrieben")
        return "ohne-provider"
    kennungen = _huelle_ein()
    _horche()
    _sicher(aufraeumen)
    logger.info("Protokoll: schreibt nach %s; Provider: %s", _ordner(), ", ".join(kennungen) or "keiner")
    return "aktiv" if _z.aktiv else "ohne-provider"


def herzschlag(iteration=None) -> bool:
    """Zu Beginn jeder Schleifenrunde. Zwei Schläge ohne LLM-Aufruf dazwischen heißen: Es war Leerlauf."""
    try:
        _z.iteration = int(float(_text(iteration)))
    except (TypeError, ValueError):
        pass
    _z.schlag_gesehen = True
    _z.schlaege_seit_aufruf += 1
    _sicher(_huelle_ein)  # auch Provider, die ein später geladenes Plugin registriert oder ersetzt hat
    if _z.aufgeraeumt != date.today():
        _sicher(aufraeumen)
    return True


def notiz(text) -> str:
    """Werkzeug `notiz`. Der Text steht schon in der Protokollzeile des Zyklus, in dem der Agent es aufruft."""
    inhalt = _text(text)
    if not inhalt:
        return "NOTIZ-LEER"
    if not _z.aktiv:  # kein Provider eingehüllt: die Notiz trotzdem behalten
        jetzt = time.time()
        _sicher(_schreibe, {"v": SCHEMA, "ts": _stempel(jetzt), "iteration": _z.iteration, "trigger": "note",
                            "cause": _z.ursache, "episode": _z.episode, "calls": [],
                            "note": _kurz(inhalt, NOTIZ_ZEICHEN)})
    return "NOTIZ-GESPEICHERT"


def prompt_text() -> str:
    """Regel im Prompt. Kurz gehalten: Sie wird in jedem Zyklus mitgeschickt."""
    return (
        f"PROTOKOLL: Deine Zyklen werden für den Besitzer protokolliert. Halte mit {NOTIZ_WERKZEUG} in ein bis vier "
        "Sätzen fest, was du herausgefunden hast und was du deshalb tust: vor jeder Antwort an einen Menschen und "
        "am Ende einer eigenen Arbeit über mehrere Zyklen. Keine Notiz, wenn nichts Neues passiert ist. "
        f"{NOTIZ_WERKZEUG} ersetzt weder pin noch remember."
    )


def aufraeumen(ordner=None, tage=None, heute=None) -> int:
    """Tagesdateien löschen, die älter als protokollTage sind (0 = nie löschen). Gibt die Anzahl zurück."""
    heute = heute or date.today()
    _z.aufgeraeumt = heute
    tage = _ganzzahl(_konfig("protokollTage", STANDARD_TAGE), STANDARD_TAGE) if tage is None else int(tage)
    ordner = ordner or _ordner()
    if tage <= 0 or not os.path.isdir(ordner):
        return 0
    grenze, geloescht = heute - timedelta(days=tage), 0
    for name in os.listdir(ordner):
        treffer = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\.jsonl", name)
        if not treffer:
            continue
        try:
            alt = date.fromisoformat(treffer.group(1)) < grenze
        except ValueError:
            continue
        if alt:
            os.remove(os.path.join(ordner, name))
            geloescht += 1
    return geloescht


# ---------------------------------------------------------------------------
# Auswerten


def _zahl(n) -> str:
    return f"{int(n):,}".replace(",", ".")


def _dollar(betrag) -> str:
    return f"{betrag:.2f}".replace(".", ",") + " $"


def _mehrzahl(n: int, eins: str, viele: str) -> str:
    return f"{_zahl(n)} {eins if n == 1 else viele}"


def lies_tag(tag: str, ordner=None) -> list:
    """Alle lesbaren Zeilen eines Tages (JJJJ-MM-TT); eine fehlende Datei ergibt eine leere Liste."""
    pfad = os.path.join(ordner or _ordner(), f"{tag}.jsonl")
    zeilen = []
    if not os.path.isfile(pfad):
        return zeilen
    with open(pfad, encoding="utf-8", errors="replace") as f:
        for zeile in f:
            try:
                eintrag = json.loads(zeile)
            except ValueError:
                continue
            if isinstance(eintrag, dict):
                zeilen.append(eintrag)
    return zeilen


def vorhandene_tage(ordner=None) -> list:
    ordner = ordner or _ordner()
    if not os.path.isdir(ordner):
        return []
    return sorted(n[:10] for n in os.listdir(ordner) if re.fullmatch(r"\d{4}-\d{2}-\d{2}\.jsonl", n))


def _tag(angabe, heute=None):
    """heute, gestern, JJJJ-MM-TT oder TT.MM.JJJJ → JJJJ-MM-TT; None, wenn nichts davon passt."""
    heute = heute or date.today()
    wort = _text(angabe).lower()
    if wort in ("", "heute", "today"):
        return heute.isoformat()
    if wort in ("gestern", "yesterday"):
        return (heute - timedelta(days=1)).isoformat()
    for muster in ("%Y-%m-%d", "%d.%m.%Y"):
        try:
            return datetime.strptime(wort, muster).date().isoformat()
        except ValueError:
            pass
    return None


def summe(eintraege: list) -> dict:
    """Zyklen, Tokens und Kosten einer Liste von Protokollzeilen."""
    zyklen = [e for e in eintraege if e.get("trigger") != "note"]
    return {
        "zyklen": len(zyklen),
        "eingabe": sum(e.get("input_tokens") or 0 for e in zyklen),
        "ausgabe": sum(e.get("output_tokens") or 0 for e in zyklen),
        "kosten": sum(e.get("cost_usd") or 0 for e in zyklen),
        "ohne_preis": sum(1 for e in zyklen if e.get("cost_usd") is None),
    }


def episoden(eintraege: list) -> list:
    """Zyklen nach Episode gruppiert, in der Reihenfolge ihres ersten Zyklus.

    Eine Episode beginnt mit einer Nachricht, einem Weckruf oder dem Start des Agenten und umfasst alle
    Folgezyklen bis zum nächsten solchen Auslöser.
    """
    gruppen = {}
    for eintrag in eintraege:
        if eintrag.get("trigger") == "note":
            continue
        schluessel = eintrag.get("episode") or eintrag.get("ts")
        gruppe = gruppen.setdefault(schluessel, {"start": str(schluessel), "ursache": eintrag.get("cause") or "?",
                                                 "eintraege": []})
        gruppe["eintraege"].append(eintrag)
    return list(gruppen.values())


def _uhrzeit(stempel, datum: str) -> str:
    stempel = str(stempel or "")
    return ("" if stempel[:10] == datum else "Vortag ") + stempel[11:19]


def bericht(tag="", details="aus", ordner=None, heute=None) -> str:
    """Zusammenfassung eines Tages. Mit details=an stehen Nachrichtenanfänge und Notizen dabei."""
    datum = _tag(tag, heute)
    if datum is None:
        return f"Unbekannter Tag „{_text(tag)}“. Möglich: heute, gestern oder ein Datum wie 2026-12-10."
    eintraege = lies_tag(datum, ordner)
    if not eintraege:
        vorhanden = vorhandene_tage(ordner)
        zusatz = (f" Vorhanden: {vorhanden[0]} bis {vorhanden[-1]} ({_mehrzahl(len(vorhanden), 'Tag', 'Tage')})."
                  if vorhanden else "")
        return f"Für {datum} gibt es kein Protokoll.{zusatz}"
    mit_details = schalter(details)
    gesamt = summe(eintraege)
    schnitt = f", im Schnitt {_zahl(gesamt['eingabe'] / gesamt['zyklen'])} je Zyklus" if gesamt["zyklen"] else ""
    zeilen = [
        f"Protokoll {datum}: {_mehrzahl(gesamt['zyklen'], 'Zyklus', 'Zyklen')}, {_zahl(gesamt['eingabe'])} "
        f"Eingabe-Tokens{schnitt}, {_zahl(gesamt['ausgabe'])} Ausgabe-Tokens, rund {_dollar(gesamt['kosten'])}."
    ]
    if gesamt["ohne_preis"]:
        zeilen.append(f"Für {_mehrzahl(gesamt['ohne_preis'], 'Zyklus', 'Zyklen')} fehlt ein Preis oder die "
                      "Token-Zahl (Einstellung protokollPreise); sie zählen mit 0 $.")
    gruppen = episoden(eintraege)
    zeilen.append("Nach Auslöser:")
    for ursache, name in URSACHEN + (("?", "Ohne bekannten Auslöser"),):
        passende = [g for g in gruppen if g["ursache"] == ursache]
        if passende:
            teil = summe([e for g in passende for e in g["eintraege"]])
            zeilen.append(f"- {name}: {_mehrzahl(len(passende), 'Episode', 'Episoden')}, "
                          f"{_mehrzahl(teil['zyklen'], 'Zyklus', 'Zyklen')}, {_dollar(teil['kosten'])}")
    zeilen.append("Teuerste Episoden:")
    for gruppe in sorted(gruppen, key=lambda g: (-summe(g["eintraege"])["kosten"], g["start"]))[:5]:
        teil = summe(gruppe["eintraege"])
        zeilen.append(f"- {_uhrzeit(gruppe['start'], datum)} {AUSLOESER.get(gruppe['ursache'], 'Zyklen')}: "
                      f"{_mehrzahl(teil['zyklen'], 'Zyklus', 'Zyklen')}, "
                      f"{_zahl(teil['eingabe'] + teil['ausgabe'])} Tokens, {_dollar(teil['kosten'])}")
        if mit_details:
            nachricht = next((e["message"] for e in gruppe["eintraege"] if e.get("message")), "")
            if nachricht:
                zeilen.append(f"  Nachricht: {_kurz(nachricht, 160)}")
            for eintrag in gruppe["eintraege"]:
                if eintrag.get("note"):
                    zeilen.append(f"  Notiz {str(eintrag.get('ts', ''))[11:16]}: {_kurz(eintrag['note'], 400)}")
    if mit_details:
        for eintrag in eintraege:
            if eintrag.get("trigger") == "note" and eintrag.get("note"):
                zeilen.append(f"Notiz ohne Zyklus {str(eintrag.get('ts', ''))[11:16]}: {_kurz(eintrag['note'], 400)}")
    werkzeuge = {}
    for eintrag in eintraege:
        for aufruf in eintrag.get("calls") or []:
            werkzeuge[aufruf.get("name")] = werkzeuge.get(aufruf.get("name"), 0) + 1
    if werkzeuge:
        haeufig = sorted(werkzeuge.items(), key=lambda paar: (-paar[1], str(paar[0])))[:8]
        zeilen.append("Werkzeuge: " + ", ".join(f"{name} {_zahl(anzahl)}" for name, anzahl in haeufig))
    zeilen.append("Kosten sind Schätzungen aus Tokens mal Listenpreis.")
    return "\n".join(zeilen)


def tage(ordner=None) -> str:
    """Eine Zeile je vorhandenem Tag: Zyklen, Nachrichten, Tokens, Kosten."""
    zeilen = []
    for tag in vorhandene_tage(ordner):
        eintraege = lies_tag(tag, ordner)
        teil = summe(eintraege)
        nachrichten = sum(1 for e in eintraege if e.get("trigger") == "human")
        zeilen.append(f"{tag}  {teil['zyklen']:5d} Zyklen  {nachrichten:4d} Nachrichten  "
                      f"{teil['eingabe']:11d} Eingabe  {teil['ausgabe']:9d} Ausgabe  {teil['kosten']:8.2f} $")
    return "\n".join(zeilen) or "Noch kein Protokoll vorhanden."


def _haupt(argumente: list) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="protokoll.py", description="Protokoll des Omega-Agenten auswerten")
    parser.add_argument("befehl", choices=("bericht", "tage"))
    parser.add_argument("tag", nargs="?", default="heute", help="heute, gestern oder JJJJ-MM-TT (nur bericht)")
    parser.add_argument("--ordner", default=None, help="Ordner mit den Tagesdateien (Standard: memory/protokoll)")
    parser.add_argument("--details", action="store_true", help="Nachrichtenanfänge und Notizen zeigen")
    wahl = parser.parse_args(argumente)
    if wahl.befehl == "tage":
        print(tage(wahl.ordner))
    else:
        print(bericht(wahl.tag, "an" if wahl.details else "aus", wahl.ordner))
    return 0


if __name__ == "__main__":
    sys.exit(_haupt(sys.argv[1:]))
