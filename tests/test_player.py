"""Reading the Player's answer, its per-call settings and the prompt files."""
import os
import tempfile
import unittest
from unittest.mock import patch

from config import Config
from player import parse_choice
from prompts import PromptManager
from providers import create_client, is_reasoning_model, model_family, same_family_warning


class ParseTests(unittest.TestCase):
    def test_accepted(self):
        for reply, expected in (("1", 1), (" 4\n", 4), ("5", 5), ("**3**", 3), ("2.", 2),
                                ("Option 3) it is", 3), ("I choose 2, not 4", 2),
                                ("In 1936 I would pick 4.", 4),
                                ("<think>maybe 1</think>\n2", 2), ("reasoning</think> 3", 3)):
            self.assertEqual(parse_choice(reply), expected, reply)

    def test_rejected(self):
        for reply in ("", "none", "6", "0", "1936", "12", "3.5", "2,5", "1-4", "4th", "A1",
                      "<think>I take 2", None):
            self.assertIsNone(parse_choice(reply), reply)


class OverrideTests(unittest.TestCase):
    OVERRIDES = {"max_tokens": 16, "temperature": 0.1}

    def check(self, provider, model):
        client = create_client(provider, model, temperature=0.9)
        before = dict(client.ai_settings)
        payload = client._build_payload([], overrides=self.OVERRIDES)
        self.assertEqual(client.ai_settings, before)  # this call only
        return payload

    def test_openai_style_and_gemini(self):
        for provider in ("Groq", "Google (Gemini)", "LM Studio"):
            payload = self.check(provider, "some-model")
            self.assertEqual((payload["max_tokens"], payload["temperature"]), (16, 0.1), provider)

    def test_anthropic(self):
        payload = self.check("Anthropic (Claude)", "claude-3-haiku")
        self.assertEqual((payload["max_tokens"], payload["temperature"]), (16, 0.1))

    def test_ollama(self):
        options = self.check("Ollama (Local)", "llama3.2")["options"]
        self.assertEqual((options["num_predict"], options["temperature"]), (16, 0.1))

    def test_reasoning_models(self):
        for model in ("deepseek-reasoner", "deepseek-r1:8b", "openai/gpt-oss-20b", "o3-mini",
                      "qwen3:8b", "gemini-2.5-flash", "claude-sonnet-5-5"):
            self.assertTrue(is_reasoning_model(model), model)
        for model in ("llama3.1", "gpt-4o-mini", "gpt-4o", "mistral", "deepseek-chat",
                      "claude-3-haiku-20240307", "local-model"):
            self.assertFalse(is_reasoning_model(model), model)

    def test_family_warning(self):
        self.assertEqual(model_family("meta-llama/llama-3.1"), "llama")
        self.assertIsNone(model_family("phind"))
        self.assertIn("qwen", same_family_warning("qwen2", "qwen3"))
        self.assertIsNone(same_family_warning("qwen2", "llama3"))


class PromptTests(unittest.TestCase):
    def test_prompt_files_load(self):
        gm, player = PromptManager.load_all_prompts()
        self.assertIn("as feedback", gm)
        self.assertIn("respond with 5 to end the game", player)
        self.assertIn("{choice}", PromptManager.load_final_step_prompt())

    def test_prompts_load_from_any_working_directory(self):
        expected = PromptManager.load_all_prompts()
        before = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                self.assertEqual(PromptManager.load_all_prompts(), expected)
                self.assertIn("Vienna in 1936", PromptManager.load_gm_prompt())
            finally:
                os.chdir(before)

    def test_missing_or_empty_prompt_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(Config, "PROMPTS_DIR", folder):
            with self.assertRaises(FileNotFoundError):
                PromptManager.load_gm_prompt()
            open(PromptManager.path(Config.PLAYER_PROMPT_FILE), "w").close()
            with self.assertRaises(ValueError):
                PromptManager.load_player_prompt()


if __name__ == "__main__":
    unittest.main()
