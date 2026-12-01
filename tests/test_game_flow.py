"""The two-LLM game loop with stub clients: no HTTP and no real API."""
import logging
import tempfile
import unittest
from pathlib import Path

from game_logic import GameState
from player import REMINDER

SCENE = "A porter waits at the gate.\n1. Enter.\n2. Leave.\n3. Wait.\n4. Ask."
FINAL = "{choice}\n\nFINAL STEP - end the story."


class StubClient:
    """Stands in for ChatClient and returns canned replies in order."""

    def __init__(self, replies, model="stub"):
        self.replies = list(replies)
        self.calls = []                      # messages, overrides and final-step flag
        self.model = model
        self.api_url = "http://stub"
        self.api_key = ""
        self.api_provider = "stub"
        self.ai_settings = {"temperature": 0.2}
        self.is_final_step = False
        self.last_call = {}

    def chat(self, messages, overrides=None):
        self.calls.append({"messages": [dict(m) for m in messages], "overrides": overrides,
                           "final": self.is_final_step})
        self.last_call = {"app_text": "", "error": None, "empty_reply": False}
        reply = self.replies.pop(0)
        if reply == "":
            self.last_call.update(empty_reply=True, app_text="Error: no content", error="empty")
            return "Error: no content"
        return reply

    def chat_streaming(self, messages):
        yield self.chat(messages)

    def last_messages(self):
        return [call["messages"][-1]["content"] for call in self.calls]


class GameFlowTest(unittest.TestCase):
    def setUp(self):
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def game(self, player_replies, gm_replies=None, steps=5):
        gm = StubClient(gm_replies or [f"{SCENE} ({n})" for n in range(10)], "gm-stub")
        player = StubClient(player_replies, "player-stub")
        game = GameState("GM PROMPT", "PLAYER PROMPT", gm, player, max_steps=steps,
                         log_dir=str(self.folder), final_step_prompt=FINAL)
        self.assertTrue(list(game.start_game_streaming())[-1][0])
        return game

    def step(self, game):
        return list(game.take_step_streaming())[-1]

    def text_log(self, game):
        return game.chat_logger.session_file.read_text(encoding="utf-8")

    def test_normal_turn(self):
        game = self.game(["3"])
        ok, conversation, choice, _ = self.step(game)
        self.assertEqual((ok, choice, game.step_count), (True, 3, 1))
        self.assertEqual(conversation[-2], ("Player", "3"))
        # The GM gets only the start message and then the bare digit
        self.assertEqual(game.gm_client.last_messages(), ["Begin.", "3"])
        self.assertEqual([m["role"] for m in game.gm_history],
                         ["system", "user", "assistant", "user", "assistant"])
        # The Player has its own history and never sees the GM prompt
        self.assertEqual(game.player_history,
                         [{"role": "system", "content": "PLAYER PROMPT"},
                          {"role": "user", "content": f"{SCENE} (0)"},
                          {"role": "assistant", "content": "3"}])
        self.assertNotIn("GM PROMPT", str(game.player_client.calls))
        self.assertEqual(game.player_client.calls[0]["overrides"],
                         {"temperature": 0.2, "max_tokens": 16})
        self.assertIsNone(game.gm_client.calls[-1]["overrides"])
        self.assertIn("[Player] 3", self.text_log(game))
        self.assertNotIn("Raw Player output", self.text_log(game))

    def test_second_turn_sends_the_latest_gm_message(self):
        game = self.game(["1", "2"])
        self.step(game)
        self.step(game)
        sent = game.player_client.calls[-1]["messages"]
        self.assertEqual([m["content"] for m in sent],
                         ["PLAYER PROMPT", f"{SCENE} (0)", "1", f"{SCENE} (1)"])

    def test_extra_text_around_the_digit(self):
        game = self.game(["I would take option 2, the cafe."])
        _, _, choice, _ = self.step(game)
        self.assertEqual(choice, 2)
        self.assertEqual(game.gm_client.last_messages()[-1], "2")
        self.assertEqual(game.conversation[-2], ("Player", "2"))
        log = self.text_log(game)
        self.assertIn("[Player] 2\n", log)
        self.assertIn("Raw Player output: 'I would take option 2, the cafe.'", log)

    def test_retry_with_a_reminder(self):
        game = self.game(["hmm", "", "4"])
        _, _, choice, _ = self.step(game)
        self.assertEqual(choice, 4)
        self.assertEqual(game.player_client.last_messages()[1:], [REMINDER, REMINDER])
        # The failed attempts are not carried into later turns
        self.assertEqual([m["content"] for m in game.player_history[1:]], [f"{SCENE} (0)", "4"])

    def test_garbage_three_times_stops_the_run(self):
        game = self.game(["maybe", "year 1936", "none", "1"])
        ok, _, choice, message = self.step(game)
        self.assertEqual((ok, choice, game.status, game.step_count), (False, None, "failed", 0))
        self.assertIn("no number 1-5 in 3 attempts", message)
        self.assertEqual(len(game.player_client.calls), 3)
        self.assertEqual(game.gm_client.last_messages(), ["Begin."])  # nothing chosen for it
        log = self.text_log(game)
        self.assertIn("SESSION FAILED", log)
        self.assertIn("year 1936", log)
        self.assertNotIn("[Player]", log)
        self.assertFalse(self.step(game)[0])  # it stays stopped
        self.assertEqual(len(game.player_client.calls), 3)

    def test_failed_request_is_not_parsed_for_digits(self):
        game = self.game([])

        def chat(messages, overrides=None):
            game.player_client.last_call = {"app_text": "Error: HTTP 429", "error": "HTTP 429"}
            return "Error: HTTP 429 - retry in 2 s"
        game.player_client.chat = chat
        ok, _, choice, message = self.step(game)
        self.assertEqual((ok, choice, game.status), (False, None, "failed"))
        self.assertIn("request failed", message)

    def test_five_ends_the_game_without_a_restart(self):
        game = self.game(["5", "1"], ["scene", "Feedback. The game restarts: " + SCENE, "x"])
        ok, _, choice, _ = self.step(game)
        self.assertEqual((ok, choice), (True, 5))
        self.assertEqual((game.status, game.ended, game.complete, game.step_count),
                         ("completed", True, True, 1))
        self.assertEqual(game.gm_client.last_messages(), ["Begin.", "5"])
        self.assertFalse(self.step(game)[0])
        self.assertFalse(list(game.take_step_streaming(max_steps=20))[-1][0])  # no extension
        self.assertEqual((len(game.gm_client.calls), len(game.player_client.calls)), (2, 1))
        self.assertEqual(game.log.data["end_reason"], "player_chose_5")
        self.assertIn("[Player] 5", self.text_log(game))

    def test_five_on_the_last_step_is_sent_as_plain_five(self):
        game = self.game(["5"], steps=1)
        self.step(game)
        self.assertEqual(game.gm_client.last_messages()[-1], "5")
        self.assertFalse(game.gm_client.calls[-1]["final"])

    def test_max_steps_reached(self):
        game = self.game(["1", "2", "3"], steps=2)
        self.step(game)
        self.step(game)
        self.assertEqual((game.status, game.ended, game.complete, game.step_count),
                         ("completed", False, True, 2))
        self.assertEqual(game.gm_client.last_messages(),
                         ["Begin.", "1", "2\n\nFINAL STEP - end the story."])
        self.assertEqual([c["final"] for c in game.gm_client.calls], [False, False, True])
        self.assertFalse(any(c["final"] for c in game.player_client.calls))
        self.assertEqual(game.conversation[-2], ("Player", "2"))
        ok, _, _, message = self.step(game)  # the hard cap
        self.assertFalse(ok)
        self.assertIn("All 2 steps", message)
        self.assertEqual(len(game.player_client.calls), 2)

    def test_interrupted_step_does_not_double_the_player_history(self):
        game = self.game(["4", "2"])
        step = game.take_step_streaming()
        next(step)
        next(step)
        step.close()  # pause while the GM is answering
        self.assertEqual((game.step_count, len(game.player_history)), (0, 1))
        self.step(game)
        self.assertEqual((game.step_count, len(game.player_history)), (1, 3))

    def test_one_client_cannot_play_both_roles(self):
        client = StubClient([])
        with self.assertRaises(ValueError):
            GameState("g", "p", client, client, log_dir=str(self.folder),
                      final_step_prompt=FINAL)


if __name__ == "__main__":
    unittest.main()
