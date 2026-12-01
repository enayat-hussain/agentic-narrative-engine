import os
from typing import Tuple
from config import Config


class PromptManager:
    """Reads the game prompts from the prompts/ folder. There are no built-in
    prompts: a missing or empty file is an error."""

    @staticmethod
    def path(filename: str) -> str:
        return os.path.join(Config.PROMPTS_DIR, filename)

    @classmethod
    def load(cls, filename: str) -> str:
        path = cls.path(filename)
        with open(path, "r", encoding="utf-8") as f:
            content = f.read().strip()
        if not content:
            raise ValueError(f"{path} is empty")
        return content

    @classmethod
    def load_all_prompts(cls) -> Tuple[str, str]:
        """The Game Master and Player prompts"""
        return cls.load_gm_prompt(), cls.load_player_prompt()

    @classmethod
    def load_gm_prompt(cls) -> str:
        return cls.load(Config.GM_PROMPT_FILE)

    @classmethod
    def load_player_prompt(cls) -> str:
        return cls.load(Config.PLAYER_PROMPT_FILE)

    @classmethod
    def load_final_step_prompt(cls) -> str:
        """The one instruction the app adds: it makes the GM end the game at the
        last step."""
        return cls.load(Config.FINAL_STEP_PROMPT_FILE)
