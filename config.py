import os
from dotenv import load_dotenv
from typing import Dict, Any, Optional

# Load environment variables
load_dotenv()


class Config:
    """Universal configuration class supporting multiple AI providers"""

    # Helper methods
    @staticmethod
    def _safe_float(
        value: Optional[str], default: Optional[float] = None
    ) -> Optional[float]:
        """Safely convert string to float"""
        if not value:
            return default
        try:
            return float(value)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _safe_int(value: Optional[str], default: Optional[int] = None) -> Optional[int]:
        """Safely convert string to int"""
        if not value:
            return default
        try:
            return int(value)
        except (ValueError, TypeError):
            return default

    @staticmethod
    def _safe_bool(value: Optional[str], default: bool = False) -> bool:
        """Safely convert string to boolean"""
        if value is None:
            return default
        return value.strip().lower() in ("true", "1", "yes", "on")

    # Defaults of a ChatClient; the app sets these per game
    API_PROVIDER = os.getenv("API_PROVIDER", "auto")  # auto-detect by default
    API_URL = os.getenv("API_URL")
    MODEL = os.getenv("MODEL")
    API_KEY = os.getenv("API_KEY", "")  # Empty string as default

    # Server Configuration with sensible defaults
    SERVER_HOST = os.getenv("SERVER_HOST", "localhost")
    SERVER_PORT = _safe_int.__func__(os.getenv("SERVER_PORT"), 7860)
    SERVER_DEBUG = _safe_bool.__func__(os.getenv("SERVER_DEBUG"), True)

    # Game Settings
    DEFAULT_MAX_STEPS = _safe_int.__func__(os.getenv("DEFAULT_MAX_STEPS"), 10)
    MAX_RUNS = _safe_int.__func__(os.getenv("MAX_RUNS"), 1000)  # games per browser batch
    DEFAULT_DELAY = _safe_int.__func__(os.getenv("DEFAULT_DELAY"), 3)  # auto-play, seconds

    # Request Configuration
    REQUEST_TIMEOUT = _safe_int.__func__(os.getenv("REQUEST_TIMEOUT"), 30)

    # File Paths
    # Prompts are always read from the prompts/ folder next to the code,
    # wherever the app is started from. This cannot be changed in .env.
    PROMPTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompts")
    GM_PROMPT_FILE = "gm_prompt.txt"
    PLAYER_PROMPT_FILE = "rp_prompt.txt"
    FINAL_STEP_PROMPT_FILE = "final_step_prompt.txt"
    CHAT_LOG_DIR = os.getenv("CHAT_LOG_DIR", "chat_logs")

    # Ollama: comma-separated model override (leave empty to auto-detect from Ollama API)
    OLLAMA_MODELS = os.getenv("OLLAMA_MODELS", "")
    # Context window sent to Ollama (other providers set their own)
    OLLAMA_NUM_CTX = _safe_int.__func__(os.getenv("OLLAMA_NUM_CTX"), 16384)
    CONTEXT_WARNING_RATIO = 0.8  # warn when a prompt uses this share of num_ctx

    # Player model: it only has to answer with a digit
    PLAYER_TEMPERATURE = _safe_float.__func__(os.getenv("PLAYER_TEMPERATURE"), 0.2)
    PLAYER_MAX_TOKENS = _safe_int.__func__(os.getenv("PLAYER_MAX_TOKENS"), 16)
    # Reasoning models spend tokens on thinking before they answer
    PLAYER_REASONING_MAX_TOKENS = _safe_int.__func__(
        os.getenv("PLAYER_REASONING_MAX_TOKENS"), 2048)

    @classmethod
    def get_ai_settings(cls) -> Dict[str, Any]:
        """Get AI model parameters - Groq-safe version for testing"""
        settings = {}

        # Only Groq-supported parameters
        temp = cls._safe_float(os.getenv("AI_TEMPERATURE"), 0.7)
        if temp is not None:
            settings["temperature"] = max(0.0, min(2.0, temp))  # Groq range: 0-2

        max_tokens = cls._safe_int(os.getenv("AI_MAX_TOKENS"), 1000)
        if max_tokens is not None:
            settings["max_tokens"] = min(max_tokens, 8192)  # Groq limit

        top_p = cls._safe_float(os.getenv("AI_TOP_P"))
        if top_p is not None:
            settings["top_p"] = max(0.0, min(1.0, top_p))  # Groq range: 0-1

        return settings


# Error Messages
class ErrorMessages:
    GAME_START = "Failed to start game"
    GAME_STEP = "Error during game step"
