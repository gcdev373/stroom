"""Runtime configuration.

Nothing environment-specific lives in the repository. Every endpoint, key and certificate is
supplied at deploy time or run time, resolved with this precedence (highest first):

1. Environment variable, e.g. ``LLM_API_KEY``.
2. ``<NAME>_FILE`` environment variable naming a file whose contents are the value, e.g.
   ``LLM_API_KEY_FILE=/run/secrets/llm_api_key`` (the usual way container platforms mount secrets).
3. The YAML file named by ``STATPIVOT_CONFIG``.
4. Built-in defaults, which never contain an endpoint or a secret.

If the LLM base URL, key or model are not all available the application runs in mock AI mode
rather than falling back to any public endpoint.
"""

from __future__ import annotations

import hashlib
import os
import ssl
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

import yaml

PROTOTYPE_ROOT = Path(__file__).resolve().parent.parent

# Maps each setting to (environment variable, path within the YAML config file).
_SETTINGS: dict[str, tuple[str, tuple[str, ...]]] = {
    "llm_base_url": ("LLM_BASE_URL", ("llm", "base_url")),
    "llm_api_key": ("LLM_API_KEY", ("llm", "api_key")),
    "llm_model": ("LLM_MODEL", ("llm", "model")),
    "llm_reasoning_effort_assess": ("LLM_REASONING_EFFORT_ASSESS", ("llm", "reasoning_effort_assess")),
    "llm_reasoning_effort_propose": ("LLM_REASONING_EFFORT_PROPOSE", ("llm", "reasoning_effort_propose")),
    "llm_max_context_tokens": ("LLM_MAX_CONTEXT_TOKENS", ("llm", "max_context_tokens")),
    "llm_timeout_s": ("LLM_TIMEOUT_S", ("llm", "timeout_s")),
    "llm_ca_bundle": ("LLM_CA_BUNDLE", ("llm", "ca_bundle")),
    "data_dir": ("STATPIVOT_DATA_DIR", ("paths", "data_dir")),
    "state_db": ("STATPIVOT_STATE_DB", ("paths", "state_db")),
    "audit_dir": ("STATPIVOT_AUDIT_DIR", ("paths", "audit_dir")),
    "schema_dir": ("STATPIVOT_SCHEMA_DIR", ("paths", "schema_dir")),
}

_DEFAULTS: dict[str, Any] = {
    "llm_reasoning_effort_assess": "medium",
    "llm_reasoning_effort_propose": "low",
    "llm_max_context_tokens": 200_000,
    "llm_timeout_s": 120,
    "data_dir": str(PROTOTYPE_ROOT / "data"),
    "state_db": str(PROTOTYPE_ROOT / "state" / "state.sqlite"),
    "audit_dir": str(PROTOTYPE_ROOT / "audit"),
    "schema_dir": str(PROTOTYPE_ROOT.parent.parent.parent / "event-json" / "schema"),
}

_VALID_EFFORTS = {"minimal", "low", "medium", "high"}


class ConfigError(ValueError):
    """Raised when supplied configuration is present but invalid."""


@dataclass(frozen=True)
class LlmConfig:
    """Connection details for an OpenAI-compatible chat endpoint (e.g. a LiteLLM proxy)."""

    base_url: str | None
    api_key: str | None = field(repr=False)
    model: str | None
    reasoning_effort_assess: str
    reasoning_effort_propose: str
    max_context_tokens: int
    timeout_s: float
    ca_bundle: str | None

    @property
    def enabled(self) -> bool:
        """True when enough is configured to call a real model; otherwise mock AI mode is used."""
        return bool(self.base_url and self.api_key and self.model)

    def describe(self) -> dict[str, Any]:
        """A loggable description that never reveals the key or the full endpoint URL."""
        return {
            "mode": "live" if self.enabled else "mock",
            "host": urlparse(self.base_url).hostname if self.base_url else None,
            "model": self.model,
            "key_fingerprint": fingerprint(self.api_key),
            "ca_bundle": "custom" if self.ca_bundle else "system",
            "reasoning_effort": {
                "assess": self.reasoning_effort_assess,
                "propose": self.reasoning_effort_propose,
            },
        }


@dataclass(frozen=True)
class AppConfig:
    """All runtime configuration for the prototype."""

    llm: LlmConfig
    data_dir: Path
    state_db: Path
    audit_dir: Path
    schema_dir: Path

    def describe(self) -> dict[str, Any]:
        """A loggable description of the configuration, free of secrets."""
        return {
            "llm": self.llm.describe(),
            "data_dir": str(self.data_dir),
            "state_db": str(self.state_db),
            "audit_dir": str(self.audit_dir),
            "schema_dir": str(self.schema_dir),
        }


def fingerprint(secret: str | None) -> str | None:
    """Short, non-reversible fingerprint so operators can tell which key is in use without seeing it."""
    if not secret:
        return None
    return "sha256:" + hashlib.sha256(secret.encode("utf-8")).hexdigest()[:12]


def load_config(environ: Mapping[str, str] | None = None) -> AppConfig:
    """Resolve configuration from the environment, mounted secret files and an optional YAML file."""
    env = os.environ if environ is None else environ
    file_values = _load_yaml(env.get("STATPIVOT_CONFIG"))

    resolved: dict[str, Any] = {}
    for name, (env_name, yaml_path) in _SETTINGS.items():
        resolved[name] = _resolve(name, env_name, yaml_path, env, file_values)

    llm = LlmConfig(
        base_url=_clean_url(resolved["llm_base_url"]),
        api_key=resolved["llm_api_key"],
        model=resolved["llm_model"],
        reasoning_effort_assess=_effort(resolved["llm_reasoning_effort_assess"], "LLM_REASONING_EFFORT_ASSESS"),
        reasoning_effort_propose=_effort(resolved["llm_reasoning_effort_propose"], "LLM_REASONING_EFFORT_PROPOSE"),
        max_context_tokens=_positive_int(resolved["llm_max_context_tokens"], "LLM_MAX_CONTEXT_TOKENS"),
        timeout_s=float(_positive_int(resolved["llm_timeout_s"], "LLM_TIMEOUT_S")),
        ca_bundle=_existing_file(resolved["llm_ca_bundle"], "LLM_CA_BUNDLE"),
    )
    return AppConfig(
        llm=llm,
        data_dir=Path(resolved["data_dir"]).expanduser(),
        state_db=Path(resolved["state_db"]).expanduser(),
        audit_dir=Path(resolved["audit_dir"]).expanduser(),
        schema_dir=Path(resolved["schema_dir"]).expanduser(),
    )


def build_ssl_context(llm: LlmConfig) -> ssl.SSLContext:
    """TLS context for LLM calls.

    When a CA bundle is configured only that bundle is trusted, so an internal/organisation CA works
    without touching the system trust store. Hostname and certificate verification are always on.
    """
    if llm.ca_bundle:
        context = ssl.create_default_context(cafile=llm.ca_bundle)
    else:
        context = ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def _resolve(name: str,
             env_name: str,
             yaml_path: tuple[str, ...],
             env: Mapping[str, str],
             file_values: Mapping[str, Any]) -> Any:
    direct = env.get(env_name)
    if direct not in (None, ""):
        return direct.strip()

    file_ref = env.get(env_name + "_FILE")
    if file_ref:
        return _read_secret_file(file_ref, env_name + "_FILE")

    parent: Any = file_values
    for key in yaml_path[:-1]:
        parent = parent.get(key) if isinstance(parent, Mapping) else None
    if isinstance(parent, Mapping):
        value = parent.get(yaml_path[-1])
        if value not in (None, ""):
            return value
        # e.g. llm.api_key_file, for platforms that mount secrets as files.
        secret_file = parent.get(yaml_path[-1] + "_file")
        if secret_file:
            return _read_secret_file(str(secret_file), ".".join(yaml_path) + "_file")

    return _DEFAULTS.get(name)


def _load_yaml(path: str | None) -> Mapping[str, Any]:
    if not path:
        return {}
    config_path = Path(path).expanduser()
    if not config_path.is_file():
        raise ConfigError(f"STATPIVOT_CONFIG names a file that does not exist: {config_path}")
    with config_path.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle) or {}
    if not isinstance(loaded, Mapping):
        raise ConfigError(f"Configuration file {config_path} must contain a YAML mapping")
    return loaded


def _read_secret_file(path: str, label: str) -> str:
    secret_path = Path(path).expanduser()
    if not secret_path.is_file():
        raise ConfigError(f"{label} names a file that does not exist: {secret_path}")
    value = secret_path.read_text(encoding="utf-8").strip()
    if not value:
        raise ConfigError(f"{label} names an empty file: {secret_path}")
    return value


def _clean_url(url: Any) -> str | None:
    if not url:
        return None
    text = str(url).strip().rstrip("/")
    parsed = urlparse(text)
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ConfigError("LLM_BASE_URL must be an absolute http(s) URL")
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ConfigError("LLM_BASE_URL must use https unless it points at localhost")
    return text


def _effort(value: Any, label: str) -> str:
    text = str(value).strip().lower()
    if text not in _VALID_EFFORTS:
        raise ConfigError(f"{label} must be one of {sorted(_VALID_EFFORTS)}")
    return text


def _positive_int(value: Any, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{label} must be a positive integer") from exc
    if number <= 0:
        raise ConfigError(f"{label} must be a positive integer")
    return number


def _existing_file(value: Any, label: str) -> str | None:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if not path.is_file():
        raise ConfigError(f"{label} names a file that does not exist: {path}")
    return str(path)
