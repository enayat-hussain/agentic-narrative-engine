"""AI provider settings.

No model is chosen here for a game: the GM and Player models always come
from the UI or from arguments. The lists below only fill the web dropdowns.
"""
import os
import re
from typing import Optional

from chatbot import ChatClient

# Order of the web dropdown
PROVIDERS = [
    "OpenAI (GPT)",
    "Anthropic (Claude)",
    "Google (Gemini)",
    "DeepSeek",
    "Ollama (Local)",
    "Groq",
    "LM Studio",
    "Custom Provider",
]

# Short names accepted in the API
PROVIDER_ALIASES = {
    "openai": "OpenAI (GPT)",
    "anthropic": "Anthropic (Claude)",
    "gemini": "Google (Gemini)",
    "google": "Google (Gemini)",
    "deepseek": "DeepSeek",
    "ollama": "Ollama (Local)",
    "groq": "Groq",
    "lmstudio": "LM Studio",
    "custom": "Custom Provider",
}

MODEL_FAMILIES = {
    # name prefix -> family
    "llama": "llama",
    "codellama": "llama",
    "qwen": "qwen",
    "gemma": "gemma",
    "phi": "phi",
    "mistral": "mistral",
    "mixtral": "mistral",
    "ministral": "mistral",
    "codestral": "mistral",
    "deepseek": "deepseek",
    "gpt": "gpt",
    "claude": "claude",
    "gemini": "gemini",
    "grok": "grok",
    "command": "command",
}


def get_provider_config(provider_name: str) -> dict:
    """Get configuration for a specific provider"""
    provider_configs = {
        "OpenAI (GPT)": {
            "api_url": "https://api.openai.com/v1/chat/completions",
            "default_model": "gpt-4o-mini",
            "models": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini"],
            "requires_key": True,
            "provider": "openai",
            "timeout": (10, 60),
        },
        "Anthropic (Claude)": {
            "api_url": "https://api.anthropic.com/v1/messages",
            "default_model": "claude-haiku-5-5",
            "models": [
                "claude-haiku-5-5",
                "claude-sonnet-5-5",
                "claude-opus-5-5",
            ],
            "requires_key": True,
            "provider": "anthropic",
            "timeout": (10, 60),
        },
        "Google (Gemini)": {
            "api_url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
            "default_model": "gemini-2.5-flash",
            "models": [
                "gemini-2.5-flash",
                "gemini-2.5-flash-lite",
                "gemini-2.5-pro",
            ],
            "requires_key": True,
            "provider": "gemini",
            "timeout": (10, 60),
        },
        "DeepSeek": {
            "api_url": "https://api.deepseek.com/chat/completions",
            "default_model": "deepseek-chat",
            "models": ["deepseek-chat", "deepseek-reasoner"],
            "requires_key": True,
            "provider": "deepseek",
            "timeout": (10, 120),
        },
        "Ollama (Local)": {
            "api_url": "http://localhost:11434/v1/chat/completions",
            "default_model": "llama3.2",
            "models": [
                "llama3.1",
                "llama3.2",
                "gemma3:1b",
                "qwen2.5:1.5b",
            ],
            "requires_key": False,
            "provider": "ollama",
            "timeout": (10, 300),  # local models can be slow on first load
        },
        "Groq": {
            "api_url": "https://api.groq.com/openai/v1/chat/completions",
            "default_model": "llama-3.1-8b-instant",
            "models": [
                "llama-3.1-8b-instant",
                "llama-3.3-70b-versatile",
                "openai/gpt-oss-20b",
                "openai/gpt-oss-120b",
            ],
            "requires_key": True,
            "provider": "groq",
            "timeout": (10, 60),
        },
        "LM Studio": {
            "api_url": "http://localhost:1234/v1/chat/completions",
            "default_model": "local-model",
            "models": ["local-model"],
            "requires_key": False,
            "provider": "lmstudio",
            "timeout": (10, 300),
        },
        "Custom Provider": {
            "api_url": "",
            "default_model": "custom-model",
            "models": ["custom-model"],
            "requires_key": True,
            "provider": "custom",
            "timeout": (10, 120),
        },
    }
    return provider_configs.get(provider_name, provider_configs["Custom Provider"])


# Model names that think before they answer, so they need a larger token limit
_REASONING = re.compile(
    r"(^|[/:_-])(o[134]|r1)($|[-_:.])|gpt-5|gpt-oss|reason|think|qwq|qwen3|magistral"
    r"|gemini-(2\.5|3)|claude-(sonnet|opus|haiku|fable)-5", re.IGNORECASE)


def is_reasoning_model(model_name: str) -> bool:
    return bool(_REASONING.search(model_name or ""))


# Claude models that answer 400 to temperature, top_p or top_k
_NO_SAMPLING = re.compile(r"claude-(sonnet|opus|haiku|fable|mythos)-5|claude-opus-4-[78]",
                          re.IGNORECASE)
REASONING_TOKEN_FLOOR = 4096


def rejects_sampling(model_name: str) -> bool:
    return bool(_NO_SAMPLING.search(model_name or ""))


def resolve_provider(name: str) -> str:
    """Accept a dropdown name or a short alias; reject anything else."""
    if name in PROVIDERS:
        return name
    alias = PROVIDER_ALIASES.get((name or "").strip().lower())
    if not alias:
        raise ValueError(
            f"Unknown provider '{name}'. Use one of: {', '.join(sorted(PROVIDER_ALIASES))}"
        )
    return alias


def env_api_url(provider_name: str) -> str:
    """An address set in .env for this provider, e.g. OLLAMA_API_URL or CUSTOM_API_URL.
    It is tied to the provider, so a key is never sent to another provider's address."""
    prefix = get_provider_config(provider_name)["provider"].upper()
    return os.getenv(f"{prefix}_API_URL", "").strip()


def create_client(provider_name, model_name, api_url="", api_key="",
                  temperature=None, num_ctx=None):
    """Create a ChatClient for the selected provider"""
    provider_config = get_provider_config(provider_name)
    api_url = (api_url or "").strip()
    url = api_url if api_url else provider_config["api_url"]

    client = ChatClient(model=model_name)
    client.api_url = url
    client.api_key = api_key.strip() if api_key else ""
    client.api_provider = provider_config["provider"]
    client.provider_name = provider_name
    client.timeout = provider_config["timeout"]
    client.fixed_sampling = rejects_sampling(model_name)
    if is_reasoning_model(model_name):   # thinking counts towards the token limit
        client.token_floor = REASONING_TOKEN_FLOOR
    if temperature is not None:
        client.ai_settings["temperature"] = float(temperature)
    if num_ctx is not None:
        client.num_ctx = int(num_ctx)
    return client


def model_family(model_name: str) -> Optional[str]:
    """Family from the model name prefix, or None for unknown names."""
    # "meta-llama/llama-3.1" or "hf.co/org/Qwen2.5-GGUF" -> last path segment
    name = (model_name or "").strip().lower().split("/")[-1]
    for prefix in sorted(MODEL_FAMILIES, key=len, reverse=True):
        # the prefix must be a whole word: "phi" matches "phi3", not "phind"
        if re.match(rf"{prefix}(?![a-z])", name):
            return MODEL_FAMILIES[prefix]
    return None


def same_family_warning(gm_model: str, player_model: str) -> Optional[str]:
    family = model_family(gm_model)
    if family and family == model_family(player_model):
        return (f"Player model '{player_model}' and GM model '{gm_model}' are from the same "
                f"family ({family}); the player may favour this GM's writing.")
    return None
