"""The Player LLM: the second model, which picks every move."""
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from config import Config
from providers import is_reasoning_model

END_CHOICE = 5      # "5" finishes the game (rule 9 of gm_prompt.txt)
MAX_RETRIES = 2
REMINDER = "Reply with only a single number 1-4, or 5 to finish."

# Reasoning shown inline by some models; a cut-off block runs to the end of the text
_THINKING = re.compile(r"<think>.*?(</think>|\Z)", re.DOTALL | re.IGNORECASE)
# A digit 1-5 that stands alone: not part of a word, a longer number, a decimal or a range
_CHOICE = re.compile(r"(?<![\w.,])(?<!\d[-–/])[1-5](?!\w|[.,]\d|[-–/]\d)")


class PlayerFailed(RuntimeError):
    """No usable choice from the Player model; the run cannot continue."""

    def __init__(self, reason: str, attempts: List[Dict[str, Any]]):
        super().__init__(reason)
        self.attempts = attempts


@dataclass
class Decision:
    choice: int
    raw: str                                     # the model's reply that held the choice
    attempts: List[Dict[str, Any]] = field(default_factory=list)
    history: List[Dict[str, str]] = field(default_factory=list)  # added once the GM has replied


def visible_text(reply: str) -> str:
    """The reply without the model's reasoning."""
    return _THINKING.sub("", reply or "").split("</think>")[-1].strip()


def parse_choice(reply: str) -> Optional[int]:
    """The first standalone digit 1-5, or None."""
    match = _CHOICE.search(visible_text(reply))
    return int(match.group()) if match else None


class LLMPlayer:
    """Has its own history, starting with rp_prompt.txt. It receives the GM's
    messages, never the GM's system prompt or message history."""

    def __init__(self, client, system_prompt: str):
        self.client = client
        self.history = [{"role": "system", "content": system_prompt}]

    def request_settings(self) -> Dict[str, Any]:
        """Per-call settings of the Player model."""
        model = getattr(self.client, "model", "")
        temperature = (getattr(self.client, "ai_settings", None) or {}).get("temperature")
        return {
            "temperature": Config.PLAYER_TEMPERATURE if temperature is None else temperature,
            "max_tokens": (Config.PLAYER_REASONING_MAX_TOKENS if is_reasoning_model(model)
                           else Config.PLAYER_MAX_TOKENS),
        }

    def choose(self, gm_text: str) -> Decision:
        """Ask for a choice on the GM's latest message. Raises PlayerFailed."""
        question = {"role": "user", "content": gm_text}
        messages = self.history + [question]
        attempts: List[Dict[str, Any]] = []

        for _ in range(1 + MAX_RETRIES):
            reply = self.client.chat(messages, overrides=self.request_settings())
            call = dict(getattr(self.client, "last_call", None) or {})
            # Check for a failed request first: its error text may contain digits
            if call.get("empty_reply"):
                reply = ""
            elif call.get("app_text") or call.get("error"):
                attempts.append({"reply": "", "valid": False, "call": call})
                raise PlayerFailed(
                    f"Player model request failed: {call.get('error') or reply}", attempts)

            choice = parse_choice(reply)
            attempts.append({"reply": reply, "valid": choice is not None, "call": call})
            if choice is not None:
                answer = {"role": "assistant", "content": visible_text(reply)}
                return Decision(choice, reply, attempts, [question, answer])
            messages = messages + [
                {"role": "assistant", "content": reply or "(no answer)"},
                {"role": "user", "content": REMINDER},
            ]

        raise PlayerFailed(
            f"The Player model gave no number 1-5 in {len(attempts)} attempts "
            f"(last reply: {attempts[-1]['reply'][:200]!r})", attempts)

    def commit(self, decision: Decision) -> None:
        self.history.extend(decision.history)
