"""Games over the real client code (fake server): log files, secrets and model changes."""
import hashlib
import os
from unittest import mock

import requests

from config import Config
from game_logic import setup_hint
from prompts import PromptManager
from session_log import close_unfinished
from sessions import ModelSettings, create_game, gm_settings, player_settings
from tests.helpers import SCENE, FakeModelTest, is_player

SECRET = "sk-SENTINEL-1234567890abcdef"
ENV_SECRET = "env-SENTINEL-0987654321zyxwvu"

SESSION_FIELDS = {
    "schema_version", "session_id", "batch_id", "start_time", "end_time", "status",
    "failure_reason", "end_reason", "git_commit", "gm", "player_model", "model_changes",
    "final_step_override", "num_steps", "prompts", "warnings", "turns"}
MODEL_FIELDS = {"provider", "model", "model_version", "api_url", "temperature", "max_tokens",
                "num_ctx", "num_ctx_loaded", "num_ctx_note", "streaming"}
TURN_FIELDS = {"role", "text", "timestamp", "response_time_s", "finish_reason",
               "prompt_tokens", "completion_tokens", "is_app_fallback"}


def gm(model="gm-a", provider="Ollama (Local)", **kw):
    return ModelSettings(provider, model, temperature=0.7, num_ctx=16384, **kw)


def player(model="player-m", **kw):
    return ModelSettings("Ollama (Local)", model, temperature=0.2, num_ctx=16384, **kw)


class GameTest(FakeModelTest):
    def game(self, gm_model=None, player_model=None, steps=3, **kw):
        return create_game(gm_model or gm(), player_model or player(), steps,
                           log_dir=str(self.folder), **kw)

    def play(self, game):
        results = list(game.start_game_streaming())
        while game.status == "running" and not game.complete:
            results = list(game.take_step_streaming())
            if not results[-1][0]:
                break
        return results

    def log(self):
        return self.logs()[-1]


class SettingsTests(GameTest):
    def test_same_as_gm_copies_the_connection_only(self):
        gm_model = gm_settings({"provider": "groq", "model": "m", "api_key": "key-123456",
                                "temperature": 0.9})
        same = player_settings({"same_as_gm": True, "temperature": ""}, gm_model)
        self.assertEqual((same.provider, same.model, same.api_key, same.temperature),
                         ("Groq", "m", "key-123456", 0.2))
        self.assertEqual(gm_model.temperature, 0.9)
        self.assertIsNot(gm_model.client(), same.client())
        self.assertIsNot(gm_model.client().ai_settings, same.client().ai_settings)
        other = player_settings({"same_as_gm": False, "provider": "ollama", "model": "p"},
                                gm_model)
        self.assertEqual((other.model, other.api_key), ("p", ""))
        with self.assertRaisesRegex(ValueError, "Player"):
            player_settings({"same_as_gm": False}, gm_model)

    def test_the_same_model_gets_different_call_settings(self):
        self.play(self.game(player_model=player("gm-a"), steps=2))
        calls = self.gm_requests("gm-a")
        sent = [(is_player(r["payload"]), r["payload"]["options"]["num_predict"],
                 r["payload"]["stream"]) for r in calls]
        self.assertEqual(sent[:3], [(False, 1000, True), (True, 16, False), (False, 1000, True)])
        self.assertEqual(sent[-1], (False, 1024, False))  # the GM's final step


class UnfinishedAndHelpTests(GameTest):
    def test_logs_left_running_are_closed(self):
        game = self.game()
        list(game.start_game_streaming())
        done = self.game(steps=1)
        self.play(done)
        self.assertEqual(close_unfinished(self.folder), 1)
        statuses = {d["session_id"]: d["status"] for d in self.logs()}
        self.assertEqual(sorted(statuses.values()), ["abandoned", "completed"])
        self.assertIn("server stopped",
                      game.chat_logger.session_file.read_text(encoding="utf-8"))
        self.assertEqual(close_unfinished(self.folder), 0)

    def test_missing_model_and_stopped_ollama_get_a_hint(self):
        client = gm("mistral").client()
        self.assertIn("ollama pull mistral", setup_hint(client, "404 model 'mistral' not found"))
        self.assertIn("start it", setup_hint(client, "Max retries exceeded: actively refused"))
        self.assertEqual(setup_hint(gm("x", "Groq").client(), "model not found"), "")
        self.models.reply = lambda m, p: (_ for _ in ()).throw(
            requests.exceptions.ConnectionError("Connection refused"))
        self.play(self.game())
        self.assertIn("Ollama is not reachable", self.log()["failure_reason"])


class ProviderRuleTests(GameTest):
    def test_claude_5_gets_no_sampling_settings(self):
        client = ModelSettings("Anthropic (Claude)", "claude-sonnet-5-5", temperature=0.7).client()
        client.ai_settings["top_p"] = 0.9
        for final in (False, True):
            client.is_final_step = final
            payload = client._build_payload([], overrides=None)
            self.assertNotIn("temperature", payload)
            self.assertNotIn("top_p", payload)
            self.assertEqual(payload["max_tokens"], 4096)
        player_call = client._build_payload([], overrides={"temperature": 0.2, "max_tokens": 2048})
        self.assertEqual(("temperature" in player_call, player_call["max_tokens"]), (False, 2048))

    def test_older_claude_gets_one_sampling_setting(self):
        client = ModelSettings("Anthropic (Claude)", "claude-haiku-4-5", temperature=0.7).client()
        client.ai_settings["top_p"] = 0.9
        payload = client._build_payload([])
        self.assertEqual((payload["temperature"], "top_p" in payload), (0.7, False))

    def test_log_says_when_temperature_is_not_used(self):
        gm_model = ModelSettings("Anthropic (Claude)", "claude-haiku-5-5", temperature=0.7)
        game = self.game(gm_model, gm_model)
        text = game.chat_logger.session_file.read_text(encoding="utf-8")
        self.assertIn("Temperature: set by the provider", text)
        self.assertIn("does not accept a temperature", text)
        self.assertIsNone(self.log()["gm"]["temperature"])

    def test_cut_off_reply_is_reported(self):
        client_call = {"finish_reason": "length", "params": {"max_tokens": 400}}
        game = self.game()
        game.gm_client.last_call = client_call
        game._log_gm_reply("The story stops mid", 2)
        text = game.chat_logger.session_file.read_text(encoding="utf-8")
        self.assertIn("step 2 was cut off at the token limit (400)", text)


class EnvironmentTests(GameTest):
    """Temperature and addresses come from .env when a request leaves them out."""

    def test_env_url_belongs_to_one_provider(self):
        url = "http://other-host:11434/v1/chat/completions"
        with mock.patch.dict(os.environ, {"OLLAMA_API_URL": url}):
            gm_model = gm_settings({"provider": "ollama", "model": "m"})
            self.assertEqual(gm_model.client().api_url, url)
            groq = gm_settings({"provider": "groq", "model": "m"})
            self.assertIn("api.groq.com", groq.client().api_url)
            self.assertNotIn("other-host", groq.client().api_url)

    def test_custom_provider_needs_its_url(self):
        data = {"provider": "custom", "model": "m"}
        with mock.patch.dict(os.environ, {"CUSTOM_API_URL": ""}):
            with self.assertRaisesRegex(ValueError, "CUSTOM_API_URL"):
                gm_settings(data)
        with mock.patch.dict(os.environ, {"CUSTOM_API_URL": "https://x.example/v1/chat"}):
            self.assertEqual(gm_settings(data).api_url, "https://x.example/v1/chat")

    def test_temperatures_without_page_fields_are_logged(self):
        gm_model = gm_settings({"provider": "ollama", "model": "gm-a"})
        self.game(gm_model, player_settings({"same_as_gm": True}, gm_model))
        log = self.log()
        self.assertEqual((log["gm"]["temperature"], log["player_model"]["temperature"]),
                         (0.7, 0.2))


class FailureTests(GameTest):
    def test_gm_connection_error_stops_the_run(self):
        def reply(model, payload):
            if model == "gm-a" and len(self.gm_requests()) > 1:
                raise requests.exceptions.ConnectionError(
                    f"cannot reach http://user:{SECRET}@host/v1?key={SECRET}")
            return "2" if is_player(payload) else SCENE
        self.models.reply = reply
        game = self.game()
        self.assertFalse(self.play(game)[-1][0])
        log = self.log()
        self.assertEqual(log["status"], "failed")
        self.assertIn("GM request failed", log["failure_reason"])
        self.assertTrue(any(t["is_app_fallback"] for t in log["turns"]))
        self.assertEqual(len(game.gm_history), 3)  # the error text never reaches the GM
        self.assertEqual(len(game.player_history), 1)
        game.abandon()
        self.assertEqual(self.log()["status"], "failed")

    def test_player_connection_error_stops_the_run(self):
        def reply(model, payload):
            if is_player(payload):
                raise requests.exceptions.ConnectionError("player down")
            return SCENE
        self.models.reply = reply
        self.play(self.game())
        self.assertEqual(self.log()["status"], "failed")
        self.assertIn("Player model request failed", self.log()["failure_reason"])

    def test_empty_player_replies_are_retried_then_stop_the_run(self):
        self.models.reply = lambda m, p: "" if is_player(p) else SCENE
        self.play(self.game())
        log = self.log()
        self.assertEqual(log["status"], "failed")
        self.assertIn("in 3 attempts", log["failure_reason"])
        self.assertEqual(len(self.gm_requests("player-m")), 3)


class LogTests(GameTest):
    def test_all_fields(self):
        self.play(self.game(batch_id="exp-1"))
        log = self.log()
        self.assertLessEqual(SESSION_FIELDS, set(log))
        for key in ("gm", "player_model"):
            self.assertLessEqual(MODEL_FIELDS, set(log[key]))
        for turn in log["turns"]:
            self.assertLessEqual(TURN_FIELDS, set(turn))
        players = [t for t in log["turns"] if t["role"] == "Player"]
        self.assertEqual([(t["choice"], t["raw_reply"], t["committed"]) for t in players],
                         [(2, "2", True)] * 3)
        self.assertEqual((log["player_model"]["temperature"], log["player_model"]["max_tokens"]),
                         (0.2, 16))
        self.assertEqual((log["gm"]["num_ctx"], log["gm"]["num_ctx_loaded"]), (16384, 16384))
        self.assertEqual(log["final_step_override"]["max_tokens"], 1024)
        self.assertEqual((log["batch_id"], log["num_steps"], log["steps_completed"],
                          log["end_reason"]), ("exp-1", 3, 3, "max_steps"))
        with open(PromptManager.path(Config.GM_PROMPT_FILE), "rb") as f:
            self.assertEqual(log["prompts"]["gm"]["sha256"], hashlib.sha256(f.read()).hexdigest())
        self.assertEqual(set(log["prompts"]), {"gm", "player", "final_step"})
        system = [t["text"] for t in log["turns"] if t["role"] == "System"]
        self.assertEqual(system[0], "Begin.")
        self.assertIn("FINAL STEP", system[1])

    def test_txt_header_names_both_models(self):
        game = self.game()
        self.play(game)
        txt = game.chat_logger.session_file
        self.assertEqual(game.log.path, txt.with_suffix(".json"))
        text = txt.read_text(encoding="utf-8")
        for expected in ("=== Game Master Model ===\nProvider: ollama\nModel: gm-a\n"
                         "Temperature: 0.7",
                         "=== Player Model ===\nProvider: ollama\nModel: player-m\n"
                         "Temperature: 0.2", "Final step (Game Master): temperature 0.5",
                         "[GM] ", "[Player] 2"):
            self.assertIn(expected, text)

    def test_new_models_between_steps_are_recorded(self):
        game = self.game()
        list(game.start_game_streaming())
        history = list(game.player_history)
        game.use_clients(gm("gm-b").client(), player().client())
        list(game.take_step_streaming())
        log = self.log()
        self.assertEqual([c["role"] for c in log["model_changes"]], ["gm"])
        self.assertEqual(log["gm"]["model"], "gm-b")
        self.assertEqual(game.player_history[:1], history)
        self.assertEqual(len(self.gm_requests("gm-b")), 1)

    def test_non_ollama_context_is_null_with_note(self):
        self.game(gm("x", "Groq", api_key=SECRET))
        self.assertIsNone(self.log()["gm"]["num_ctx"])
        self.assertEqual(self.log()["gm"]["num_ctx_note"], "set by the provider")

    def test_no_secrets_in_any_log(self):
        def reply(model, payload):
            if "FINAL" in payload["messages"][-1]["content"]:
                raise requests.exceptions.ConnectionError(
                    f"failed https://u:{SECRET}@api.example/v1?key={SECRET} {ENV_SECRET}")
            if is_player(payload):
                return f"1 and my key is {SECRET}"
            return f"{SCENE}\nleak {ENV_SECRET}"
        self.models.reply = reply
        with mock.patch.dict(os.environ, {"SOME_API_KEY": ENV_SECRET}):
            player_model = player(
                api_key=ENV_SECRET + "-player",
                api_url=f"http://u:{SECRET}@localhost:11434/v1/chat/completions?token={SECRET}")
            gm_model = gm("x", "Custom Provider", api_key=SECRET,
                          api_url=f"https://u:{SECRET}@api.example/v1/chat?key={SECRET}")
            self.play(self.game(gm_model, player_model, steps=2))
        files = list(self.folder.glob("*"))
        self.assertEqual({f.suffix for f in files}, {".txt", ".json"})
        for path in files:
            content = path.read_text(encoding="utf-8")
            self.assertNotIn("SENTINEL", content, path.name)
