"""A fake model server: only the HTTP calls are replaced, all app code is real."""
import json
import logging
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from prompts import PromptManager

SCENE = ("A porter waits at the university gate.\n\n"
         "1. Enter the building.\n2. Visit the cafe.\n3. Buy a newspaper.\n4. Follow the stranger.")
ENDING = ("The story ends on the university steps. You have learned what you came to learn, "
          "and the city keeps the rest to itself. The porter nods, the bells ring, and you "
          "walk back to the telephone booth, knowing why the professor died.")


class FakeResponse:
    def __init__(self, body=None, lines=(), status=200):
        self.body, self.lines, self.status_code = body, lines, status
        self.text = json.dumps(body) if body is not None else ""

    def json(self):
        return self.body

    def iter_lines(self, decode_unicode=False):
        for line in self.lines:
            yield line if isinstance(line, bytes) else line.encode("utf-8")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"{self.status_code} error", response=self)


class FakeModels:
    """`reply(model, payload)` returns the model's text, or raises."""

    def __init__(self, reply=None):
        self.reply = reply or self.default_reply
        self.requests = []
        self.prompt_tokens = 100
        self.loaded = {}

    @staticmethod
    def default_reply(model, payload):
        if is_player(payload):
            return "2"
        last = payload["messages"][-1]["content"]
        return ENDING if "FINAL STEP" in last else SCENE

    def post(self, url, json=None, headers=None, stream=False, timeout=None):
        self.requests.append({"url": url, "payload": json, "headers": headers})
        model = json["model"]
        text = self.reply(model, json)
        self.loaded[model] = json.get("options", {}).get("num_ctx")
        if url.endswith("/api/chat"):
            final = {"model": model, "message": {"role": "assistant", "content": ""},
                     "done": True, "done_reason": "stop", "load_duration": 5_000_000,
                     "prompt_eval_count": self.prompt_tokens, "eval_count": 20}
            if json["stream"]:
                chunk = {"model": model, "message": {"content": text}, "done": False}
                return FakeResponse(lines=[dumps(chunk), dumps(final)])
            final["message"]["content"] = text
            return FakeResponse(final)
        body = {"model": f"{model}-2026-01-01", "usage": {"prompt_tokens": 7, "completion_tokens": 8},
                "choices": [{"message": {"content": text}, "finish_reason": "stop"}]}
        if json.get("stream"):
            delta = {"model": body["model"], "choices": [{"delta": {"content": text}}]}
            end = {"model": body["model"], "choices": [{"delta": {}, "finish_reason": "stop"}]}
            return FakeResponse(lines=[f"data: {dumps(delta)}", f"data: {dumps(end)}",
                                       "data: [DONE]"])
        return FakeResponse(body)

    def get(self, url, timeout=None, **kwargs):
        if url.endswith("/api/ps"):
            return FakeResponse({"models": [{"name": f"{m}:latest", "context_length": c}
                                            for m, c in self.loaded.items()]})
        if url.endswith("/api/tags"):
            names = ["gm-a", "gm-b", "player-m", "llama3.2", "llama3.1"]
            return FakeResponse({"models": [{"name": f"{n}:latest", "digest": f"digest-{n}"}
                                            for n in names]})
        return FakeResponse({}, status=404)


def is_player(payload):
    return payload["messages"][0]["content"] == PromptManager.load_player_prompt()


def dumps(value):
    return json.dumps(value)


class FakeModelTest(unittest.TestCase):
    """Temporary log folder and a fake model server for every test."""

    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.models = FakeModels()
        for name, replacement in (("requests.post", self.models.post),
                                  ("requests.get", self.models.get),
                                  ("config.Config.CHAT_LOG_DIR", str(self.folder))):
            patcher = mock.patch(name, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def logs(self):
        """All JSON session logs, oldest first."""
        found = [json.loads(p.read_text(encoding="utf-8"))
                 for p in self.folder.rglob("chat_session_*.json")]
        return sorted(found, key=lambda d: d["start_time"])

    def gm_requests(self, model="gm-a"):
        return [r for r in self.models.requests if r["payload"]["model"] == model]
