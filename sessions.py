"""Turns the settings of a web request into game sessions."""
from dataclasses import dataclass, replace
from typing import Any, Dict, Optional

from config import Config
from game_logic import GameState
from prompts import PromptManager
from providers import (create_client, env_api_url, get_provider_config, resolve_provider,
                       same_family_warning)

MAX_STEPS = 200


@dataclass
class ModelSettings:
    provider: str
    model: str
    api_url: str = ""
    api_key: str = ""
    temperature: Optional[float] = None
    num_ctx: Optional[int] = None

    def client(self):
        """A new client every time: the GM and the Player never share one."""
        return create_client(self.provider, self.model, self.api_url, self.api_key,
                             self.temperature, self.num_ctx)


def number(value, name: str, low, high, kind=int, default=None):
    """A number within bounds; empty means the default."""
    if value is None or value == "":
        return default
    try:
        result = kind(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not low <= result <= high:
        raise ValueError(f"{name} must be between {low} and {high}")
    return result


def model_settings(data: Dict[str, Any], label: str, default_temperature=None,
                   num_ctx=None) -> ModelSettings:
    provider = (data.get("provider") or "").strip()
    model = (data.get("model") or "").strip()
    if not provider or not model:
        raise ValueError(f"Choose a provider and a model for the {label}")
    provider = resolve_provider(provider)
    api_url = data.get("api_url") or env_api_url(provider)
    if not api_url and not get_provider_config(provider)["api_url"]:
        raise ValueError(f"Set CUSTOM_API_URL in .env to use the custom provider for the {label}")
    return ModelSettings(
        provider=provider,
        model=model,
        api_url=api_url,
        api_key=data.get("api_key") or "",
        temperature=number(data.get("temperature"), f"{label} temperature", 0.0, 2.0, float,
                           default_temperature),
        num_ctx=number(data.get("num_ctx", num_ctx), "num_ctx", 512, 1_000_000, int,
                       Config.OLLAMA_NUM_CTX),
    )


def gm_settings(data: Optional[Dict[str, Any]], num_ctx=None) -> ModelSettings:
    return model_settings(data or {}, "Game Master",
                          Config.get_ai_settings().get("temperature"), num_ctx)


def player_settings(data: Optional[Dict[str, Any]], gm: ModelSettings,
                    num_ctx=None) -> ModelSettings:
    """`same_as_gm` copies provider, model, URL and key; the temperature stays the
    Player's own. It is on unless a Player provider is given."""
    data = data or {}
    if data.get("same_as_gm", not data.get("provider")):
        temperature = number(data.get("temperature"), "Player temperature", 0.0, 2.0, float,
                             Config.PLAYER_TEMPERATURE)
        return replace(gm, temperature=temperature)
    return model_settings(data, "Player", Config.PLAYER_TEMPERATURE, num_ctx)


def create_game(gm: ModelSettings, player: ModelSettings, steps: int,
                batch_id: Optional[str] = None, log_dir: Optional[str] = None,
                client_session_id: Optional[str] = None, run_number: int = 1,
                total_runs: int = 1) -> GameState:
    gm_prompt, player_prompt = PromptManager.load_all_prompts()
    warning = None
    if (gm.provider, gm.model) != (player.provider, player.model):
        warning = same_family_warning(gm.model, player.model)
    run_info = {
        "client_session_id": client_session_id,
        "batch_id": batch_id,
        "warnings": [warning] if warning else [],
        "run": {"number": run_number, "total": total_runs},
    }
    return GameState(gm_prompt, player_prompt, gm.client(), player.client(),
                     max_steps=steps, log_dir=log_dir, run_info=run_info)
