"""Run Omega in the foreground of a hosted Colab cell."""

import fcntl
import json
import os
import pwd
import re
import secrets
import signal
import socket
import stat
import subprocess
import threading
import time
from collections import deque
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener

import yaml

from colab.checkpoints import prepare_memory, save_memory


REPO = Path(__file__).resolve().parents[1]
PETTA = REPO.parents[1]
MEMORY = REPO / "memory"


def _grant_memory_access(account) -> None:
    if MEMORY.is_symlink():
        raise ValueError(f"Expected a local memory directory at {MEMORY}.")
    for _, _, files, directory in os.fwalk(MEMORY):
        os.fchown(directory, account.pw_uid, account.pw_gid)
        for name in files:
            info = os.stat(name, dir_fd=directory, follow_symlinks=False)
            if info.st_uid == account.pw_uid or stat.S_ISLNK(info.st_mode):
                continue
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_mode & 0o7000:
                raise ValueError(f"Unexpected file type or mode in Omega memory: {name}")
            os.chown(name, account.pw_uid, account.pw_gid, dir_fd=directory, follow_symlinks=False)


def _landlock_available(python: Path, account) -> bool:
    probe = """from py_landlock import get_abi_version, LandlockDisabledError, LandlockNotAvailableError
try:
    get_abi_version()
except (LandlockDisabledError, LandlockNotAvailableError):
    raise SystemExit(42)
"""
    result = subprocess.run([python, "-I", "-c", probe], user=account.pw_uid,
                            group=account.pw_gid, extra_groups=[], cwd="/")
    if result.returncode == 42:
        return False
    result.check_returncode()
    return True


def _drive_mounts() -> list[Path]:
    mounts = (line.split() for line in Path("/proc/mounts").read_text().splitlines())
    return [Path(fields[1].replace(r"\040", " ")) for fields in mounts if fields[2] == "fuse.drive"]


def _configure(work: Path, account) -> tuple[dict, int, str]:
    cache = PETTA / ".cache"
    chroma = MEMORY / "chroma_db"
    chroma.mkdir(exist_ok=True)
    # The upstream bridge opens ./chroma_db at import, before Omega reads its config.
    bridge = PETTA / "chroma_db"
    if not bridge.exists() and not bridge.is_symlink():
        bridge.symlink_to(chroma, target_is_directory=True)
    if bridge.resolve() != chroma:
        raise RuntimeError(f"PeTTa has a different Chroma database at {bridge}.")

    # Only memory and the agent's private home need to be writable by Omega.
    _grant_memory_access(account)
    home = work / "home"
    home.mkdir(mode=0o700)
    os.chown(home, account.pw_uid, account.pw_gid)
    work.chmod(0o711)
    policy = yaml.safe_load((REPO / "profile/policy.yaml").read_text())
    fs = policy["filesystem_policy"]
    fs["read_only"] = [str(PETTA) if p == "/PeTTa" else p for p in fs["read_only"]]
    fs["read_write"] = [str(MEMORY), str(home), "/dev/null", "/dev/shm"]
    # Keep setup and the notebook kernel privileged; only the child uses this policy.
    policy_path = work / "policy.yaml"
    policy_path.write_text(yaml.safe_dump(policy))
    policy_path.chmod(0o444)

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    token = secrets.token_urlsafe(32)
    venv = PETTA / ".venv"
    env = {
        "HOME": str(home), "TMPDIR": str(home), "USER": account.pw_name,
        "LANG": "C.UTF-8", "PATH": f"{venv}/bin:/usr/local/bin:/usr/bin:/bin",
        "VIRTUAL_ENV": str(venv), "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1", "HF_HOME": str(cache / "huggingface"),
        "SENTENCE_TRANSFORMERS_HOME": str(cache / "sentence_transformers"),
        "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
        "CHROMA_DB_PATH": str(chroma), "OMEGA_securityPolicyPath": str(policy_path),
        "OMEGA_customPluginsConfigPath": str(REPO / "colab/plugins.yaml"),
        "OMEGA_COLAB_CHAT_PORT": str(port), "OMEGA_COLAB_CHAT_TOKEN": token,
    }
    if not _landlock_available(venv / "bin/python", account):
        for mount in _drive_mounts():
            access = subprocess.run(["test", "-x", str(mount / "MyDrive")],
                                    user=account.pw_uid, group=account.pw_gid, extra_groups=[])
            if access.returncode == 0:
                raise RuntimeError("Ein vorhandenes Drive ist für Omega lesbar. Starte das Notebook "
                                   "in einer frischen Runtime, damit es Drive privat einbinden kann.")
        print("Dieser Kernel bietet kein Landlock. Omega läuft mit den Linux-Dateirechten von nobody.")
        env["OMEGA_securityPolicyPath"] = ""
    return env, port, token


def _stop_group(child: subprocess.Popen) -> None:
    # run.sh starts SWI as a child. The shell may exit before SWI closes its database.
    for sig, timeout in ((signal.SIGTERM, 15), (signal.SIGKILL, 5)):
        try:
            os.killpg(child.pid, sig)
        except ProcessLookupError:
            child.wait()
            return
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            child.poll()
            states = subprocess.run(
                ["ps", "-o", "stat=", "--sid", str(child.pid)], capture_output=True, text=True,
            )
            if states.returncode in (0, 1) and not any(
                not state.startswith("Z") for state in states.stdout.split()
            ):
                child.wait()
                return
            time.sleep(0.1)
    raise RuntimeError("Omega läuft noch. Der Speicher konnte nicht gesichert werden.")


def _wait_for_chat(child: subprocess.Popen, port: int, token: str) -> None:
    request = Request(f"http://127.0.0.1:{port}/messages", headers={"X-Omega-Token": token})
    local = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + 600
    while time.monotonic() < deadline:
        try:
            with local.open(request, timeout=2) as response:
                if isinstance(json.load(response), list):
                    return
        except (URLError, OSError):
            pass
        try:
            code = child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            continue
        raise RuntimeError(f"Omega wurde beim Start beendet (Exit-Code {code}).")
    raise TimeoutError("Der Omega-Chat war nach zehn Minuten noch nicht erreichbar.")


def _run_agent(work, api_key, hours, backup, lock_fd):
    from colab.notebook_chat import NotebookChat

    account = pwd.getpwnam("nobody")
    env, port, token = _configure(work, account)
    env["ANTHROPIC_API_KEY"] = api_key
    child = subprocess.Popen(
        ["setpriv", "--no-new-privs", "--", "sh", "run.sh", "run.metta",
         "provider=Anthropic", "embeddingprovider=Local", "commchannel=colab"],
        cwd=PETTA, env=env, start_new_session=True,
        user=account.pw_uid, group=account.pw_gid, extra_groups=[], umask=0o077,
        pass_fds=(lock_fd,),
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, errors="replace",
    )
    tail = deque(maxlen=20)
    provider_errors = deque(maxlen=1)
    failed_request = re.compile(
        r"^.{19} \| ERROR +\| lib_llm_ext \| \[AIProvider\.chat\]: "
        r"Exception while communicating with LLM: Error code: (401|403|404)\b"
    )

    def read_log():
        for line in child.stdout:
            tail.append(line.replace(api_key, "[redacted]").replace(token, "[redacted]")[-800:].rstrip())
            status = failed_request.match(line)
            if status:
                provider_errors.append(status.group(1))

    reader = threading.Thread(target=read_log, daemon=True)
    reader.start()
    ready = False
    chat = None
    try:
        _wait_for_chat(child, port, token)
        ready = True
        chat = NotebookChat(port, token)
        deadline = time.monotonic() + hours * 3600
        while time.monotonic() < deadline:
            if provider_errors:
                raise RuntimeError(f"Anthropic meldet HTTP {provider_errors[0]}. "
                                   "Prüfe API-Key und Modellzugriff und starte die Zelle erneut.")
            if child.poll() is not None:
                raise RuntimeError(f"Omega wurde unerwartet beendet (Exit-Code {child.returncode}).")
            chat.poll()
            time.sleep(min(2, max(0, deadline - time.monotonic())))
        print("Die gewählte Laufzeit ist erreicht. Omega wird beendet.")
    except KeyboardInterrupt:
        print("Omega wird auf Wunsch beendet.")
    finally:
        _stop_group(child)
        reader.join(timeout=2)
        if not ready or child.returncode not in (0, -signal.SIGTERM, 128 + signal.SIGTERM):
            print("\n".join(tail))
        if ready and backup is not None:
            archive = save_memory(MEMORY, backup)
            print(f"Sicherung geschrieben: {archive.name}")
        if chat is not None:
            chat.close()


def run(api_key: str, hours: float, backup: Path | None) -> None:
    """Start one Omega process and save its stopped memory before returning."""
    if not api_key or not api_key.strip():
        raise ValueError("Der Anthropic-API-Key fehlt.")
    if not 0 < hours <= 24:
        raise ValueError("Wähle eine Laufzeit größer als 0 und höchstens 24 Stunden.")
    if os.geteuid() != 0 or not (PETTA / ".venv/bin/python").is_file():
        raise RuntimeError("Führe die Installationszelle in einer gehosteten Colab-Laufzeit aus.")
    with (PETTA / ".omega-colab.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("In dieser Laufzeit läuft bereits eine Omega-Sitzung.") from None
        if backup is not None:
            restored = prepare_memory(MEMORY, backup)
            if restored:
                print(f"Aus Google Drive wiederhergestellt: {restored.name}")
        with TemporaryDirectory(prefix="omega-colab-") as work:
            _run_agent(Path(work), api_key.strip(), hours, backup, lock.fileno())


def start_colab(hours: float, use_drive: bool) -> None:
    """Connect the hosted notebook's secret and optional Drive to one Omega run."""
    from getpass import getpass
    from google.colab import drive, userdata

    try:
        key = userdata.get("ANTHROPIC_API_KEY")
    except (userdata.SecretNotFoundError, userdata.NotebookAccessError):
        key = getpass("Anthropic-API-Key für diese Sitzung (verdeckte Eingabe): ")
    if not key or not key.strip():
        raise ValueError("Der Anthropic-API-Key fehlt.")
    if not use_drive:
        run(key, hours, None)
        return

    private = Path("/root/.omega-colab")
    private.mkdir(mode=0o700, exist_ok=True)
    mount = private / "drive"
    existing = _drive_mounts()
    if mount not in existing and existing:
        mount = existing[0]
    else:
        drive.mount(str(mount))
    try:
        disk = mount / "MyDrive"
        if not disk.is_dir():
            raise RuntimeError(f"Das Drive-Verzeichnis ist nicht erreichbar: {disk}")
        run(key, hours, disk / "Omega" / "Checkpoints")
    finally:
        if mount == private / "drive":
            drive.flush_and_unmount()
            print("Synchronisierung mit Google Drive abgeschlossen.")
