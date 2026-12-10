#!/usr/bin/env python3
"""Kontaktformular der Vereinswebsite → Telegram-Gruppe des Vorstands.

Kleiner Dienst ohne Abhängigkeiten (nur Python-Standardbibliothek). Läuft auf dem Bot-Server hinter Caddy
(https://kontakt.tsc-synchron.de → 127.0.0.1:8090). Die Website ist rein statisch und schickt das Formular hierher.

  POST /nachricht   Formular (application/x-www-form-urlencoded). Mit „Accept: application/json“ (Skript auf
                    der Website) antwortet er mit JSON, sonst mit einer kleinen HTML-Seite (ohne JavaScript).
  GET  /status      {"ok": true} – zum Prüfen, ob der Dienst läuft.

  python3 kontakt.py --gruppen-id   zeigt die Telegram-Gruppen, in denen der Bot zuletzt hinzugefügt wurde oder
                                    einen Befehl wie /start bekam, mit ihrer ID (für KONTAKT_CHAT). Vorher den
                                    Bot-Container kurz anhalten, sonst holt Omega die Nachrichten ab.

Datenschutz: Die Nachricht wird nur an die Telegram-Gruppe weitergereicht und nirgends gespeichert. Das Log
enthält weder Inhalte noch IP-Adressen. Die Begrenzung pro Absender hält IP-Adressen höchstens eine Stunde im
Arbeitsspeicher.

Einstellungen (Umgebung, auf dem Server in /etc/tsc-kontakt.env):
  TG_BOT_TOKEN      Telegram-Token des Vereins-Bots (derselbe wie für Omega)
  KONTAKT_CHAT      ID der Vorstandsgruppe in Telegram (beginnt mit -100)
  KONTAKT_ORIGINS   erlaubte Herkunft des Formulars, durch Komma getrennt
                    (Standard: https://www.tsc-synchron.de,https://tsc-synchron.de)
  KONTAKT_ZURUECK   Rücksprung-Link ohne JavaScript (Standard: https://www.tsc-synchron.de/kontakt/)
  KONTAKT_ADRESSE   E-Mail-Adresse als Ausweg bei Fehlern (Standard: info@tsc-synchron.com)
  KONTAKT_HOST / KONTAKT_PORT   Standard 127.0.0.1 / 8090
  TELEGRAM_API      Standard https://api.telegram.org (für Tests umstellbar)
"""

import html
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANLIEGEN = (
    "Probetraining",
    "Mitgliedschaft & Beiträge",
    "Tanzpartys & Termine",
    "Angebote auf Anfrage",
    "Bitte um Rückruf",
    "Alles andere",
)
GRENZEN = {"name": 100, "antwort": 150, "nachricht": 3000}
MAX_BYTES = 16 * 1024
MINDEST_SEKUNDEN = 3  # schneller ausgefüllt = Maschine
PRO_ABSENDER_STUNDE = 5
GESAMT_STUNDE = 40

log = logging.getLogger("tsc-kontakt")


class Fehler(Exception):
    def __init__(self, status: int, text: str):
        super().__init__(text)
        self.status = status
        self.text = text


def _einstellung(name, standard=""):
    return os.environ.get(name, standard).strip()


def erlaubte_herkunft() -> set:
    roh = _einstellung("KONTAKT_ORIGINS", "https://www.tsc-synchron.de,https://tsc-synchron.de")
    return {o.strip().rstrip("/") for o in roh.split(",") if o.strip()}


# ---------------------------------------------------------------------------
# Prüfen und Formatieren (ohne Netz, getestet)

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
TELEFON = re.compile(r"^\+?[0-9 ()/\-]{6,25}$")


def _sauber(wert: str) -> str:
    # Steuerzeichen außer Zeilenumbruch entfernen, Zeilenumbrüche vereinheitlichen
    wert = wert.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(z for z in wert if z == "\n" or z == "\t" or ord(z) >= 32).strip()


def pruefe(felder: dict, jetzt: float) -> dict:
    """Gibt die bereinigten Felder zurück; wirft Fehler mit einer Meldung für den Absender.
    Fallen für Maschinen (ausgefülltes Fallenfeld, zu schnell) ergeben {"falle": True}: Der Absender bekommt
    dann trotzdem „gesendet“ zu sehen, es wird aber nichts weitergeleitet."""
    f = {k: _sauber(str(felder.get(k, ""))) for k in ("name", "antwort", "anliegen", "nachricht", "einwilligung", "website", "t")}
    if f["website"]:
        return {"falle": True}
    if f["t"]:
        try:
            if jetzt - int(f["t"]) / 1000 < MINDEST_SEKUNDEN:
                return {"falle": True}
        except ValueError:
            return {"falle": True}
    f["name"] = " ".join(f["name"].split())
    f["antwort"] = " ".join(f["antwort"].split())
    if not f["name"]:
        raise Fehler(400, "Bitte geben Sie Ihren Namen an.")
    if not f["antwort"]:
        raise Fehler(400, "Bitte geben Sie eine E-Mail-Adresse oder Telefonnummer für die Antwort an.")
    if not (EMAIL.match(f["antwort"]) or TELEFON.match(f["antwort"])):
        raise Fehler(400, "Bitte prüfen Sie die E-Mail-Adresse oder Telefonnummer.")
    if not f["nachricht"]:
        raise Fehler(400, "Bitte schreiben Sie uns Ihre Nachricht.")
    for feld, grenze in GRENZEN.items():
        if len(f[feld]) > grenze:
            raise Fehler(400, f"Der Text ist zu lang (höchstens {grenze} Zeichen).")
    if f["anliegen"] not in ANLIEGEN:
        f["anliegen"] = "Alles andere"
    if f["einwilligung"] != "ja":
        raise Fehler(400, "Bitte bestätigen Sie den Hinweis zum Datenschutz.")
    return {"name": f["name"], "antwort": f["antwort"], "anliegen": f["anliegen"], "nachricht": f["nachricht"]}


def telegramtext(n: dict) -> str:
    art = "E-Mail" if "@" in n["antwort"] else "Telefon"
    return (
        f"Kontaktformular · {n['anliegen']}\n"
        f"Von: {n['name']}\n"
        f"Antwort per {art}: {n['antwort']}\n\n"
        f"{n['nachricht']}\n\n"
        "— Bitte direkt antworten. Über tsc-synchron.de gesendet, dort nicht gespeichert."
    )


class Begrenzung:
    """Höchstens n Nachrichten pro Absender und insgesamt pro Stunde (nur im Arbeitsspeicher)."""

    def __init__(self, pro_absender=PRO_ABSENDER_STUNDE, gesamt=GESAMT_STUNDE, fenster=3600):
        self.pro_absender, self.gesamt, self.fenster = pro_absender, gesamt, fenster
        self._lock = threading.Lock()
        self._zeiten = {}
        self._alle = []

    def erlaubt(self, absender: str, jetzt: float) -> bool:
        with self._lock:
            grenze = jetzt - self.fenster
            self._alle = [t for t in self._alle if t > grenze]
            for k in list(self._zeiten):
                self._zeiten[k] = [t for t in self._zeiten[k] if t > grenze]
                if not self._zeiten[k]:
                    del self._zeiten[k]
            eigene = self._zeiten.setdefault(absender, [])
            if len(eigene) >= self.pro_absender or len(self._alle) >= self.gesamt:
                return False
            eigene.append(jetzt)
            self._alle.append(jetzt)
            return True


def an_telegram(text: str) -> bool:
    token, chat = _einstellung("TG_BOT_TOKEN"), _einstellung("KONTAKT_CHAT")
    if not token or not chat:
        log.error("TG_BOT_TOKEN oder KONTAKT_CHAT fehlt")
        return False
    api = _einstellung("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
    daten = urllib.parse.urlencode({"chat_id": chat, "text": text, "disable_web_page_preview": "true"}).encode()
    try:
        with urllib.request.urlopen(f"{api}/bot{token}/sendMessage", data=daten, timeout=15) as antwort:
            return bool(json.load(antwort).get("ok"))
    except (urllib.error.URLError, OSError, ValueError) as fehler:
        log.error("Telegram nicht erreicht: %s", type(fehler).__name__)
        return False


# ---------------------------------------------------------------------------
# HTTP

SEITE = """<!doctype html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex"><title>{titel} – TSC Synchron Chemnitz</title>
<style>body{{font:1.0625rem/1.6 system-ui,sans-serif;max-width:34rem;margin:4rem auto;padding:0 1rem;color:#1a1a1a;background:#fff}}a{{color:inherit}}</style>
</head><body><h1>{titel}</h1><p>{text}</p><p><a href="{zurueck}">Zurück zur Website</a></p></body></html>"""


class Anfrage(BaseHTTPRequestHandler):
    server_version = "tsc-kontakt"
    sys_version = ""
    begrenzung = Begrenzung()
    sender = staticmethod(an_telegram)

    def log_message(self, format, *args):  # noqa: A002 – kein Zugriffslog (IP-Adressen)
        pass

    # -- Hilfen
    def _herkunft(self):
        o = (self.headers.get("Origin") or "").rstrip("/")
        return o, (not o or o in erlaubte_herkunft())

    def _absender(self) -> str:
        peer = self.client_address[0]
        weiter = self.headers.get("X-Forwarded-For", "")
        if peer in ("127.0.0.1", "::1") and weiter:
            return weiter.split(",")[-1].strip()
        return peer

    def _will_json(self) -> bool:
        return "application/json" in (self.headers.get("Accept") or "")

    def _antworte(self, status: int, ok: bool, text: str):
        origin, erlaubt = self._herkunft()
        if self._will_json():
            koerper = json.dumps({"ok": ok, "text": text}, ensure_ascii=False).encode()
            art = "application/json; charset=utf-8"
        else:
            zurueck = html.escape(_einstellung("KONTAKT_ZURUECK", "https://www.tsc-synchron.de/kontakt/"))
            titel = "Danke für Ihre Nachricht" if ok else "Nachricht nicht gesendet"
            koerper = SEITE.format(titel=titel, text=html.escape(text), zurueck=zurueck).encode()
            art = "text/html; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", art)
        self.send_header("Content-Length", str(len(koerper)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if origin and erlaubt:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(koerper)

    # -- Wege
    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] == "/status":
            self._json_status()
        else:
            self.send_error(404)

    def _json_status(self):
        koerper = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(koerper)))
        self.end_headers()
        self.wfile.write(koerper)

    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] != "/nachricht":
            self.send_error(404)
            return
        adresse = _einstellung("KONTAKT_ADRESSE", "info@tsc-synchron.com")
        _, erlaubt = self._herkunft()
        if not erlaubt:
            self._antworte(403, False, "Dieses Formular nimmt nur Nachrichten von der Vereinswebsite an.")
            return
        try:
            laenge = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            laenge = -1
        if laenge < 0 or laenge > MAX_BYTES:
            self._antworte(413, False, "Die Nachricht ist zu lang.")
            return
        roh = self.rfile.read(laenge).decode("utf-8", errors="replace")
        felder = {k: v[0] for k, v in urllib.parse.parse_qs(roh, keep_blank_values=True).items()}
        jetzt = time.time()
        try:
            n = pruefe(felder, jetzt)
        except Fehler as f:
            self._antworte(f.status, False, f.text)
            return
        if n.get("falle"):
            log.info("Nachricht verworfen (Spam-Falle)")
            self._antworte(200, True, "Danke! Ihre Nachricht ist angekommen.")
            return
        if not self.begrenzung.erlaubt(self._absender(), jetzt):
            self._antworte(429, False, f"Gerade kommen zu viele Nachrichten an. Bitte später erneut oder per E-Mail an {adresse}.")
            return
        if not self.sender(telegramtext(n)):
            self._antworte(502, False, f"Die Nachricht konnte gerade nicht zugestellt werden. Bitte schreiben Sie uns an {adresse}.")
            return
        log.info("Nachricht weitergeleitet (%s)", n["anliegen"])
        self._antworte(200, True, "Danke! Ihre Nachricht ist beim Vorstand angekommen. Wir melden uns bei Ihnen.")


def gruppen(updates: list) -> dict:
    """ID → Titel aller Gruppen aus Telegram-Updates (Beitritt des Bots oder Nachricht in der Gruppe)."""
    gefunden = {}
    for u in updates:
        for art in ("message", "my_chat_member", "edited_message"):
            chat = (u.get(art) or {}).get("chat") or {}
            if chat.get("type") in ("group", "supergroup"):
                gefunden[str(chat["id"])] = chat.get("title", "")
    return gefunden


def gruppen_id_anzeigen() -> int:
    token = _einstellung("TG_BOT_TOKEN")
    if not token:
        print("TG_BOT_TOKEN fehlt.")
        return 1
    api = _einstellung("TELEGRAM_API", "https://api.telegram.org").rstrip("/")
    try:
        with urllib.request.urlopen(f"{api}/bot{token}/getUpdates?timeout=0", timeout=20) as antwort:
            daten = json.load(antwort)
    except (urllib.error.URLError, OSError, ValueError) as fehler:
        print(f"Telegram nicht erreicht ({type(fehler).__name__}).")
        return 1
    gefunden = gruppen(daten.get("result") or [])
    if not gefunden:
        print("Keine Gruppe gefunden. Bot zur Vorstandsgruppe hinzufügen, dort /start senden und erneut versuchen.")
        return 1
    for gid, titel in gefunden.items():
        print(f"{gid}  {titel}")
    return 0


def main():
    import sys

    if "--gruppen-id" in sys.argv[1:]:
        raise SystemExit(gruppen_id_anzeigen())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    host = _einstellung("KONTAKT_HOST", "127.0.0.1")
    port = int(_einstellung("KONTAKT_PORT", "8090"))
    if not _einstellung("TG_BOT_TOKEN") or not _einstellung("KONTAKT_CHAT"):
        log.warning("TG_BOT_TOKEN oder KONTAKT_CHAT fehlt – Nachrichten werden abgelehnt")
    log.info("Kontaktformular auf %s:%s, erlaubt: %s", host, port, ", ".join(sorted(erlaubte_herkunft())))
    ThreadingHTTPServer((host, port), Anfrage).serve_forever()


if __name__ == "__main__":
    main()
