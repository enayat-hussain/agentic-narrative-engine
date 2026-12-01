"""The web routes."""
import json

import requests
from werkzeug.test import Client

from app import app, game_sessions
from tests.helpers import SCENE, FakeModelTest, is_player


class WebRouteTests(FakeModelTest):
    def setUp(self):
        super().setUp()
        game_sessions.clear()
        self.web = Client(app)  # app.test_client() fails with the installed Flask 2.3.0 / Werkzeug 3

    GM = {"provider": "Ollama (Local)", "model": "gm-a"}
    PLAYER = {"same_as_gm": False, "provider": "ollama", "model": "player-m"}

    def post(self, route, **data):
        body = {"gm": self.GM, "player": self.PLAYER, "session_id": "tab1",
                "max_steps": 2, "delay": 0, **data}
        response = self.web.post(route, json=body)
        if response.mimetype != "text/event-stream":
            return response.status_code, response.get_json()
        events = [json.loads(line[6:]) for line in response.get_data(as_text=True).split("\n")
                  if line.startswith("data: ")]
        return response.status_code, events

    def test_start_and_steps(self):
        _, events = self.post("/api/start")
        self.assertEqual(events[-1], {"type": "done", "step": 0})
        _, events = self.post("/api/step")
        self.assertEqual(events[0]["choice"], 2)
        self.assertEqual(events[-1], {"type": "done", "step": 1, "complete": False,
                                      "ended": False})
        _, events = self.post("/api/step", gm={"provider": "ollama", "model": "gm-b"})
        self.assertEqual(events[-1]["complete"], True)
        log = self.logs()[0]
        self.assertEqual([c["role"] for c in log["model_changes"]], ["gm"])
        game = game_sessions["tab1"]
        self.assertIsNot(game.gm_client, game.player_client)
        self.assertEqual(game.player_client.model, "player-m")

    def test_five_is_reported_and_blocks_further_steps(self):
        self.models.reply = lambda m, p: "5" if is_player(p) else SCENE
        self.post("/api/start")
        _, events = self.post("/api/step")
        self.assertEqual((events[-1]["ended"], events[-1]["complete"]), (True, True))
        status, body = self.post("/api/step", max_steps=9)
        self.assertEqual((status, "finished the game" in body["error"]), (400, True))

    def test_invalid_player_reply_is_a_visible_error(self):
        self.models.reply = lambda m, p: "no idea" if is_player(p) else SCENE
        self.post("/api/start")
        _, events = self.post("/api/step")
        self.assertEqual((events[-1]["type"], events[-1]["failed"]), ("error", True))
        self.assertIn("no number 1-5", events[-1]["message"])

    def test_batch(self):
        _, events = self.post("/api/autoplay", runs=3, total_runs=3, batch_id="web-1")
        self.assertEqual([e["run"] for e in events if e["type"] == "run_start"], [1, 2, 3])
        self.assertEqual(events[-1], {"type": "complete", "step": 2, "runs": 3, "failed": 0})
        self.assertEqual([(d["run"]["number"], d["status"]) for d in self.logs()],
                         [(1, "completed"), (2, "completed"), (3, "completed")])
        self.assertEqual({d["batch_id"] for d in self.logs()}, {"web-1"})

    def test_batch_goes_on_after_a_failed_run(self):
        calls = {"n": 0}

        def reply(model, payload):
            calls["n"] += 1
            if calls["n"] == 2:  # the Player's first request
                raise requests.exceptions.ConnectionError("blip")
            return self.models.default_reply(model, payload)
        self.models.reply = reply
        _, events = self.post("/api/autoplay", runs=2)
        self.assertEqual([e["run"] for e in events if e["type"] == "run_failed"], [1])
        self.assertEqual(events[-1]["failed"], 1)
        self.assertEqual([d["status"] for d in self.logs()], ["failed", "completed"])

    def test_missing_gm_is_rejected(self):
        status, body = self.post("/api/start", gm={})
        self.assertEqual((status, "Game Master" in body["error"]), (400, True))
        self.assertEqual(self.models.requests, [])

    def test_connections_are_tested_separately(self):
        def reply(model, payload):
            if model == "player-m":
                raise requests.exceptions.ConnectionError("down")
            return "ok"
        self.models.reply = reply
        _, body = self.post("/api/test")
        self.assertEqual((body["gm"]["connected"], body["player"]["connected"]), (True, False))
        self.assertEqual([r["payload"]["model"] for r in self.models.requests],
                         ["gm-a", "player-m"])
        _, body = self.post("/api/test", player={"same_as_gm": True})
        self.assertEqual(body["player"]["model"], "gm-a")

    def test_options_route(self):
        data = self.web.get("/api/options").get_json()
        self.assertEqual(data["player_temperature"], 0.2)
        warning = self.web.get("/api/model-family?gm=qwen2&player=qwen3").get_json()["warning"]
        self.assertIn("qwen", warning)
