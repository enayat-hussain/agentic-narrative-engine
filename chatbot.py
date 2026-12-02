import requests
import json
import re
import time
import logging
import os
import unicodedata
from typing import List, Dict, Generator, Any, Optional
from urllib.parse import urlsplit, urlunsplit
from config import Config

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


def ollama_url(api_url: str, endpoint: str) -> str:
    """Native Ollama URL (e.g. /api/chat) on the same server as the configured URL."""
    parts = urlsplit(api_url or "http://localhost:11434")
    path = parts.path.rstrip("/")
    for suffix in ("/v1/chat/completions", "/api/chat", "/api/generate", "/v1"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
            break
    return urlunsplit((parts.scheme, parts.netloc, path + endpoint, parts.query, ""))


class ChatClient:
    """Universal chat client that auto-detects and adapts to any API provider"""

    FINAL_STEP_SETTINGS = {"max_tokens": 1024, "temperature": 0.5}  # room for a thinking model to finish
    fixed_sampling = False   # the model rejects temperature and top_p
    token_floor = 0          # smallest token limit for a model that thinks before answering

    def __init__(self, model: Optional[str] = None):
        self.api_url = Config.API_URL
        self.model = model or Config.MODEL
        self.api_provider = Config.API_PROVIDER
        self.ai_settings = Config.get_ai_settings()
        self.timeout = Config.REQUEST_TIMEOUT
        self.api_key = Config.API_KEY  # This will be overridden by app.py
        self._provider_config = None
        self._detected_provider = None
        self.is_final_step = False  # Add flag for final step handling
        self.num_ctx = Config.OLLAMA_NUM_CTX
        self.last_call: Dict[str, Any] = {}  # what happened in the latest request, for logs

    def _get_effective_api_key(self) -> str:
        """Get the effective API key, prioritizing dynamically set key"""
        # First check if api_key was set dynamically (from UI)
        if hasattr(self, "api_key") and self.api_key:
            return self.api_key

        # Then check environment variables based on provider
        if self.api_provider and self.api_provider.lower() == "groq":
            env_key = os.getenv("GROQ_API_KEY")
            if env_key:
                return env_key
        elif self.api_provider and self.api_provider.lower() == "openai":
            env_key = os.getenv("OPENAI_API_KEY")
            if env_key:
                return env_key
        elif self.api_provider and self.api_provider.lower() == "anthropic":
            env_key = os.getenv("ANTHROPIC_API_KEY")
            if env_key:
                return env_key

        # Fallback to generic API_KEY
        return os.getenv("API_KEY", "")

    def _detect_provider(self) -> Dict[str, Any]:
        """Auto-detect API provider based on URL and response format"""
        if self._provider_config:
            return self._provider_config

        url_lower = (self.api_url or "").lower()
        provider_lower = (self.api_provider or "").lower()

        # Provider detection patterns - FIXED ORDER: URL first, then explicit provider, then model
        # NOTE: More specific URL patterns should be checked first to avoid false matches
        detection_patterns = {
            "openai": {
                "url_patterns": ["api.openai.com"],  # Only match actual OpenAI API
                "explicit_names": ["openai", "gpt"],
                "model_indicators": ["gpt-4", "gpt-3.5", "gpt-4o"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
            "anthropic": {
                "url_patterns": ["api.anthropic.com", "anthropic"],
                "explicit_names": ["anthropic", "claude"],
                "model_indicators": ["claude-3", "claude-2", "claude-instant"],
                "config": {
                    "auth_header": "x-api-key",
                    "auth_format": "{}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["content", 0, "text"],
                        ["completion"],
                        ["delta", "text"],
                    ],
                    "payload_style": "anthropic",
                },
            },
            "ollama": {
                "url_patterns": ["11434", "ollama", "/api/chat"],
                "explicit_names": ["ollama"],
                "model_indicators": [
                    "llama3.1",
                    "llama3:latest",
                    "mistral",
                    "codellama",
                    "vicuna",
                    "gemma:2b",
                ],
                "config": {
                    "auth_header": None,
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["message", "content"],
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                        ["response"],
                    ],
                    "payload_style": "openai",
                },
            },
            "groq": {
                "url_patterns": ["api.groq.com", "groq"],
                "explicit_names": ["groq"],
                "model_indicators": [
                    "llama-3.1-8b-instant",
                    "meta-llama/llama",
                    "mixtral",
                    "gemma2-9b-it",
                ],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
            "lmstudio": {
                "url_patterns": ["1234", "lmstudio"],
                "explicit_names": ["lmstudio"],
                "model_indicators": ["local-model"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
            "textgen": {
                "url_patterns": ["5000", "textgen", "text-generation-webui"],
                "explicit_names": ["textgen", "webui"],
                "model_indicators": ["local-model"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
            "vllm": {
                "url_patterns": ["8000", "vllm"],
                "explicit_names": ["vllm"],
                "model_indicators": ["local-model"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
            "gemini": {
                "url_patterns": ["generativelanguage.googleapis.com", "gemini"],
                "explicit_names": ["gemini", "google"],
                "model_indicators": ["gemini-3", "gemini-2", "gemini-1.5", "gemini-pro", "gemini-flash"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                    "requires_max_tokens": True,
                },
            },
            "deepseek": {
                "url_patterns": ["api.deepseek.com", "deepseek"],
                "explicit_names": ["deepseek"],
                "model_indicators": ["deepseek-chat", "deepseek-coder", "deepseek-reasoner"],
                "config": {
                    "auth_header": "Authorization",
                    "auth_format": "Bearer {}",
                    "message_field": "messages",
                    "model_field": "model",
                    "stream_field": "stream",
                    "content_paths": [
                        ["choices", 0, "delta", "content"],
                        ["choices", 0, "message", "content"],
                    ],
                    "payload_style": "openai",
                },
            },
        }

        # PRIORITY 1: URL pattern matching (most reliable)
        for provider, data in detection_patterns.items():
            if any(pattern in url_lower for pattern in data["url_patterns"]):
                self._detected_provider = provider
                self._provider_config = data["config"]
                logger.info(f"Auto-detected provider from URL: {provider}")
                return self._provider_config

        # PRIORITY 2: Explicit provider setting
        if provider_lower and provider_lower != "auto":
            for provider, data in detection_patterns.items():
                if provider in provider_lower or any(
                    name in provider_lower for name in data["explicit_names"]
                ):
                    self._detected_provider = provider
                    self._provider_config = data["config"]
                    logger.info(f"Using explicit provider: {provider}")
                    return self._provider_config

        # PRIORITY 3: Model name matching (least reliable, only as fallback)
        model_lower = (self.model or "").lower()
        for provider, data in detection_patterns.items():
            if any(indicator in model_lower for indicator in data["model_indicators"]):
                self._detected_provider = provider
                self._provider_config = data["config"]
                logger.info(f"Auto-detected provider from model: {provider}")
                return self._provider_config

        # Default fallback - use OpenAI format (most common)
        self._detected_provider = "generic_openai"
        self._provider_config = detection_patterns["openai"]["config"]
        logger.info("Using generic OpenAI-compatible format as fallback")
        return self._provider_config

    def _build_payload(
        self, messages: List[Dict[str, str]], stream: bool = False,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Request payload; `overrides` (temperature, max_tokens) apply to this call only"""
        payload = self._provider_payload(messages, stream)
        ollama = "options" in payload
        limit = "num_predict" if ollama else "max_tokens"
        target = payload["options"] if ollama else payload
        if self.token_floor and target.get(limit) is not None:
            target[limit] = max(target[limit], self.token_floor)
        for key, value in (overrides or {}).items():
            if value is None:
                continue
            if ollama:
                payload["options"]["num_predict" if key == "max_tokens" else key] = value
            else:
                payload[key] = value
        if self.fixed_sampling:
            payload.pop("temperature", None)
            payload.pop("top_p", None)
        elif self._detected_provider == "anthropic" and "temperature" in payload:
            payload.pop("top_p", None)   # Claude accepts only one of the two
        return payload

    def request_params(self, final_step: bool = False,
                       overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The generation settings a request would really be sent with"""
        before, self.is_final_step = self.is_final_step, final_step
        try:
            payload = self._build_payload([], overrides=overrides)
        finally:
            self.is_final_step = before
        options = payload.get("options", payload)
        return {"temperature": options.get("temperature"), "top_p": options.get("top_p"),
                "max_tokens": options.get("num_predict", options.get("max_tokens"))}

    def _provider_payload(
        self, messages: List[Dict[str, str]], stream: bool
    ) -> Dict[str, Any]:
        """Build request payload based on detected provider"""
        config = self._detect_provider()

        if self.is_ollama():
            return self._build_ollama_payload(messages, stream)

        # Handle Anthropic differently - it requires system message as separate param
        if config.get("payload_style") == "anthropic":
            return self._build_anthropic_payload(messages, stream, config)

        # Base payload for OpenAI-compatible providers
        payload: Dict[str, Any] = {
            config["model_field"]: self.model,
            config["message_field"]: messages,
            config["stream_field"]: stream,
        }

        # ADJUST TOKEN LIMIT FOR FINAL STEPS (8-9 lines)
        if hasattr(self, "is_final_step") and self.is_final_step:
            payload.update(self.FINAL_STEP_SETTINGS)
        else:
            # OpenAI-style parameters (default)
            payload.update(
                {k: v for k, v in self.ai_settings.items() if v is not None}
            )

        # Gemini requires max_tokens to be set explicitly for complete responses
        # Preview models especially need this to avoid truncation
        if config.get("requires_max_tokens") or self._detected_provider == "gemini":
            if "max_tokens" not in payload or payload.get("max_tokens") is None:
                payload["max_tokens"] = 1024  # Ensure complete responses for Gemini

        return payload

    def is_ollama(self) -> bool:
        self._detect_provider()
        return self._detected_provider == "ollama"

    def request_url(self) -> str:
        """Ollama is called on its native /api/chat, the only endpoint that accepts num_ctx."""
        return ollama_url(self.api_url, "/api/chat") if self.is_ollama() else self.api_url

    def _build_ollama_payload(
        self, messages: List[Dict[str, str]], stream: bool
    ) -> Dict[str, Any]:
        """Native Ollama payload: generation settings live inside "options"."""
        if self.is_final_step:
            settings = self.FINAL_STEP_SETTINGS
        else:
            settings = self.ai_settings
        options = {
            "num_ctx": self.num_ctx,
            # Ollama's /v1 endpoint used 1.0 for unset values; keep that behaviour
            "temperature": 1.0 if settings.get("temperature") is None else settings["temperature"],
            "top_p": 1.0 if settings.get("top_p") is None else settings["top_p"],
        }
        if settings.get("max_tokens") is not None:
            options["num_predict"] = settings["max_tokens"]
        payload = {"model": self.model, "messages": messages, "stream": stream, "options": options}
        if self.is_final_step:
            payload["think"] = False   # a short ending must not spend its tokens on hidden thinking
        return payload

    # ---- record of each request ----------------------------------------

    def _start_call(self, payload: Dict[str, Any], streamed: bool) -> None:
        options = payload.get("options", payload)
        params = {
            "temperature": options.get("temperature"),
            "top_p": options.get("top_p"),
            "max_tokens": options.get("num_predict", options.get("max_tokens")),
            "num_ctx": options.get("num_ctx"),
        }
        self.last_call = {
            "provider": self._detected_provider,
            "model": self.model,
            "api_url": self.request_url(),
            "streamed": streamed,
            "params": params,
            "final_step_override": dict(params, streamed=streamed) if self.is_final_step else None,
            "finish_reason": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "response_model": None,
            "load_time_s": None,
            "loaded_num_ctx": None,
            "loaded_models": None,
            "response_time_s": None,
            "app_text": "",        # text this app put in place of (or after) the model's text
            "error": None,
            "empty_reply": False,
            "warnings": [],
            "_started": time.monotonic(),
        }

    def _app_text(self, text: str, error: Optional[str] = None) -> str:
        """Mark text as written by the app, not by the model."""
        self.last_call["app_text"] = self.last_call.get("app_text", "") + text
        if error:
            self.last_call["error"] = self.last_call.get("error") or error
        return text

    def _record_response(self, data: Any) -> None:
        """Collect finish reason, token counts and model name from any response format."""
        if not isinstance(data, dict) or not self.last_call:
            return
        message = data.get("message") if isinstance(data.get("message"), dict) else {}
        choices = data.get("choices") or [{}]
        first = choices[0] if isinstance(choices[0], dict) else {}
        delta = data.get("delta") if isinstance(data.get("delta"), dict) else {}
        usage = (data.get("usage") or message.get("usage")
                 or (data.get("x_groq") or {}).get("usage") or {})

        found = {
            "finish_reason": (first.get("finish_reason") or data.get("done_reason")
                              or data.get("stop_reason") or delta.get("stop_reason")),
            "prompt_tokens": data.get("prompt_eval_count", usage.get("prompt_tokens",
                                                                     usage.get("input_tokens"))),
            "completion_tokens": data.get("eval_count", usage.get("completion_tokens",
                                                                  usage.get("output_tokens"))),
            "response_model": data.get("model") or message.get("model"),
        }
        if data.get("load_duration") is not None:
            found["load_time_s"] = round(data["load_duration"] / 1e9, 3)
        for key, value in found.items():
            if value is not None:
                self.last_call[key] = value

    def _finish_call(self) -> None:
        if "_started" not in self.last_call:
            return
        self.last_call["response_time_s"] = round(
            time.monotonic() - self.last_call.pop("_started"), 3)
        if self._detected_provider == "ollama":
            self._record_ollama_state()

    def _record_ollama_state(self) -> None:
        """Which models are loaded, with what context size; warn when the context fills up."""
        try:
            response = requests.get(ollama_url(self.api_url, "/api/ps"), timeout=5)
            models = response.json().get("models", [])
            self.last_call["loaded_models"] = [m.get("name") for m in models]
            wanted = self.model if ":" in self.model else f"{self.model}:latest"
            for m in models:
                if m.get("name") in (self.model, wanted):
                    self.last_call["loaded_num_ctx"] = m.get("context_length")
        except Exception as e:
            logger.info(f"Could not read Ollama state: {e}")

        requested = self.last_call["params"]["num_ctx"]
        limit = self.last_call["loaded_num_ctx"] or requested
        used = self.last_call["prompt_tokens"]
        if self.last_call["loaded_num_ctx"] and self.last_call["loaded_num_ctx"] != requested:
            self._warn(f"{self.model}: requested num_ctx {requested}, "
                       f"Ollama loaded {self.last_call['loaded_num_ctx']}")
        if used and limit and used >= Config.CONTEXT_WARNING_RATIO * limit:
            self._warn(f"{self.model}: prompt used {used} of {limit} context tokens "
                       f"({used / limit:.0%}); older text may soon be cut off")

    def _warn(self, text: str) -> None:
        self.last_call["warnings"].append(text)
        logger.warning(text)

    def _parse_ollama_stream(self, response: requests.Response):
        """Native Ollama streaming: one JSON object per line, the last one has done=true."""
        done = False
        for raw_line in response.iter_lines(decode_unicode=False):
            if not raw_line:
                continue
            try:
                data = json.loads(raw_line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                continue
            if data.get("error"):
                message = f"Request failed: {data['error']}"
                yield self._app_text(message, error=message)
                return
            content = (data.get("message") or {}).get("content", "")
            if content:
                yield content
            if data.get("done"):
                done = True
                self._record_response(data)
        if not done:
            message = "Request failed: the stream ended before the reply was complete"
            yield self._app_text(message, error=message)

    def _build_anthropic_payload(
        self, messages: List[Dict[str, str]], stream: bool, config: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Build Anthropic-specific payload with proper system message handling"""
        # Extract system message from messages array (Anthropic requires it separately)
        system_content = ""
        filtered_messages = []

        for msg in messages:
            if msg.get("role") == "system":
                # Concatenate multiple system messages if present
                if system_content:
                    system_content += "\n\n"
                system_content += msg.get("content", "")
            else:
                filtered_messages.append(msg)

        # Build Anthropic payload
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": filtered_messages,
            "stream": stream,
            "max_tokens": 1024,  # Anthropic REQUIRES max_tokens
        }

        # Add system message if present
        if system_content:
            payload["system"] = system_content

        # ADJUST TOKEN LIMIT FOR FINAL STEPS
        if hasattr(self, "is_final_step") and self.is_final_step:
            payload.update(self.FINAL_STEP_SETTINGS)
        else:
            # Apply AI settings
            if self.ai_settings.get("max_tokens") is not None:
                payload["max_tokens"] = self.ai_settings["max_tokens"]
            if self.ai_settings.get("temperature") is not None:
                payload["temperature"] = self.ai_settings["temperature"]
            if self.ai_settings.get("top_p") is not None:
                payload["top_p"] = self.ai_settings["top_p"]

        return payload

    def _build_headers(self) -> Dict[str, str]:
        """Build request headers based on detected provider"""
        config = self._detect_provider()

        headers = {"Content-Type": "application/json", "Accept": "application/json"}

        # Get the effective API key
        effective_api_key = self._get_effective_api_key()

        # Add authentication if configured and key is available
        if effective_api_key and config.get("auth_header"):
            auth_format = config.get("auth_format", "{}")
            headers[config["auth_header"]] = auth_format.format(effective_api_key)
            logger.info(f"Added auth header: {config['auth_header']}")

        # Anthropic requires version header
        if self._detected_provider == "anthropic":
            headers["anthropic-version"] = "2023-06-01"

        return headers

    def chat_streaming(self, messages: List[Dict[str, str]]) -> Generator[str, None, None]:
        """Streaming chat with robust final step handling and emergency logging"""
        self.last_call = {}
        try:
            # For final steps, use non-streaming to get complete response
            if self.is_final_step:
                logger.info("=== FINAL STEP CHAT_STREAMING START ===")
                logger.info("Final step detected - using non-streaming approach for complete response")

                result = self.chat(messages)
                logger.info(f"Non-streaming chat() returned: {len(result) if result else 0} characters")

                if result:
                    logger.info(f"Result preview: {result[:150]}...")
                    logger.info(f"Result ending: ...{result[-150:]}")

                    # NOTE: the reply is NOT logged here. GameState.take_step_streaming() logs the final
                    # GM message once, after it has completed it (logging here too wrote it twice).

                    # Yield the complete response
                    logger.info("Yielding final response...")
                    yield result
                    logger.info("Final response yielded successfully")

                else:
                    logger.error("Non-streaming returned empty result for final step")
                    fallback = "Error: the model sent an empty final reply"

                    yield self._app_text(fallback, error="Empty final reply")

                logger.info("=== FINAL STEP CHAT_STREAMING END ===")
                return

            # Regular streaming for non-final steps
            logger.info("=== REGULAR STREAMING START ===")
            payload = self._build_payload(messages, stream=True)
            headers = self._build_headers()
            url = self.request_url()
            self._start_call(payload, streamed=True)

            logger.info(f"Making streaming request to: {url}")
            logger.info(f"Provider: {self._detected_provider}")
            logger.info(f"Stream payload: {payload.get('stream', 'not set')}")

            response = None
            try:
                response = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    stream=True,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                logger.info(f"Streaming request successful: HTTP {response.status_code}")
            except requests.exceptions.RequestException as e:
                logger.error(f"Streaming request exception: {e}")
                status = getattr(getattr(e, "response", None), "status_code", None)
                if status is not None and 400 <= status < 500 and status != 429:
                    # The server understood and refused (bad key, bad model): resending cannot help
                    message = f"Error: HTTP {status}"
                    yield self._app_text(message, error=self._describe_error(e))
                    self._finish_call()
                    return
                logger.info("Falling back to non-streaming approach")
                payload["stream"] = False
                self.last_call["streamed"] = False
                try:
                    response = requests.post(
                        url, json=payload, headers=headers, timeout=self.timeout
                    )
                    response.raise_for_status()
                    logger.info(f"Fallback request successful: HTTP {response.status_code}")
                except Exception as fallback_error:
                    logger.error(f"Fallback request also failed: {fallback_error}")
                    yield self._app_text("Error: Both streaming and non-streaming requests failed",
                                         error=self._describe_error(fallback_error))
                    self._finish_call()
                    return

            if response.status_code != 200:
                error_msg = f"HTTP {response.status_code}: {response.text[:200]}"
                logger.error(error_msg)
                yield self._app_text(error_msg, error=error_msg)
                self._finish_call()
                return

            full_content = ""
            chunk_count = 0

            if payload.get("stream"):
                logger.info("Processing streaming response...")
                parse = (self._parse_ollama_stream if self.is_ollama()
                         else self._parse_stream_response_simple)
                for content_chunk in parse(response):
                    if content_chunk:
                        chunk_count += 1
                        full_content += content_chunk
                        logger.debug(f"Chunk {chunk_count}: {len(content_chunk)} chars")
                        yield content_chunk
            else:
                logger.info("Processing non-streaming response...")
                try:
                    result = response.json()
                    self._record_response(result)
                    if self.is_ollama():
                        content = (result.get("message") or {}).get("content", "")
                    elif self._detected_provider == "anthropic":
                        content = "".join(
                            block.get("text", "") for block in result.get("content") or []
                            if isinstance(block, dict) and block.get("type") == "text")
                    else:
                        content = (
                            result.get("choices", [{}])[0]
                            .get("message", {})
                            .get("content", "")
                        )
                    if content:
                        full_content = content
                        logger.info(f"Non-streaming content: {len(content)} chars")
                        yield content
                    else:
                        logger.warning("No content found in non-streaming response")
                except (json.JSONDecodeError, KeyError, IndexError) as e:
                    logger.error(f"Error parsing response: {e}")
                    message = f"Error parsing response: {e}"
                    yield self._app_text(message, error=message)

            logger.info(f"Regular streaming complete. Total chunks: {chunk_count}, total chars: {len(full_content)}")

            if not full_content.strip():
                logger.warning("Empty response received, using fallback")
                fallback_msg = "Error: the model sent an empty reply"
                self.last_call["empty_reply"] = True
                yield self._app_text(fallback_msg, error="Empty reply")

            self._finish_call()
            logger.info("=== REGULAR STREAMING END ===")

        except Exception as e:
            logger.error(f"Critical streaming error: {e}")
            logger.error(f"Error type: {type(e).__name__}")
            logger.error(f"Error args: {e.args}")
            message = f"Request failed: {str(e)}"
            yield self._app_text(message, error=message)
            self._finish_call()

    @staticmethod
    def _describe_error(error: Exception) -> str:
        """Exception text plus the server's explanation, if it sent one."""
        body = getattr(getattr(error, "response", None), "text", "") or ""
        return f"{error} {body[:300]}".strip()

    def _parse_stream_response_simple(self, response: requests.Response):
        """Simplified stream parsing to avoid encoding issues"""
        is_anthropic = self._detected_provider == "anthropic"

        for raw_line in response.iter_lines(decode_unicode=False):
            if not raw_line:
                continue

            try:
                line = raw_line.decode("utf-8").strip()
            except UnicodeDecodeError:
                continue  # Skip problematic lines

            # Handle Anthropic SSE events
            if line.startswith("event:"):
                continue  # Skip event type lines

            if line.startswith("data: "):
                data = line[6:].strip()
                if data in ("[DONE]", "data: [DONE]"):
                    break
                if data:
                    content = self._extract_content_simple(data, is_anthropic)
                    if content:
                        yield content

    def _extract_content_simple(self, json_str: str, is_anthropic: bool = False) -> str:
        """Simplified content extraction with Anthropic support"""
        if not json_str or json_str in ("[DONE]", "data: [DONE]"):
            return ""

        try:
            data = json.loads(json_str)
            self._record_response(data)

            # Handle Anthropic streaming format specifically
            if is_anthropic:
                # Anthropic streaming events:
                # content_block_delta: {"type":"content_block_delta","delta":{"type":"text_delta","text":"..."}}
                # message_stop: end of message
                event_type = data.get("type", "")

                if event_type == "content_block_delta":
                    delta = data.get("delta", {})
                    if delta.get("type") == "text_delta":
                        return delta.get("text", "")

                # Skip other event types (message_start, content_block_start, etc.)
                return ""

            # Try common paths for OpenAI-compatible content
            paths_to_try = [
                ["choices", 0, "delta", "content"],
                ["choices", 0, "message", "content"],
                ["message", "content"],
                ["response"],
            ]

            for path in paths_to_try:
                try:
                    value = data
                    for key in path:
                        if (
                            isinstance(key, int)
                            and isinstance(value, list)
                            and len(value) > key
                        ):
                            value = value[key]
                        elif isinstance(value, dict) and key in value:
                            value = value[key]
                        else:
                            value = None
                            break

                    if value and isinstance(value, str):
                        return value
                except (KeyError, IndexError, TypeError):
                    continue

        except json.JSONDecodeError:
            pass

        return ""

    def chat(self, messages: List[Dict[str, str]],
             overrides: Optional[Dict[str, Any]] = None) -> str:
        """Non-streaming chat completion with enhanced final step handling.
        `overrides` (temperature, max_tokens) apply to this call only."""
        self.last_call = {}
        try:
            payload = self._build_payload(messages, stream=False, overrides=overrides)
            headers = self._build_headers()

            url = self.request_url()
            self._start_call(payload, streamed=False)
            logger.info(f"Making non-streaming request to: {url}")
            if self.is_final_step:
                logger.info("This is a final step non-streaming request")
                logger.info(f"Payload max_tokens: {payload.get('max_tokens', 'not set')}")
                logger.info(f"Payload temperature: {payload.get('temperature', 'not set')}")

            response = requests.post(
                url, json=payload, headers=headers, timeout=self.timeout
            )

            if response.status_code != 200:
                logger.error(f"HTTP {response.status_code}: {response.text[:200]}")
                message = f"Error: HTTP {response.status_code}"
                return self._failed(message, f"{message} {response.text[:300]}")

            result = response.json()
            self._record_response(result)
            logger.info(f"Received response JSON keys: {list(result.keys()) if isinstance(result, dict) else 'Not a dict'}")

            # Handle Anthropic non-streaming response format
            # Anthropic returns: {"content": [{"type": "text", "text": "..."}], ...}
            if self._detected_provider == "anthropic":
                content_list = result.get("content", [])
                if content_list and isinstance(content_list, list):
                    for block in content_list:
                        if block.get("type") == "text":
                            text = block.get("text", "")
                            if text:
                                logger.info(f"Extracted Anthropic content: {len(text)} chars")
                                self._finish_call()
                                return text.strip()
                logger.error(f"Could not extract Anthropic content from: {result}")
                self.last_call["empty_reply"] = isinstance(result.get("content"), list)
                return self._failed("Error: Could not extract content from Anthropic response")

            # Try multiple paths to extract content for OpenAI-compatible APIs
            content_paths = [
                ["choices", 0, "message", "content"],
                ["message", "content"],
                ["response"],
                ["completion"],
            ]

            # A reply with no text (e.g. all tokens spent on reasoning) is empty, not broken
            choices = result.get("choices")
            first = choices[0] if isinstance(choices, list) and choices else result
            message = first.get("message") if isinstance(first, dict) else None
            if isinstance(message, dict) and not message.get("content"):
                self.last_call["empty_reply"] = True

            for path in content_paths:
                try:
                    value = result
                    for key in path:
                        if (
                            isinstance(key, int)
                            and isinstance(value, list)
                            and len(value) > key
                        ):
                            value = value[key]
                        elif isinstance(value, dict) and key in value:
                            value = value[key]
                        else:
                            value = None
                            break

                    if value == "":
                        self.last_call["empty_reply"] = True
                    if value and isinstance(value, str):
                        logger.info(f"Successfully extracted content using path {path}: {len(value)} chars")
                        self._finish_call()
                        return value.strip()
                except (KeyError, IndexError, TypeError):
                    continue

            logger.error(f"Could not extract content from response: {result}")
            if self.last_call.get("finish_reason") == "length":
                return self._failed(
                    "Error: the model used up its token limit without writing a reply "
                    "(a thinking model? raise the limit)")
            return self._failed("Error: Could not extract content from response")

        except Exception as e:
            logger.error(f"Non-streaming error: {e}")
            return self._failed(f"Request failed: {str(e)}")

    def _failed(self, message: str, detail: Optional[str] = None) -> str:
        """Close the record of a failed request and return the app's error text."""
        self._app_text(message, error=detail or message)
        self._finish_call()
        return message

    def test_connection(self) -> Dict[str, Any]:
        """Test API connection with auto-detection"""
        try:
            # Simple test message
            test_messages = [{"role": "user", "content": "Hi"}]

            # Build test payload with minimal tokens
            test_payload = self._build_payload(test_messages, stream=False,
                                               overrides={"max_tokens": 5})

            headers = self._build_headers()

            logger.info(f"Testing connection to {self.api_url}")
            logger.info(
                f"Using API key: {'Yes' if self._get_effective_api_key() else 'No'}"
            )

            response = requests.post(
                self.request_url(), json=test_payload, headers=headers, timeout=self.timeout
            )

            if response.status_code == 200:
                # avoid large dumps
                preview = ""
                try:
                    preview_json = response.json()
                    preview = str(preview_json)[:200]
                except Exception:
                    preview = response.text[:200] if response.text else ""
                return {
                    "connected": True,
                    "status": "API connection successful",
                    "detected_provider": self._detected_provider,
                    "model": self.model,
                    "response_preview": preview,
                }
            else:
                error_text = response.text[:200] if response.text else "Unknown error"
                return {
                    "connected": False,
                    "status": f"HTTP {response.status_code}",
                    "error": error_text,
                    "detected_provider": self._detected_provider,
                }

        except requests.exceptions.ConnectionError:
            return {
                "connected": False,
                "status": "Connection failed",
                "error": f"Cannot reach {self.api_url}. Check if the server is running.",
                "detected_provider": self._detected_provider,
            }
        except Exception as e:
            return {
                "connected": False,
                "status": "Test failed",
                "error": str(e),
                "detected_provider": self._detected_provider,
            }
