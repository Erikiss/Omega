#!/usr/bin/env python3
"""CPU-only Colab launcher for the real, pinned Omega/PeTTa audit.

The notebook supplies HF_TOKEN explicitly. Installation and synthetic tests never
receive it. This launcher does not use a model API or execute dataset code.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
import zipfile


REPO = Path(__file__).resolve().parents[2]
PETTA_COMMIT = "7037f4c2ad378c52fc328004fe216d5118b674f0"
SWIPL_VERSION = "10.0.2"
SWIPL_SHA256 = "e42cc098f7b8a6051c4f79a99b55162d467098aba60f69649bdc7583f0734b57"
SYSTEM_PYTHON = "/usr/bin/python3"
PINS = {"swipl": SWIPL_VERSION, "swipl_sha256": SWIPL_SHA256,
        "petta_commit": PETTA_COMMIT, "huggingface_hub": "0.36.0", "pyyaml": "6.0.3"}
PUBLIC_FILES = ("comparison_summary.json", "run_metadata.json")
PRIVATE_FILES = ("sources.json", "prepared_cases_private.json", "case_index.json",
                 "audit_facts.metta", "audit_rules.metta", "native_private.log")


def clean_environment(source=None):
    env = dict(os.environ if source is None else source)
    for key in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACEHUB_API_TOKEN",
                "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        env.pop(key, None)
    env.update(PYTHONUNBUFFERED="1", HF_HUB_DISABLE_TELEMETRY="1",
               HF_HUB_DISABLE_IMPLICIT_TOKEN="1", GIT_TERMINAL_PROMPT="0")
    # Colab's kernel Python can differ from the system Python required by Janus.
    env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin:" + env.get("PATH", "")
    return env


def run_step(command, *, label, log, env, cwd=REPO, visible=False,
             timeout=1800, redact=()):
    """Stream progress without a silent blocking subprocess; keep logs private."""
    print(label, flush=True)
    log = Path(log)
    log.parent.mkdir(parents=True, exist_ok=True)
    lines = queue.Queue()
    started = time.monotonic()
    last_progress = started
    process = subprocess.Popen([str(x) for x in command], cwd=cwd, env=env,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", bufsize=1, start_new_session=True)

    def consume():
        for line in process.stdout:
            lines.put(line)
        lines.put(None)

    threading.Thread(target=consume, daemon=True).start()
    try:
        with log.open("w", encoding="utf-8") as handle:
            os.chmod(log, 0o600)
            while True:
                remaining = timeout - (time.monotonic() - started)
                if remaining <= 0:
                    raise RuntimeError(f"Zeitlimit bei: {label}. Lokales Protokoll: {log}")
                try:
                    line = lines.get(timeout=min(20, remaining))
                except queue.Empty:
                    print(f"  Weiter aktiv: {label} ({int(time.monotonic()-started)} s)", flush=True)
                    last_progress = time.monotonic()
                    continue
                if line is None:
                    break
                for secret in redact:
                    if secret:
                        line = line.replace(secret, "[REDACTED]")
                handle.write(line)
                handle.flush()
                if visible:
                    print(line, end="", flush=True)
                    last_progress = time.monotonic()
                elif time.monotonic() - last_progress >= 20:
                    print(f"  Weiter aktiv: {label} ({int(time.monotonic()-started)} s)", flush=True)
                    last_progress = time.monotonic()
        process.wait(timeout=max(1, timeout - (time.monotonic() - started)))
        if process.returncode:
            raise RuntimeError(f"Fehlgeschlagen: {label}. Lokales Protokoll: {log}")
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
        process.stdout.close()


def prepare_runtime(base, logs):
    env = clean_environment()
    if not Path(SYSTEM_PYTHON).is_file():
        raise RuntimeError("Dieser Starter benötigt eine Linux-/Colab-Laufzeit mit /usr/bin/python3.")
    python_version = subprocess.check_output(
        [SYSTEM_PYTHON, "-c", "import sys; print(sys.version.split()[0])"], env=env, text=True).strip()
    pins = dict(PINS, system_python=python_version)
    runtime = base / ("runtime-" + hashlib.sha256(json.dumps(pins, sort_keys=True).encode()).hexdigest()[:12])
    runtime.mkdir(parents=True, exist_ok=True)
    swipl, petta, venv = runtime / "swipl", runtime / "PeTTa", runtime / "venv"
    marker = runtime / "ready.json"

    def step(command, name, **kwargs):
        run_step(command, label=name, log=logs / (name.split()[0] + ".log"), env=env, **kwargs)

    if not marker.is_file() or json.loads(marker.read_text()) != pins:
        sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
        if sudo and not shutil.which("sudo", path=env["PATH"]):
            raise RuntimeError("Build-Abhängigkeiten benötigen eine normale Colab-Laufzeit mit Administratorrechten.")
        apt_env = dict(env, DEBIAN_FRONTEND="noninteractive")
        run_step(sudo + ["apt-get", "update"], label="Paketindex aktualisieren",
                 log=logs / "apt-update.log", env=apt_env, timeout=600)
        run_step(sudo + ["apt-get", "install", "-y", "--no-install-recommends",
            "build-essential", "cmake", "pkg-config", "libgmp-dev", "libpcre2-dev",
            "zlib1g-dev", "uuid-dev", "python3-dev", "python3-venv", "curl", "ca-certificates", "git"],
            label="CPU-Build-Abhängigkeiten installieren", log=logs / "apt-install.log",
            env=apt_env, timeout=1200)
        archive = runtime / f"swipl-{SWIPL_VERSION}.tar.gz"
        if not archive.is_file() or hashlib.sha256(archive.read_bytes()).hexdigest() != SWIPL_SHA256:
            step(["curl", "--fail", "--location", "--silent", "--show-error", "--retry", "3",
                  "--connect-timeout", "30", "--max-time", "300", "--output", archive,
                  f"https://www.swi-prolog.org/download/stable/src/swipl-{SWIPL_VERSION}.tar.gz"],
                 "SWI-Download mit fester Version", timeout=1200)
        if hashlib.sha256(archive.read_bytes()).hexdigest() != SWIPL_SHA256:
            raise RuntimeError("SWI-Archiv hat eine falsche SHA256-Prüfsumme; Installation abgebrochen.")
        step(["tar", "-xzf", archive, "-C", runtime], "Quellarchiv mit geprüfter SHA256 entpacken")
        step(["cmake", "-S", runtime / f"swipl-{SWIPL_VERSION}", "-B", runtime / "build",
              "-DCMAKE_BUILD_TYPE=Release", f"-DCMAKE_INSTALL_PREFIX={swipl}",
              "-DINSTALL_DOCUMENTATION=OFF", "-DBUILD_TESTING=OFF",
              "-DSWIPL_PACKAGE_LIST=clib;pcre;swipy", "-DSWIPL_PACKAGES=ON",
              f"-DPython_EXECUTABLE={SYSTEM_PYTHON}"], "Konfiguration von SWI, Janus und PCRE")
        step(["cmake", "--build", runtime / "build", "--parallel", str(min(4, os.cpu_count() or 2))],
             "Kompilierung des nativen CPU-Interpreters")
        step(["cmake", "--install", runtime / "build"], "Installation in isoliertes Laufzeitverzeichnis")
        if not (petta / ".git").exists():
            step(["git", "init", petta], "PeTTa-Initialisierung")
        step(["git", "-C", petta, "config", "remote.origin.url", "https://github.com/trueagi-io/PeTTa.git"],
             "PeTTa-Quelle festlegen")
        step(["git", "-C", petta, "fetch", "--depth", "1", "origin", PETTA_COMMIT], "PeTTa-Download des festen Commits")
        step(["git", "-C", petta, "checkout", "--detach", "FETCH_HEAD"], "PeTTa-Checkout")
        step([SYSTEM_PYTHON, "-m", "venv", venv], "Python-Umgebung passend zu Janus anlegen")
        step([venv / "bin/python", "-m", "pip", "install", "huggingface_hub==0.36.0", "pyyaml==6.0.3"],
             "Python-Abhängigkeiten installieren")
    else:
        print("Vorhandene gepinnte CPU-Laufzeit wiederverwenden.", flush=True)

    revision = subprocess.check_output(["git", "-C", str(petta), "rev-parse", "HEAD"], env=env, text=True).strip()
    if revision != PETTA_COMMIT:
        raise RuntimeError("PeTTa-Commit weicht vom geprüften Pin ab.")
    env.update(VIRTUAL_ENV=str(venv), PETTA_PATH=str(petta))
    env["PATH"] = f"{venv / 'bin'}:{swipl / 'bin'}:" + env["PATH"]
    step([swipl / "bin/swipl", "-q", "-g", "use_module(library(janus)), use_module(library(pcre)), halt",
          "-t", "halt(1)"], "Laufzeitprüfung für Janus und PCRE")
    marker.write_text(json.dumps(pins, indent=2), encoding="utf-8")
    return venv / "bin/python", petta, env, pins


def check_native(python, petta, env, logs):
    run_step([python, "-m", "unittest", "discover", "-s", "experiments/token_slots/tests", "-p", "test_*.py", "-v"],
        label="Synthetische Python- und Omega-Workflow-Tests", log=logs / "python-tests.log", env=env)
    proof_log = logs / "proof-tests.log"
    proof = REPO / "experiments/token_slots/tests/proof_cases.metta"
    run_step(["sh", petta / "run.sh", proof], label="Synthetische native MeTTa-Beweise", log=proof_log, env=env)
    text = proof_log.read_text(encoding="utf-8")
    expected = proof.read_text(encoding="utf-8").count("!(test ")
    if not expected or text.count("✅") != expected or "❌" in text or "ERROR:" in text:
        raise RuntimeError(f"Native MeTTa-Tests fehlgeschlagen; Details: {proof_log}")
    print(f"Native MeTTa-Beweise: {expected}/{expected} bestanden.", flush=True)


def package_results(output, include_private=False):
    """Explicit files only: never recurse through dataset caches or credentials."""
    names = PUBLIC_FILES + (PRIVATE_FILES if include_private else ())
    archive = output / ("omega_token_slots_private.zip" if include_private else "omega_token_slots_summary.zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
        for name in names:
            path = output / name
            if not path.is_file():
                raise RuntimeError(f"Erwartete Ergebnisdatei fehlt: {name}")
            # The trusted rules are a symlink; zip.write stores their content.
            if path.is_symlink() and (name != "audit_rules.metta" or path.resolve() != REPO / "experiments/token_slots/rules.metta"):
                raise RuntimeError(f"Unerwarteter Ergebnis-Symlink: {name}")
            zipped.write(path, arcname=name)
    os.chmod(archive, 0o600)
    return archive


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-dir", type=Path, default=Path("/content/omega-token-slots"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("full", "sample"), default="full")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--budget", type=int, default=16384)
    parser.add_argument("--include-private-evidence", action="store_true")
    args = parser.parse_args(argv)
    if args.limit < 0 or not 512 <= args.budget <= 65536:
        parser.error("limit muss >= 0 sein; budget muss zwischen 512 und 65536 liegen.")
    token = os.environ.get("HF_TOKEN", "").strip()
    if args.mode == "full" and not token:
        raise RuntimeError("HF_TOKEN fehlt. In Colab unter dem Schlüsselsymbol dem Secret HF_TOKEN den Notebookzugriff erlauben und die Zelle erneut starten. Kein Wechsel auf die Stichprobe.")
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        raise RuntimeError("Bitte ein neues, leeres Ergebnisverzeichnis verwenden.")
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(output, 0o700)
    base = args.base_dir.resolve()
    base.mkdir(parents=True, exist_ok=True)
    logs = output / "build_logs_private"
    print(f"Umfang: {args.mode}; Sitzungsgrenze: {args.limit} (0 = vollständig); CPU, keine Modell-API.", flush=True)
    python, petta, env, pins = prepare_runtime(base, logs)
    check_native(python, petta, env, logs)
    scan_env = dict(env)
    if args.mode == "full":
        scan_env["HF_TOKEN"] = token
    run_step([python, "-u", REPO / "experiments/token_slots/token_slot_audit.py",
              "--mode", args.mode, "--limit", str(args.limit), "--budget", str(args.budget),
              "--cache", base / "hf-cache", "--output", output / "audit", "--petta", petta,
              "--native-timeout", "1800"], label="Vollständiger Datensatz-Scan mit nativen MeTTa-Rollen" if args.mode == "full" else "Expliziter Stichprobenlauf",
             log=output / "scan_private.log", env=scan_env, visible=True, timeout=10800, redact=(token,))
    audit = output / "audit"
    summary = json.loads((audit / "comparison_summary.json").read_text(encoding="utf-8"))
    if not args.limit and not summary.get("run", {}).get("complete_selected_release"):
        raise RuntimeError("Der Lauf hat den gewählten Datensatz nicht vollständig bestätigt. Kein Vollergebnis ableiten.")
    revision = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", "HEAD"], env=env, text=True).strip()
    metadata = dict(omega_commit=revision, runtime_pins=pins, mode=args.mode, limit=args.limit,
                    budget=args.budget, private_evidence_in_zip=args.include_private_evidence)
    (audit / "run_metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    archive = package_results(audit, args.include_private_evidence)
    print(f"Ergebnisarchiv: {archive}", flush=True)
    return archive


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("Abgebrochen. Bereits geladene Dateien bleiben im lokalen Laufzeit-Cache.", file=sys.stderr)
        sys.exit(130)
    except Exception as error:
        # Do not echo arbitrary subprocess/HTTP exceptions with credential values.
        message = str(error) if isinstance(error, RuntimeError) else "Lauf fehlgeschlagen. Bitte die lokalen Protokolle im Ergebnisverzeichnis prüfen."
        secret = os.environ.get("HF_TOKEN", "").strip()
        if secret:
            message = message.replace(secret, "[REDACTED]")
        print(message, file=sys.stderr, flush=True)
        sys.exit(1)
