#!/usr/bin/env bash
# Richtet den Vereins-Bot des TSC Synchron Chemnitz auf einem frischen Ubuntu-Server ein
# (z. B. Oracle Cloud Free Tier, Ampere/ARM, oder jeder andere Ubuntu-Server 22.04/24.04).
#
#   curl -fsSL https://raw.githubusercontent.com/Erikiss/Omega-TSC-Synchron/main/scripts/tsc-server-einrichten.sh -o einrichten.sh
#   sudo bash einrichten.sh
#
# Was das Skript tut:
#   1. Docker und git installieren (falls nötig), Docker beim Systemstart einschalten
#   2. diesen Fork nach /opt/omega holen bzw. aktualisieren
#   3. das Image omega-tsc bauen (dauert beim ersten Mal 20–40 Minuten)
#   4. die drei Schlüssel verdeckt abfragen (werden nicht angezeigt und nicht im Verlauf gespeichert)
#   5. den Bot als Container omega-verein starten, mit automatischem Neustart nach einem Server-Neustart
#   6. optional das Kontaktformular der Website: Dienst tsc-kontakt (scripts/tsc-kontakt/) hinter Caddy unter
#      https://kontakt.tsc-synchron.de – Nachrichten gehen in die Telegram-Gruppe des Vorstands.
#      Braucht die Gruppen-ID (KONTAKT_CHAT, beginnt mit -100) und den DNS-Eintrag kontakt → dieser Server.
#      Leer lassen = Schritt überspringen; später erneut ausführen und dann eintragen.
# Erneut ausführen = aktualisieren und neu starten (Gedächtnis bleibt erhalten).

set -euo pipefail

NAME="${OMEGA_NAME:-omega-verein}"
ZIEL="${OMEGA_ZIEL:-/opt/omega}"
REPO=https://github.com/Erikiss/Omega-TSC-Synchron.git
IMAGE=omega-tsc

if [[ "$(id -u)" -ne 0 ]]; then
    echo "Bitte mit sudo starten: sudo bash $0" >&2
    exit 1
fi

echo "== 1/6 Docker und git"
if ! command -v docker >/dev/null || ! command -v git >/dev/null; then
    apt-get update -q
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q docker.io git
fi
systemctl enable --now docker >/dev/null 2>&1 || echo "Hinweis: Docker-Dienst nicht über systemctl eingeschaltet." >&2

echo "== 2/6 Omega-Fork nach ${ZIEL}"
if [[ -d "${ZIEL}/.git" ]]; then
    git -C "${ZIEL}" fetch -q origin main
    git -C "${ZIEL}" checkout -q main
    git -C "${ZIEL}" reset -q --hard origin/main
else
    git clone -q --depth 1 "${REPO}" "${ZIEL}"
fi
cd "${ZIEL}"
git log --oneline -1

echo "== 3/6 Image ${IMAGE} bauen (beim ersten Mal 20–40 Minuten, Ausgabe in /var/log/omega-build.log)"
if ! docker build -t "${IMAGE}" . >/var/log/omega-build.log 2>&1; then
    echo "Bau fehlgeschlagen. Letzte Zeilen:" >&2
    tail -30 /var/log/omega-build.log >&2
    exit 1
fi

echo "== 4/6 Schlüssel (Eingabe bleibt unsichtbar, danach Enter)"
frage() {
    local var="$1" text="$2"
    if [[ -z "${!var:-}" ]]; then
        read -r -s -p "${text}: " "${var?}"
        echo
    fi
    if [[ -z "${!var}" ]]; then
        echo "${var} fehlt." >&2
        exit 1
    fi
    export "${var?}"
}
frage TG_BOT_TOKEN      "Telegram-Token des Vereins-Bots (von @BotFather)"
frage TSC_GITHUB_TOKEN  "GitHub-Schlüssel des Bots (B1, beginnt mit github_pat_)"
frage ANTHROPIC_API_KEY "Claude-API-Schlüssel (beginnt mit sk-ant-)"

echo "== 5/6 Bot ${NAME} starten"
OMEGA_NAME="${NAME}" ./scripts/omega start -p Anthropic -t telegram -d "${IMAGE}"
docker update --restart unless-stopped "${NAME}" >/dev/null

sleep "${OMEGA_WARTEN:-20}"
if [[ "$(docker inspect -f '{{.State.Running}}' "${NAME}")" != "true" ]]; then
    echo "Der Container läuft nicht. Log:" >&2
    docker logs --tail 40 "${NAME}" >&2
    exit 1
fi

echo "== 6/6 Kontaktformular (optional)"
KONTAKT_ENV=/etc/tsc-kontakt.env
KONTAKT_DOMAIN="${KONTAKT_DOMAIN:-kontakt.tsc-synchron.de}"
if [[ -z "${KONTAKT_CHAT:-}" && -f "${KONTAKT_ENV}" ]]; then
    KONTAKT_CHAT="$(sed -n 's/^KONTAKT_CHAT=//p' "${KONTAKT_ENV}")"
fi
if [[ -z "${KONTAKT_CHAT:-}" ]]; then
    echo "Für das Kontaktformular: in Telegram eine Vorstandsgruppe anlegen, den Bot hinzufügen und dort /start senden."
    echo "(Nicht /bind senden – der Bot soll in der Vorstandsgruppe nur zustellen, nicht mitlesen.)"
    antwort=""
    read -r -p "Danach Enter drücken – oder s und Enter, um das Kontaktformular jetzt zu überspringen: " antwort || antwort=s
    if [[ "${antwort}" != "s" ]]; then
        docker stop "${NAME}" >/dev/null   # sonst holt der Bot die Nachricht ab, bevor wir sie sehen
        TG_BOT_TOKEN="${TG_BOT_TOKEN}" python3 "${ZIEL}/scripts/tsc-kontakt/kontakt.py" --gruppen-id || true
        docker start "${NAME}" >/dev/null
        read -r -p "ID der Vorstandsgruppe aus der Liste (leer = überspringen): " KONTAKT_CHAT || true
    fi
fi
KONTAKT_STATUS="nicht eingerichtet (erneut ausführen und die ID der Vorstandsgruppe eintragen)"
if [[ -n "${KONTAKT_CHAT:-}" ]]; then
    if [[ ! "${KONTAKT_CHAT}" =~ ^-[0-9]{5,20}$ ]]; then
        echo "Die Gruppen-ID muss mit - beginnen und nur Ziffern enthalten (z. B. -1001234567890)." >&2
        exit 1
    fi
    if ! command -v caddy >/dev/null; then
        apt-get update -q
        DEBIAN_FRONTEND=noninteractive apt-get install -y -q caddy python3
    fi
    install -d -m 755 /opt/tsc-kontakt
    install -m 644 "${ZIEL}/scripts/tsc-kontakt/kontakt.py" /opt/tsc-kontakt/kontakt.py
    umask 077
    printf 'TG_BOT_TOKEN=%s\nKONTAKT_CHAT=%s\n' "${TG_BOT_TOKEN}" "${KONTAKT_CHAT}" > "${KONTAKT_ENV}"
    umask 022
    chmod 600 "${KONTAKT_ENV}"
    install -m 644 "${ZIEL}/scripts/tsc-kontakt/tsc-kontakt.service" /etc/systemd/system/tsc-kontakt.service
    cat > /etc/caddy/Caddyfile <<CADDY
# Eingerichtet von tsc-server-einrichten.sh – Kontaktformular der Vereinswebsite
${KONTAKT_DOMAIN} {
	reverse_proxy 127.0.0.1:8090
	log {
		output discard
	}
}
CADDY
    systemctl daemon-reload
    systemctl enable --now tsc-kontakt >/dev/null
    systemctl restart tsc-kontakt
    systemctl enable caddy >/dev/null 2>&1 || true
    systemctl reload-or-restart caddy
    sleep 2
    if curl -fsS http://127.0.0.1:8090/status >/dev/null; then
        KONTAKT_STATUS="läuft – Prüfen: https://${KONTAKT_DOMAIN}/status (zeigt {\"ok\": true}, sobald der DNS-Eintrag wirkt)"
    else
        KONTAKT_STATUS="Dienst startet nicht – Log: sudo journalctl -u tsc-kontakt -n 30"
    fi
fi

cat <<EOF

Fertig. Der Bot läuft als Container ${NAME} und startet nach einem Server-Neustart von selbst.

Anmeldecode für Telegram (dem Bot privat schreiben: /auth <Code>):
  $(docker exec "${NAME}" printenv OMEGA_AUTH_SECRET)

Kontaktformular: ${KONTAKT_STATUS}

Nützlich:
  sudo docker logs -f ${NAME}            Log ansehen (Strg+C beendet nur die Anzeige)
  sudo docker restart ${NAME}            neu starten
  sudo bash $0                           aktualisieren (nach Änderungen im Fork)
  sudo journalctl -u tsc-kontakt -f      Log des Kontaktformulars (ohne Inhalte und IP-Adressen)
EOF
