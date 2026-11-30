"""Configuration must come from the runtime environment only, and must never leak secrets."""

import ssl

import pytest

from statpivot.config import ConfigError, build_ssl_context, fingerprint, load_config


def test_no_configuration_means_mock_mode():
    config = load_config({})
    assert not config.llm.enabled
    assert config.llm.base_url is None
    assert config.describe()["llm"]["mode"] == "mock"


def test_environment_variables_enable_live_mode():
    config = load_config({"LLM_BASE_URL": "https://proxy.test/v1/", "LLM_API_KEY": "k-123",
                          "LLM_MODEL": "model-alias"})
    assert config.llm.enabled
    assert config.llm.base_url == "https://proxy.test/v1"


def test_key_can_come_from_a_mounted_secret_file(tmp_path):
    secret = tmp_path / "key"
    secret.write_text("from-file\n", encoding="utf-8")
    config = load_config({"LLM_BASE_URL": "https://proxy.test/v1", "LLM_API_KEY_FILE": str(secret),
                          "LLM_MODEL": "m"})
    assert config.llm.api_key == "from-file"


def test_environment_overrides_yaml_file(tmp_path):
    secret = tmp_path / "key"
    secret.write_text("yaml-file-key", encoding="utf-8")
    yaml_file = tmp_path / "config.yaml"
    yaml_file.write_text(
        "llm:\n  base_url: https://yaml.test/v1\n  model: yaml-model\n"
        f"  api_key_file: {secret}\n  reasoning_effort_assess: high\n", encoding="utf-8")
    config = load_config({"STATPIVOT_CONFIG": str(yaml_file), "LLM_MODEL": "env-model"})
    assert config.llm.base_url == "https://yaml.test/v1"
    assert config.llm.model == "env-model"
    assert config.llm.api_key == "yaml-file-key"
    assert config.llm.reasoning_effort_assess == "high"


def test_description_never_contains_the_key_or_full_url():
    config = load_config({"LLM_BASE_URL": "https://proxy.test/secret-path/v1", "LLM_API_KEY": "sk-very-secret",
                          "LLM_MODEL": "m"})
    text = repr(config) + str(config.describe())
    assert "sk-very-secret" not in text
    assert "secret-path" not in str(config.describe())
    assert config.describe()["llm"]["key_fingerprint"] == fingerprint("sk-very-secret")


@pytest.mark.parametrize("env", [
    {"LLM_BASE_URL": "http://remote.test/v1"},
    {"LLM_BASE_URL": "not a url"},
    {"LLM_REASONING_EFFORT_ASSESS": "extreme"},
    {"LLM_TIMEOUT_S": "-1"},
    {"LLM_CA_BUNDLE": "/does/not/exist.pem"},
    {"LLM_API_KEY_FILE": "/does/not/exist"},
    {"STATPIVOT_CONFIG": "/does/not/exist.yaml"},
])
def test_invalid_configuration_is_rejected(env):
    with pytest.raises(ConfigError):
        load_config(env)


def test_plain_http_is_allowed_only_for_localhost():
    assert load_config({"LLM_BASE_URL": "http://localhost:4000/v1"}).llm.base_url == "http://localhost:4000/v1"


def test_tls_verification_is_always_on():
    context = build_ssl_context(load_config({}).llm)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname
