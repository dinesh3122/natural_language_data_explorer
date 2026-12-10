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
DEFAULT_PROVIDER = "ollama"
DEFAULT_MODEL = "llama3:latest"
DEFAULT_OLLAMA_BASE_URL = "http://127.0.0.1:11434"
DEFAULT_PROVIDER_TIMEOUT_SECONDS = 60.0
DEFAULT_TEMPERATURE = 0.0
DEFAULT_PROVIDER_RETRIES = 3
DEFAULT_PROVIDER_RETRY_BACKOFF_SECONDS = 0.25
DEFAULT_PROVIDER_REPAIR_ATTEMPTS = 0
DEFAULT_DOTENV_PATH = PROJECT_ROOT / ".env"


# Backward-compatible name for callers of the configuration module.
ConfigurationError = ProviderConfigurationError


@dataclass(frozen=True)
class ProviderSettings:
    """Runtime settings shared by provider selection and provider adapters."""

    provider: str = DEFAULT_PROVIDER
    model: str = DEFAULT_MODEL
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    timeout_seconds: float = DEFAULT_PROVIDER_TIMEOUT_SECONDS
    temperature: float = DEFAULT_TEMPERATURE
    max_retries: int = DEFAULT_PROVIDER_RETRIES
    retry_backoff_seconds: float = DEFAULT_PROVIDER_RETRY_BACKOFF_SECONDS
    repair_attempts: int = DEFAULT_PROVIDER_REPAIR_ATTEMPTS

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
        timeout_seconds=timeout,
        temperature=temperature,
        max_retries=retries,
        retry_backoff_seconds=retry_backoff,
        repair_attempts=repair_attempts,
    )
