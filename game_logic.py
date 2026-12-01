import uuid
import os
import threading
from typing import List, Tuple, Generator, Dict, Any, Optional
from config import Config, ErrorMessages
from pathlib import Path
from player import END_CHOICE, Decision, LLMPlayer, PlayerFailed
from prompts import PromptManager
from session_log import (Redactor, SessionLog, file_info, git_info, now_iso,
                         ollama_model_digest, sanitize_url)
from datetime import datetime
import logging

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

START_MESSAGE = "Begin."
ROLES = (("gm", "Game Master"), ("player_model", "Player"))


def setup_hint(client, error: str) -> str:
    """What to do about the two usual problems with local models."""
    if not getattr(client, "is_ollama", lambda: False)():
        return ""
    lower = (error or "").lower()
    if "not found" in lower and "model" in lower:
        return f" Download the model first: ollama pull {client.model}"
    if any(text in lower for text in ("connection refused", "failed to establish",
                                      "actively refused", "max retries exceeded")):
        return " Ollama is not reachable: install it, start it and try again."
    return ""


class ChatLogger:
    """Handles writing chat messages with robust file operations"""

    def __init__(self, log_dir: str = None, redactor: Redactor = None):
        self.log_dir = Path(log_dir or Config.CHAT_LOG_DIR)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.session_file = None
        self.redactor = redactor or Redactor()

    def start_new_session(self, models: Dict[str, dict], details: List[str] = None):
        """`models` maps a role name to that model's settings."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.session_file = self.log_dir / f"chat_session_{timestamp}_{uuid.uuid4().hex[:6]}.txt"
        try:
            with open(self.session_file, "a", encoding="utf-8") as f:
                f.write(f"=== New Chat Session: {timestamp} ===\n")
                for role, info in models.items():
                    f.write(f"=== {role} Model ===\n")
                    f.write(f"Provider: {info.get('provider')}\n")
                    f.write(f"Model: {info.get('model')}\n")
                    temperature = info.get('temperature')
                    f.write("Temperature: "
                            f"{temperature if temperature is not None else 'set by the provider'}\n")
                    f.write(f"Max Tokens: {info.get('max_tokens')}\n")
                    f.write(f"API URL: {sanitize_url(info.get('api_url'))}\n")
                    f.write(f"Model version: {info.get('model_version') or 'not reported'}\n")
                    f.write(f"Context: {info.get('num_ctx') or 'set by the provider'}\n")
                f.write("=" * 30 + "\n")
                for line in details or []:
                    f.write(self.redactor.text(line) + "\n")
                f.write("\n")
                f.flush()
                os.fsync(f.fileno())
        except Exception as e:
            logger.error(f"Error creating log file: {e}")

    def append_message(self, role: str, message: str):
        if not self.session_file:
            logger.warning("No log session, skipping message")
            return

        if not message or not message.strip():
            logger.warning(f"Empty message from {role}, skipping log")
            return

        try:
            with open(self.session_file, "a", encoding="utf-8") as f:
                f.write(f"[{role}] {self.redactor.text(message.strip())}\n")
                f.flush()
                os.fsync(f.fileno())
            logger.info(f"Logged message from {role} ({len(message)} chars)")
        except Exception as e:
            logger.error(f"Error writing to log: {e}")

    def append_system_message(self, message: str):
        """Add system messages like game end notifications"""
        self.append_message("SYSTEM", message)


class GameState:
    """One game between a Game Master LLM and a Player LLM, each with its own
    client, system prompt and history.

    A step is committed (both histories, step count) only after the GM's reply
    has arrived completely, so a paused step can simply be taken again.
    """

    def __init__(self, gm_prompt: str, player_prompt: str, gm_client, player_client,
                 max_steps: Optional[int] = None, log_dir: Optional[str] = None,
                 run_info: Optional[Dict[str, Any]] = None,
                 final_step_prompt: Optional[str] = None):
        if gm_client is player_client:
            raise ValueError("The Game Master and the Player need separate clients")
        self.gm_client = gm_client
        self.player_client = player_client
        self.gm_history = [{"role": "system", "content": gm_prompt}]
        self.gm_prompt = gm_prompt
        self.player_prompt = player_prompt
        self.player = LLMPlayer(player_client, player_prompt)
        self.conversation = []
        self.step_count = 0
        self.max_steps = max_steps or Config.DEFAULT_MAX_STEPS
        self.final_step_prompt = final_step_prompt or PromptManager.load_final_step_prompt()
        self.run_info = dict(run_info or {})
        self.status = "running"          # running / completed / failed / abandoned
        self.failure_reason = None
        self.ended = False               # the Player chose 5
        self.lock = threading.Lock()     # one request at a time per session

        self.redactor = Redactor()
        self._register_keys()
        self.chat_logger = ChatLogger(log_dir, self.redactor)
        self._start_session()

    @property
    def complete(self) -> bool:
        return self.ended or self.step_count >= self.max_steps

    @property
    def player_history(self) -> List[Dict[str, str]]:
        return self.player.history

    def _register_keys(self):
        for client in (self.gm_client, self.player_client):
            self.redactor.add(getattr(client, "api_key", None))

    # ---------------- logs ----------------
    def _model_settings(self, client) -> Dict[str, Any]:
        settings = dict(getattr(client, "ai_settings", None) or {})
        is_player = client is self.player_client
        if hasattr(client, "request_params"):   # what is really sent with each request
            settings = client.request_params(
                overrides=self.player.request_settings() if is_player else None)
        elif is_player:
            settings.update(self.player.request_settings())
        provider = getattr(client, "api_provider", "unknown")
        model = getattr(client, "model", "unknown")
        is_ollama = bool(getattr(client, "is_ollama", lambda: False)())
        url = client.request_url() if hasattr(client, "request_url") else client.api_url
        return {
            "provider": provider,
            "provider_name": getattr(client, "provider_name", None),
            "model": model,
            "model_version": ollama_model_digest(client.api_url, model) if is_ollama else None,
            "api_url": sanitize_url(url),
            "temperature": settings.get("temperature"),
            "top_p": settings.get("top_p"),
            "max_tokens": settings.get("max_tokens"),
            "num_ctx": client.num_ctx if is_ollama else None,
            "num_ctx_loaded": None,
            "num_ctx_note": None if is_ollama else "set by the provider",
            "streaming": False if client is self.player_client else "yes, except the final step",
        }

    def _start_session(self):
        """Start the .txt and .json logs with the settings of both models."""
        gm = self._model_settings(self.gm_client)
        player = self._model_settings(self.player_client)
        prompts = {
            "gm": file_info(os.path.join(Config.PROMPTS_DIR, Config.GM_PROMPT_FILE),
                            self.gm_prompt),
            "player": file_info(os.path.join(Config.PROMPTS_DIR, Config.PLAYER_PROMPT_FILE),
                                self.player_prompt),
            "final_step": file_info(PromptManager.final_step_path(), self.final_step_prompt),
        }
        git = git_info()
        warnings = list(self.run_info.get("warnings", []))
        for label, client in (("Game Master", self.gm_client), ("Player", self.player_client)):
            if getattr(client, "fixed_sampling", False):
                warnings.append(f"{label} model {client.model} does not accept a temperature: "
                                f"the provider's own setting is used")
        final = (self.gm_client.request_params(final_step=True)
                 if hasattr(self.gm_client, "request_params") else None)
        for name in ("gm", "player"):
            if prompts[name]["source"] != "file":
                warnings.append(f"{prompts[name]['file']} was not found or is empty: "
                                f"the built-in {name} prompt is in use")

        data = {
            "session_id": uuid.uuid4().hex,
            "client_session_id": self.run_info.get("client_session_id"),
            "batch_id": self.run_info.get("batch_id"),
            "run": self.run_info.get("run"),
            "start_time": now_iso(),
            "end_time": None,
            "status": self.status,
            "failure_reason": None,
            "end_reason": None,
            "git_commit": git["commit"],
            "git_uncommitted_changes": git["uncommitted_changes"],
            "gm": gm,
            "player_model": player,
            "model_changes": [],
            "final_step_override": None,
            "num_steps": self.max_steps,
            "steps_completed": 0,
            "step_changes": [],
            "prompts": prompts,
            "warnings": warnings,
        }

        details = [
            f"Session ID: {data['session_id']}",
            f"Batch ID: {data['batch_id'] or '-'}",
            f"Git commit: {git['commit'] or 'unavailable'}"
            + (" (with uncommitted changes)" if git["uncommitted_changes"] else ""),
            f"Steps: {self.max_steps}",
        ]
        if final:
            temperature = final["temperature"]
            details.append(
                "Final step (Game Master): temperature "
                f"{temperature if temperature is not None else 'set by the provider'}, "
                f"max tokens {final['max_tokens']}, not streamed")
        details += [f"SHA-256 {name} prompt: {info['sha256']} ({info['source']})"
                    for name, info in prompts.items()]
        details += [f"WARNING: {w}" for w in warnings]

        self.chat_logger.start_new_session({"Game Master": gm, "Player": player}, details)
        self.log = SessionLog(self.chat_logger.session_file.with_suffix(".json"),
                              data, self.redactor)
        logger.info(f"Started new session: GM {gm['provider']} / {gm['model']}, "
                    f"Player {player['provider']} / {player['model']}")

    def use_clients(self, gm_client, player_client):
        """New settings for the next step. Histories are kept; changes are logged."""
        if gm_client is player_client:
            raise ValueError("The Game Master and the Player need separate clients")
        old = {"gm": self.gm_client, "player_model": self.player_client}
        self.gm_client, self.player_client = gm_client, player_client
        self.player.client = player_client
        self._register_keys()

        keys = ("model", "api_url", "api_provider", "ai_settings", "num_ctx")
        new = {"gm": gm_client, "player_model": player_client}
        for key, label in ROLES:
            if all(getattr(old[key], k, None) == getattr(new[key], k, None) for k in keys):
                continue
            settings = self._model_settings(new[key])
            self.log.data[key] = settings
            self.log.data["model_changes"].append(
                {"at_step": self.step_count, "time": now_iso(), "role": key,
                 "settings": settings})
            self.chat_logger.append_system_message(
                f"{label} settings changed to {settings['provider']} / {settings['model']}, "
                f"temperature {settings['temperature']}")
            self.log.save()

    def _call_fields(self, call: Dict[str, Any]) -> Dict[str, Any]:
        keys = ("response_time_s", "finish_reason", "prompt_tokens", "completion_tokens",
                "response_model", "load_time_s", "loaded_num_ctx", "loaded_models",
                "streamed", "params", "model", "provider")
        return {k: call.get(k) for k in keys}

    def _note_call(self, call: Dict[str, Any], settings_key: str):
        """Copy warnings and facts learned from a request into the session record."""
        for warning in call.get("warnings") or []:
            self.log.warn(warning)
            self.chat_logger.append_system_message(f"WARNING: {warning}")
        settings = self.log.data[settings_key]
        if call.get("loaded_num_ctx"):
            settings["num_ctx_loaded"] = call["loaded_num_ctx"]
        if call.get("response_model") and not settings.get("model_version"):
            settings["model_version"] = call["response_model"]
        override = call.get("final_step_override")
        if settings_key == "gm" and override:
            self.log.data["final_step_override"] = override   # also in the .txt header
        self.log.save()

    def _log_gm_reply(self, text: str, step: int):
        """Log the model's text and, separately, any error text the client added to it."""
        call = getattr(self.gm_client, "last_call", None) or {}
        app_text = call.get("app_text", "")
        model_text = text[: -len(app_text)] if app_text and text.endswith(app_text) else text
        error = self.redactor.error(call["error"]) if call.get("error") else None

        self.chat_logger.append_message("GM", model_text)
        if call.get("finish_reason") in ("length", "max_tokens"):
            self._note_cut_off(step, call)
        if model_text.strip():
            self.log.add_turn("GM", model_text, step, error=error, **self._call_fields(call))
        if app_text:
            self.log.add_turn("GM", app_text, step, is_app_fallback=True, error=error,
                              **({} if model_text.strip() else self._call_fields(call)))
            self.chat_logger.append_system_message(f"Text inserted by the app: {app_text}")
        self._note_call(call, "gm")

    def _note_cut_off(self, step: int, call: Dict[str, Any]):
        limit = (call.get("params") or {}).get("max_tokens")
        warning = (f"The GM reply at step {step} was cut off at the token limit"
                   f"{f' ({limit})' if limit else ''}")
        self.log.warn(warning)
        self.chat_logger.append_system_message(f"WARNING: {warning}")

    def _attempt_records(self, attempts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        records = []
        for attempt in attempts:
            call = attempt["call"]
            records.append({
                "reply": attempt["reply"], "valid": attempt["valid"],
                "error": self.redactor.error(call["error"]) if call.get("error") else None,
                **self._call_fields(call),
            })
        return records

    def _log_attempts(self, attempts: List[Dict[str, Any]]):
        """Raw Player replies that held no choice, and anything learned from the calls."""
        for number, attempt in enumerate(attempts, 1):
            if not attempt["valid"] and not attempt["call"].get("error", None):
                self.chat_logger.append_system_message(
                    f"Invalid Player reply (attempt {number}): {attempt['reply']!r}")
            elif attempt["call"].get("empty_reply"):
                self.chat_logger.append_system_message(
                    f"Empty Player reply (attempt {number})")
            self._note_call(attempt["call"], "player_model")

    def _log_player(self, decision: Decision, step: int) -> Dict[str, Any]:
        calls = [a["call"] for a in decision.attempts]
        fields = self._call_fields(calls[-1])
        fields["response_time_s"] = round(
            sum(c.get("response_time_s") or 0 for c in calls), 3)
        turn = self.log.add_turn(
            "Player", str(decision.choice), step, choice=decision.choice,
            raw_reply=decision.raw, attempts=self._attempt_records(decision.attempts),
            committed=False, **fields)
        self._log_attempts(decision.attempts)
        self.chat_logger.append_message("Player", str(decision.choice))
        if decision.raw.strip() != str(decision.choice):
            self.chat_logger.append_system_message(f"Raw Player output: {decision.raw!r}")
        return turn

    # ---------------- status ----------------
    def _set_status(self, status: str, reason: str = None, end_reason: str = None):
        self.status = status
        self.failure_reason = self.redactor.error(reason) if reason else None
        self.log.update(status=status, failure_reason=self.failure_reason,
                        end_reason=end_reason,
                        end_time=None if status == "running" else now_iso(),
                        steps_completed=self.step_count)

    def fail(self, reason: str):
        """A failed session is kept as it is: never deleted or run again."""
        if self.status == "failed":
            return
        self.chat_logger.append_system_message(
            f"SESSION FAILED: {self.redactor.error(reason)}")
        self._set_status("failed", reason)

    def abandon(self):
        """Reset, replaced by a new game, or interrupted before the end."""
        if self.status == "running":
            self.chat_logger.append_system_message("Session abandoned before it was finished")
            self._set_status("abandoned")

    def _change_steps(self, max_steps: int):
        if max_steps == self.max_steps:
            return
        change = {"at_step": self.step_count, "from": self.max_steps, "to": max_steps,
                  "time": now_iso()}
        self.log.data["step_changes"].append(change)
        self.chat_logger.append_system_message(
            f"Number of steps changed from {self.max_steps} to {max_steps}")
        self.max_steps = max_steps
        self.log.update(num_steps=max_steps)
        if self.status == "completed" and self.step_count < max_steps and not self.ended:
            self._set_status("running")

    def _gm_problem(self, text: str) -> Optional[str]:
        call = getattr(self.gm_client, "last_call", None) or {}
        if call.get("app_text") or call.get("error"):
            error = call.get('error') or call.get('app_text')
            return f"GM request failed: {error}{setup_hint(self.gm_client, error)}"
        if not text.strip():
            return "The GM sent an empty reply"
        return None

    # ---------------- game ----------------
    def start_game_streaming(self) -> Generator[Tuple[bool, List, str], None, None]:
        """Ask the GM for the opening scene."""
        try:
            messages = self.gm_history + [{"role": "user", "content": START_MESSAGE}]
            self.log.add_turn("System", START_MESSAGE, 0, source="app_message")

            self.gm_client.is_final_step = False
            streamed_response = ""
            for chunk in self.gm_client.chat_streaming(messages):
                streamed_response += chunk
                temp_conversation = self.conversation + [("GM", streamed_response)]
                yield True, temp_conversation, chunk

            problem = self._gm_problem(streamed_response)
            self._log_gm_reply(streamed_response, 0)
            if problem:
                self.fail(problem)
                yield False, [], f"Run stopped. {self.failure_reason}"
                return

            self.gm_history = messages + [{"role": "assistant", "content": streamed_response}]
            self.conversation.append(("GM", streamed_response))

            # Final yield with empty content to signal completion (content already streamed)
            yield True, self.conversation, ""

        except GeneratorExit:
            self.log.add_turn("System", "Opening interrupted before the GM finished", 0)
            raise
        except Exception as e:
            logger.error(f"Error in start_game_streaming: {e}")
            self.fail(f"Error starting game: {e}")
            yield False, [], f"{ErrorMessages.GAME_START}: {self.redactor.error(str(e))}"

    def take_step_streaming(self, max_steps: Optional[int] = None
                            ) -> Generator[Tuple[bool, List, Optional[int], str], None, None]:
        """One step: the Player LLM chooses, then the GM LLM answers."""
        turn = None
        try:
            if self.status == "failed":
                yield False, self.conversation, None, f"This run failed. {self.failure_reason} Reset to start a new one."
                return
            if self.ended:
                yield False, self.conversation, None, "The Player finished the game with 5. Reset to start a new one."
                return
            if not self.conversation:
                yield False, self.conversation, None, "There is no opening scene. Reset to start a new game."
                return

            self._change_steps(max_steps or self.max_steps)
            if self.step_count >= self.max_steps:
                yield False, self.conversation, None, f"All {self.max_steps} steps have been played. Add steps to continue."
                return
            step = self.step_count + 1

            last_scene = next(text for who, text in reversed(self.conversation) if who == "GM")
            try:
                decision = self.player.choose(last_scene)
            except PlayerFailed as e:
                reason = self.redactor.error(str(e))
                hint = setup_hint(self.player_client, reason)
                reason += hint
                self.log.add_turn("System", reason, step, error=reason,
                                  attempts=self._attempt_records(e.attempts))
                self._log_attempts(e.attempts)
                self.fail(str(e) + hint)
                yield False, self.conversation, None, f"Run stopped. {self.failure_reason}"
                return

            choice = decision.choice
            choice_text = str(choice)
            turn = self._log_player(decision, step)
            yield True, self.conversation + [("Player", choice_text)], choice, ""

            ends_game = choice == END_CHOICE
            is_final_step = step >= self.max_steps and not ends_game
            self.gm_client.is_final_step = is_final_step

            message = choice_text
            if is_final_step:
                message = self.final_step_prompt.replace("{choice}", choice_text)
                self.log.add_turn("System", message, step, source="app_message")
            messages = self.gm_history + [{"role": "user", "content": message}]

            streamed_response = ""
            for chunk in self.gm_client.chat_streaming(messages):
                if chunk:
                    streamed_response += chunk
                    temp_conversation = self.conversation + [("Player", choice_text), ("GM", streamed_response)]
                    yield True, temp_conversation, choice, chunk

            problem = self._gm_problem(streamed_response)
            self._log_gm_reply(streamed_response, step)
            if problem:
                self.fail(problem)
                yield False, self.conversation, choice, f"Run stopped. {self.failure_reason}"
                return

            # The step is complete: commit it
            self.step_count = step
            self.gm_history = messages + [{"role": "assistant", "content": streamed_response}]
            self.conversation += [("Player", choice_text), ("GM", streamed_response)]
            self.player.commit(decision)
            turn["committed"] = True
            self.ended = ends_game
            self.log.update(steps_completed=self.step_count)

            if ends_game:
                self.chat_logger.append_system_message(
                    f"Adventure completed: the Player chose 5 at step {step}")
                self._set_status("completed", end_reason="player_chose_5")
            elif is_final_step:
                self.chat_logger.append_system_message(
                    f"Adventure completed after {self.step_count} step(s): step limit reached")
                self._set_status("completed", end_reason="max_steps")

            # Final yield with empty content to signal completion (content already streamed)
            yield True, self.conversation, choice, ""

        except GeneratorExit:
            if turn is not None and not turn["committed"]:
                self.chat_logger.append_system_message(
                    "Step interrupted before the GM finished; it will be taken again")
                self.log.add_turn("System", "Step interrupted before the GM finished", turn["step"])
            raise
        except Exception as e:
            self.fail(f"Error in step {self.step_count + 1}: {e}")
            yield False, self.conversation, None, f"{ErrorMessages.GAME_STEP}: {self.redactor.error(str(e))}"
        finally:
            self.gm_client.is_final_step = False


class ConversationFormatter:
    @staticmethod
    def to_gradio_format(conversation: List[Tuple[str, str]]) -> List[List[str]]:
        # Gradio Chatbot expects list of [user_message, bot_message] pairs
        # Convert GM/Player conversation to this format
        result = []
        i = 0
        while i < len(conversation):
            speaker, content = conversation[i]
            if speaker == "GM":
                # GM message goes in bot slot (index 1)
                result.append([None, content])
            else:
                # Player message goes in user slot (index 0)
                # Check if next message is GM response
                if i + 1 < len(conversation) and conversation[i + 1][0] == "GM":
                    result.append([content, conversation[i + 1][1]])
                    i += 1  # Skip the GM message we just added
                else:
                    result.append([content, None])
            i += 1
        return result
