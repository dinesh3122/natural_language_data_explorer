"""Project paths and runtime configuration for the HMDA explorer."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import urlparse

from .providers.contract import ProviderConfigurationError


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_DATABASE = DATA_DIR / "hmda_2024.sqlite3"
DEFAULT_MANIFEST = DATA_DIR / "hmda_lar_dictionary_2024.json"
DEFAULT_SOURCE = DATA_DIR / "county_06037-06083.csv"
DEFAULT_PROVIDER = "openai"
DEFAULT_MODEL = "gpt-6.1-terra"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_REASONING_EFFORT = "medium"
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 60.0
DEFAULT_TEMPERATURE = 0.0
DEFAULT_PROVIDER_RETRIES = 3
DEFAULT_PROVIDER_RETRY_BACKOFF_SECONDS = 0.25
DEFAULT_PROVIDER_REPAIR_ATTEMPTS = 0
DEFAULT_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS = 0
DEFAULT_PROVIDER_CONTEXT_TOKENS = 16_384
DEFAULT_PROVIDER_MAX_OUTPUT_TOKENS = 1_024
DEFAULT_PROVIDER_MAX_PROMPT_CHARS = 48_000
DEFAULT_DOTENV_PATH = PROJECT_ROOT / ".env"


# Backward-compatible name for callers of the configuration module.
ConfigurationError = ProviderConfigurationError


@dataclass(frozen=True)
class ProviderSettings:
    """Runtime settings shared by provider selection and provider adapters."""

    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    openai_base_url: str = DEFAULT_OPENAI_BASE_URL
    openai_api_key: str = ""
    reasoning_effort: str = DEFAULT_REASONING_EFFORT
    timeout_seconds: float = DEFAULT_PROVIDER_TIMEOUT_SECONDS
    temperature: float = DEFAULT_TEMPERATURE
    max_retries: int = DEFAULT_PROVIDER_RETRIES
    retry_backoff_seconds: float = DEFAULT_PROVIDER_RETRY_BACKOFF_SECONDS
    repair_attempts: int = DEFAULT_PROVIDER_REPAIR_ATTEMPTS
    guardrail_repair_attempts: int = DEFAULT_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS
    context_tokens: int = DEFAULT_PROVIDER_CONTEXT_TOKENS
    max_output_tokens: int = DEFAULT_PROVIDER_MAX_OUTPUT_TOKENS
    max_prompt_chars: int = DEFAULT_PROVIDER_MAX_PROMPT_CHARS

    def __post_init__(self) -> None:
        if not isinstance(self.provider, str) or not isinstance(self.model, str):
            raise ProviderConfigurationError(
                "HMDA_PROVIDER and HMDA_MODEL must be strings"
            )
        if not self.provider.strip():
            raise ProviderConfigurationError("HMDA_PROVIDER must not be empty")
        if not self.model.strip():
            raise ProviderConfigurationError("HMDA_MODEL must not be empty")
        parsed = urlparse(self.ollama_base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ProviderConfigurationError("OLLAMA_BASE_URL must be an HTTP(S) URL")
        parsed_openai = urlparse(self.openai_base_url)
        if parsed_openai.scheme not in {"http", "https"} or not parsed_openai.netloc:
            raise ProviderConfigurationError("OPENAI_BASE_URL must be an HTTP(S) URL")
        if self.reasoning_effort not in {"low", "medium", "high", "xhigh", "max"}:
            raise ProviderConfigurationError(
                "OPENAI_REASONING_EFFORT must be low, medium, high, xhigh, or max"
            )
        if self.timeout_seconds <= 0:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_TIMEOUT_SECONDS must be positive"
            )
        if self.temperature < 0:
            raise ProviderConfigurationError("HMDA_TEMPERATURE cannot be negative")
        if self.max_retries < 0:
            raise ProviderConfigurationError("HMDA_PROVIDER_RETRIES cannot be negative")
        if self.retry_backoff_seconds < 0:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_RETRY_BACKOFF_SECONDS cannot be negative"
            )
        if self.repair_attempts not in {0, 1}:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_REPAIR_ATTEMPTS must be 0 or 1"
            )
        if self.guardrail_repair_attempts not in {0, 1}:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS must be 0 or 1"
            )
        if self.context_tokens <= 0:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_CONTEXT_TOKENS must be positive"
            )
        if self.max_output_tokens <= 0 or self.max_output_tokens >= self.context_tokens:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_MAX_OUTPUT_TOKENS must be positive and smaller than the context window"
            )
        if self.max_prompt_chars <= 0:
            raise ProviderConfigurationError(
                "HMDA_PROVIDER_MAX_PROMPT_CHARS must be positive"
            )


def _dotenv_values(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE pairs without overriding process environment."""
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "=" not in stripped:
            raise ProviderConfigurationError(f"Invalid .env line {line_number}")
        key, value = stripped.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ProviderConfigurationError(f"Invalid .env line {line_number}")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def _setting(environment: Mapping[str, str], dotenv: Mapping[str, str], name: str, default: str) -> str:
    value = environment.get(name, dotenv.get(name, default))
    return value.strip()


def load_runtime_setting(
    name: str,
    default: str,
    *,
    environment: Mapping[str, str] | None = None,
    dotenv_path: Path | str = DEFAULT_DOTENV_PATH,
) -> str:
    """Load a non-provider runtime setting with the same .env precedence."""
    environment = os.environ if environment is None else environment
    return _setting(environment, _dotenv_values(Path(dotenv_path)), name, default)


def load_provider_settings(
    *,
    environment: Mapping[str, str] | None = None,
    dotenv_path: Path | str = DEFAULT_DOTENV_PATH,
) -> ProviderSettings:
    """Load provider settings, preferring process environment over ``.env``."""
    environment = os.environ if environment is None else environment
    dotenv = _dotenv_values(Path(dotenv_path))
    try:
        timeout = float(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_TIMEOUT_SECONDS",
                str(DEFAULT_PROVIDER_TIMEOUT_SECONDS),
            )
        )
        temperature = float(
            _setting(
                environment,
                dotenv,
                "HMDA_TEMPERATURE",
                str(DEFAULT_TEMPERATURE),
            )
        )
        retries = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_RETRIES",
                str(DEFAULT_PROVIDER_RETRIES),
            )
        )
        retry_backoff = float(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_RETRY_BACKOFF_SECONDS",
                str(DEFAULT_PROVIDER_RETRY_BACKOFF_SECONDS),
            )
        )
        repair_attempts = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_REPAIR_ATTEMPTS",
                str(DEFAULT_PROVIDER_REPAIR_ATTEMPTS),
            )
        )
        guardrail_repair_attempts = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS",
                str(DEFAULT_PROVIDER_GUARDRAIL_REPAIR_ATTEMPTS),
            )
        )
        context_tokens = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_CONTEXT_TOKENS",
                str(DEFAULT_PROVIDER_CONTEXT_TOKENS),
            )
        )
        max_output_tokens = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_MAX_OUTPUT_TOKENS",
                str(DEFAULT_PROVIDER_MAX_OUTPUT_TOKENS),
            )
        )
        max_prompt_chars = int(
            _setting(
                environment,
                dotenv,
                "HMDA_PROVIDER_MAX_PROMPT_CHARS",
                str(DEFAULT_PROVIDER_MAX_PROMPT_CHARS),
            )
        )
    except ValueError as exc:
        raise ProviderConfigurationError(
            "Provider numeric settings must be valid numbers"
        ) from exc

    return ProviderSettings(
        provider=_setting(environment, dotenv, "HMDA_PROVIDER", DEFAULT_PROVIDER).lower(),
        model=_setting(environment, dotenv, "HMDA_MODEL", DEFAULT_MODEL),
        ollama_base_url=_setting(
            environment, dotenv, "OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL
        ).rstrip("/"),
        openai_base_url=_setting(
            environment, dotenv, "OPENAI_BASE_URL", DEFAULT_OPENAI_BASE_URL
        ).rstrip("/"),
        openai_api_key=_setting(environment, dotenv, "OPENAI_API_KEY", ""),
        reasoning_effort=_setting(
            environment, dotenv, "OPENAI_REASONING_EFFORT", DEFAULT_REASONING_EFFORT
        ).lower(),
        timeout_seconds=timeout,
        temperature=temperature,
        max_retries=retries,
        retry_backoff_seconds=retry_backoff,
        repair_attempts=repair_attempts,
        guardrail_repair_attempts=guardrail_repair_attempts,
        context_tokens=context_tokens,
        max_output_tokens=max_output_tokens,
        max_prompt_chars=max_prompt_chars,
    )
