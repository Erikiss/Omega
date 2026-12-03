"""Loopback transport between Omega and the Colab notebook's Python kernel."""

import hmac
import json
import os
import threading
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import channels


class ChatHandler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # Polling requests would otherwise fill the notebook log.
        pass

    def respond(self, status, body=b"", content_type="text/plain"):
        self.send_response(status)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def authenticated(self):
        token = self.headers.get("X-Omega-Token", "").encode()
        if hmac.compare_digest(token, self.server.chat.token):
            return True
        self.respond(403)
        return False

    def do_GET(self):
        url = urlsplit(self.path)
        if url.path != "/messages":
            self.respond(404)
            return
        if not self.authenticated():
            return
        try:
            after = int(parse_qs(url.query).get("after", ["0"])[0])
        except ValueError:
            self.respond(400)
            return
        with self.server.chat.lock:
            entries = [m for m in self.server.chat.history if m["id"] > after]
        self.respond(200, json.dumps(entries).encode(), "application/json")

    def do_POST(self):
        if urlsplit(self.path).path != "/messages":
            self.respond(404)
            return
        if not self.authenticated():
            return
        try:
            length = int(self.headers.get("Content-Length", ""))
            if not 0 < length <= 32_768:
                self.respond(413)
                return
            message = self.rfile.read(length).decode().strip()
            if not message:
                raise ValueError
        except ValueError:
            self.respond(400)
            return
        chat = self.server.chat
        message_id = self.headers.get("X-Omega-Message-Id")
        with chat.lock:
            if message_id and message_id in chat.delivered:
                status = 204
            elif len(chat.inbox) >= 128:
                status = 429
            else:
                chat.inbox.append(message)
                chat.record("you", message)
                if message_id:
                    chat.delivered.append(message_id)
                status = 204
        self.respond(status)


class ColabChat(channels.CommChannel):
    def __init__(self):
        self.lock = threading.Lock()
        self.inbox = deque()
        self.history = deque(maxlen=200)
        self.delivered = deque(maxlen=128)
        self.next_id = 1

    def start(self):
        # Avoid Omega's config logger, which records values when resolving them.
        self.token = os.environ.pop("OMEGA_COLAB_CHAT_TOKEN").encode()
        if not self.token:
            raise ValueError("A Colab chat token is required")
        port = int(os.environ["OMEGA_COLAB_CHAT_PORT"])
        self.server = ThreadingHTTPServer(("127.0.0.1", port), ChatHandler)
        self.server.chat = self
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()

    def record(self, role, message):
        # Both callers hold the lock while recording a message.
        self.history.append({"id": self.next_id, "role": role, "text": message})
        self.next_id += 1

    def receive(self):
        with self.lock:
            return self.inbox.popleft() if self.inbox else ""

    def send(self, message):
        with self.lock:
            self.record("omega", str(message))


def loadOmegaPlugin():
    channels.registerCommChannel("colab", ColabChat())
