from pathlib import Path

import pytest

from hmda_explorer.config import (
    DEFAULT_MODEL,
    ProviderSettings,
    load_provider_settings,
)
from hmda_explorer.providers.contract import (
    ProviderConfigurationError,
    RetryingProvider,
    create_provider,
)
from hmda_explorer.providers.ollama import OllamaProvider


def test_dotenv_settings_are_loaded_and_process_environment_wins(tmp_path: Path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(
        "HMDA_PROVIDER=ollama\n"
        "HMDA_MODEL=dotenv-model\n"
        "OLLAMA_BASE_URL=http://example.test:11434/\n"
        "HMDA_PROVIDER_TIMEOUT_SECONDS=12\n"
        "HMDA_TEMPERATURE=0.2\n",
        encoding="utf-8",
    )

    settings = load_provider_settings(
        environment={"HMDA_MODEL": "environment-model"},
        dotenv_path=dotenv,
    )

    assert settings.provider == "ollama"
    assert settings.model == "environment-model"
    assert settings.ollama_base_url == "http://example.test:11434"
    assert settings.timeout_seconds == 12
    assert settings.temperature == 0.2
    assert settings.max_retries == 3
    assert settings.repair_attempts == 0


def test_default_settings_use_llama3_without_a_dotenv_file(tmp_path: Path):
    settings = load_provider_settings(environment={}, dotenv_path=tmp_path / ".env")
    assert settings.provider == "ollama"
    assert settings.model == DEFAULT_MODEL


def test_invalid_provider_settings_are_rejected():
    with pytest.raises(ProviderConfigurationError):
        ProviderSettings(ollama_base_url="not-a-url")


def test_factory_selects_ollama_without_model_specific_contract_changes():
    provider = create_provider(ProviderSettings(model="alternate-model"))
    assert isinstance(provider, RetryingProvider)
    assert isinstance(provider.provider, OllamaProvider)
    assert provider.model_name == "alternate-model"


def test_factory_rejects_unknown_provider():
    with pytest.raises(ProviderConfigurationError):
        create_provider(ProviderSettings(provider="unknown"))
