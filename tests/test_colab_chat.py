import json
import os
import sys
import unittest
from http.client import HTTPConnection
from types import SimpleNamespace
from unittest.mock import Mock, patch

from colab.notebook_chat import NotebookChat
from colab.omega_colab_chat import ColabChat


class TestColabChat(unittest.TestCase):
    def setUp(self):
        self.chat = ColabChat()
        with patch.dict(os.environ, OMEGA_COLAB_CHAT_PORT="0", OMEGA_COLAB_CHAT_TOKEN="test-token"):
            self.chat.start()
        self.addCleanup(self.chat.stop)

    def request(self, method, path, body=None, token=None, message_id=None):
        connection = HTTPConnection(*self.chat.server.server_address, timeout=5)
        try:
            headers = {"X-Omega-Token": token} if token else {}
            if message_id:
                headers["X-Omega-Message-Id"] = message_id
            connection.request(method, path, body, headers)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_transcript_and_inbox_require_the_runtime_token(self):
        self.assertEqual(self.chat.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.request("GET", "/")[0], 404)
        self.assertEqual(self.request("POST", "/messages", "unauthorized")[0], 403)
        self.assertEqual(self.request("GET", "/messages", token="wrong")[0], 403)
        self.assertEqual(self.chat.receive(), "")

    def test_message_delivery_and_incremental_history(self):
        for _ in range(2):
            self.assertEqual(self.request("POST", "/messages", "Hello", "test-token", "m1")[0], 204)
        self.assertEqual(self.chat.receive(), "Hello")
        self.assertEqual(self.chat.receive(), "")
        self.chat.send("<script>text in a message</script>")
        status, data = self.request("GET", "/messages?after=1", token="test-token")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(data), [
            {"id": 2, "role": "omega", "text": "<script>text in a message</script>"}
        ])

    def test_trusted_output_when_the_browser_disconnects_and_retries(self):
        output = Mock()
        stored = []
        modules = {
            "google.colab": SimpleNamespace(output=output),
            "IPython.display": SimpleNamespace(display=stored.append, Javascript=str),
        }
        with patch.dict(sys.modules, modules):
            notebook = NotebookChat(self.chat.server.server_port, "test-token")

        self.chat.send("Private reply")
        output.eval_js.return_value = None  # closed browser
        notebook.poll()
        notebook.poll()
        output.eval_js.assert_called_once()
        self.assertNotIn("Private reply", str(output.eval_js.call_args))

        # The browser repeats the same pending message if it lost the acknowledgement.
        output.eval_js.return_value = {"cursor": 0, "pending": {"id": "m1", "text": "Hello"}}
        for _ in range(2):
            notebook.next_check = 0
            notebook.poll()
        self.assertIn("Private reply", str(output.eval_js.call_args))
        self.assertEqual(self.chat.receive(), "Hello")
        self.assertEqual(self.chat.receive(), "")
        self.assertNotIn("Private reply", stored[0])
        self.assertNotIn("test-token", stored[0])
        self.assertNotIn("test-token", str(output.eval_js.call_args_list))
        output.eval_js.side_effect = RuntimeError("lost output frame")
        notebook.close()
