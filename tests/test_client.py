"""The native Ollama request and stream parser, using recorded real streams."""
import unittest
from pathlib import Path
from unittest import mock

from chatbot import ollama_url
from providers import create_client
from tests.helpers import FakeModelTest, FakeResponse

FIXTURES = Path(__file__).parent / "fixtures"


class RecordedStreamTests(FakeModelTest):
    def run_stream(self, lines):
        client = create_client("Ollama (Local)", "llama3.2", temperature=0)
        response = FakeResponse(lines=lines)
        with mock.patch("requests.post", return_value=response) as post:
            text = "".join(client.chat_streaming([{"role": "user", "content": "hi"}]))
        return client, text, post

    def test_recorded_stream(self):
        lines = (FIXTURES / "ollama_chat_stream.ndjson").read_bytes().splitlines()
        client, text, post = self.run_stream(lines)
        self.assertGreater(len(text), 10)
        self.assertNotIn("done", text)
        call = client.last_call
        self.assertEqual(call["finish_reason"], "stop")
        self.assertEqual((call["prompt_tokens"], call["completion_tokens"]), (37, 20))
        self.assertEqual(call["response_model"], "llama3.2")
        self.assertAlmostEqual(call["load_time_s"], 3.929, places=2)
        self.assertFalse(call["app_text"])
        self.assertIsNone(call["error"])
        self.assertTrue(post.call_args.args[0].endswith("/api/chat"))

    def test_recorded_length_stop(self):
        lines = (FIXTURES / "ollama_chat_stream_length.ndjson").read_bytes().splitlines()
        client, text, _ = self.run_stream(lines)
        self.assertEqual(client.last_call["finish_reason"], "length")
        self.assertEqual(client.last_call["completion_tokens"], 5)

    def test_cut_off_stream_is_an_error(self):
        lines = (FIXTURES / "ollama_chat_stream.ndjson").read_bytes().splitlines()[:5]
        client, text, _ = self.run_stream(lines)
        self.assertIn("stream ended", client.last_call["error"])
        self.assertTrue(text.endswith(client.last_call["app_text"]))

    def test_error_line(self):
        client, text, _ = self.run_stream(['{"error": "model not found"}'])
        self.assertIn("model not found", client.last_call["error"])


class PayloadTests(FakeModelTest):
    def test_ollama_options(self):
        client = create_client("Ollama (Local)", "gm-a", temperature=0.3, num_ctx=16384)
        client.ai_settings.update(max_tokens=900, top_p=0.9)
        payload = client._build_payload([], stream=True)
        self.assertEqual(payload["options"], {"num_ctx": 16384, "temperature": 0.3,
                                              "top_p": 0.9, "num_predict": 900})
        self.assertNotIn("temperature", payload)

    def test_empty_reply_is_flagged(self):
        self.models.reply = lambda m, p: ""
        for provider in ("Ollama (Local)", "Groq"):
            client = create_client(provider, "gm-a", api_key="k" * 20)
            client.chat([{"role": "user", "content": "x"}], overrides={"max_tokens": 16})
            self.assertTrue(client.last_call["empty_reply"], provider)

    def test_final_step_override_in_options_and_record(self):
        client = create_client("Ollama (Local)", "gm-a", temperature=0.9)
        client.is_final_step = True
        "".join(client.chat_streaming([{"role": "user", "content": "FINAL STEP"}]))
        sent = self.models.requests[-1]["payload"]
        self.assertFalse(sent["stream"])
        self.assertEqual((sent["options"]["num_predict"], sent["options"]["temperature"]), (1024, 0.5))
        override = client.last_call["final_step_override"]
        self.assertEqual((override["max_tokens"], override["temperature"], override["streamed"]),
                         (1024, 0.5, False))

    def test_final_step_turns_thinking_off_for_ollama_only(self):
        client = create_client("Ollama (Local)", "gm-a")
        self.assertNotIn("think", client._build_payload([]))
        client.is_final_step = True
        self.assertIs(client._build_payload([])["think"], False)

    def test_truncated_empty_reply_names_the_token_limit(self):
        self.models.reply = lambda m, p: ""
        client = create_client("Ollama (Local)", "gm-a")
        client.is_final_step = True
        client.last_call = {}
        text = client.chat([{"role": "user", "content": "x"}])
        self.assertTrue(text.startswith("Error:"))

    def test_other_providers_are_unchanged(self):
        client = create_client("Groq", "some-model", api_key="k" * 20)
        payload = client._build_payload([{"role": "user", "content": "x"}], stream=True)
        self.assertNotIn("options", payload)
        self.assertNotIn("num_ctx", payload)
        self.assertNotIn("stream_options", payload)
        text = "".join(client.chat_streaming([{"role": "user", "content": "x"}]))
        self.assertEqual(client.last_call["finish_reason"], "stop")
        self.assertIsNone(client.last_call["params"]["num_ctx"])
        self.assertTrue(text)

    def test_context_warning_at_80_percent(self):
        for tokens, warned in ((799, False), (800, True)):
            self.models.prompt_tokens = tokens
            client = create_client("Ollama (Local)", "gm-a", num_ctx=1000)
            "".join(client.chat_streaming([{"role": "user", "content": "x"}]))
            self.assertEqual(bool(client.last_call["warnings"]), warned, tokens)
            self.assertEqual(client.last_call["loaded_num_ctx"], 1000)

    def test_urls(self):
        for given in ("http://localhost:11434/v1/chat/completions",
                      "http://localhost:11434/api/chat", "http://localhost:11434", ""):
            self.assertEqual(ollama_url(given, "/api/chat"), "http://localhost:11434/api/chat")
        self.assertEqual(ollama_url("https://host/ollama/v1", "/api/ps"), "https://host/ollama/api/ps")


if __name__ == "__main__":
    unittest.main()
