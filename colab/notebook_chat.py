"""Connect the executing cell's trusted JS output to Omega's private channel."""

import json
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


class NotebookChat:
    def __init__(self, port: int, token: str):
        from google.colab import output
        from IPython.display import Javascript, display

        self.output = output
        self.url = f"http://127.0.0.1:{port}/messages"
        self.local = build_opener(ProxyHandler({}))
        self.headers = {"X-Omega-Token": token}
        self.script = Path(__file__).with_name("chat.js").read_text()
        self.next_check = 0
        self.retry_delay = 2
        # Only static UI code is saved as cell output. Credentials stay in Python.
        display(Javascript(self.script))

    def poll(self):
        """Called on the kernel thread while the cell waits for the agent."""
        if time.monotonic() < self.next_check:
            return
        state = self._eval("window.omegaColabChat?.state() || 'missing'")
        if state == "missing":
            self._eval(self.script, ignore_result=True)
        if not isinstance(state, dict):
            # A closed browser should cost at most one short probe per minute.
            self.next_check = time.monotonic() + self.retry_delay
            self.retry_delay = min(60, self.retry_delay * 2)
            return
        self.retry_delay = 2
        self.next_check = time.monotonic() + 2

        received_id = None
        entries = []
        error = ""
        try:
            pending = state.get("pending")
            if pending:
                request = Request(
                    self.url, data=pending["text"].encode(),
                    headers={**self.headers, "X-Omega-Message-Id": pending["id"]},
                )
                with self.local.open(request, timeout=2):
                    received_id = pending["id"]
            request = Request(f"{self.url}?after={int(state['cursor'])}", headers=self.headers)
            with self.local.open(request, timeout=2) as response:
                entries = json.load(response)
        except HTTPError as exc:
            error = ("Der Chat-Zugriff ist abgelaufen." if exc.code in (401, 403)
                     else f"Der Chat meldet HTTP {exc.code}. Neuer Versuch folgt.")
        except (URLError, OSError):
            error = "Verbindung zu Omega unterbrochen. Neuer Versuch folgt."

        if entries or received_id or error or not state.get("ready"):
            # eval_js delivers transient updates only after a browser has answered.
            args = ", ".join(json.dumps(arg) for arg in (entries, received_id, error))
            self._eval(f"window.omegaColabChat?.update({args})", ignore_result=True)

    def _eval(self, script, *, ignore_result=False):
        try:
            return self.output.eval_js(script, timeout_sec=2, ignore_result=ignore_result)
        except Exception:
            # The output frame can disappear between the handshake and an update.
            return None

    def close(self):
        self._eval("window.omegaColabChat?.end()", ignore_result=True)
