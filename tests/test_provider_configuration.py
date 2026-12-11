from pathlib import Path

import pytest

from hmda_explorer.config import (
    DEFAULT_MODEL,
    ProviderSettings,
    load_provider_settings,
)
from hmda_explorer.providers.contract import (
    ProviderConfigurationError,
)
from hmda_explorer.providers.client import (
    OllamaClient,
    OpenAIClient,
    create_client,
)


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
    assert settings.context_tokens == 16_384
    assert settings.max_output_tokens == 1_024
    assert settings.max_prompt_chars == 48_000


def test_default_settings_use_openai_terra_without_a_dotenv_file(tmp_path: Path):
    settings = load_provider_settings(environment={}, dotenv_path=tmp_path / ".env")
    assert settings.provider == "openai"
    assert settings.model == DEFAULT_MODEL == "gpt-6.1-terra"


def test_invalid_provider_settings_are_rejected():
    with pytest.raises(ProviderConfigurationError):
        ProviderSettings(ollama_base_url="not-a-url")


def test_client_selects_ollama_without_model_specific_contract_changes():
    provider = create_client(
        ProviderSettings(provider="ollama", model="alternate-model")
    )
    assert isinstance(provider, OllamaClient)
    assert provider.model_name == "alternate-model"
    assert provider.settings.max_retries == 3


def test_client_selects_openai_with_configured_api_key():
    provider = create_client(
        ProviderSettings(provider="openai", openai_api_key="test-key")
    )

    assert isinstance(provider, OpenAIClient)
    assert provider.model_name == "gpt-6.1-terra"


def test_client_rejects_unknown_provider():
    with pytest.raises(ProviderConfigurationError):
        create_client(ProviderSettings(provider="unknown"))
