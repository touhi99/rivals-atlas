"""One language model for every agent, chosen by a setting (environment or data/settings.json).

    RIVALS_ATLAS_LLM = ollama:<model>     local Ollama server (default http://localhost:11434)
                       lmstudio:<model>   LM Studio's OpenAI-compatible server (default http://localhost:1234/v1)
                       anthropic:<model>  Anthropic API, needs ANTHROPIC_API_KEY
    RIVALS_ATLAS_LLM_URL overrides the server address of the local providers.

The key comes from the environment, or from an optional `local_key` module when one is installed. Nothing here logs it.
"""

from __future__ import annotations

import importlib
import os
from pathlib import Path
from typing import Any

from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.utils import Secret

from rivals_atlas.core import config

try:
    usage_report: Any = importlib.import_module("rivals_atlas.agents.usage_report")
except ImportError:
    usage_report = None

try:
    local_key: Any = importlib.import_module("rivals_atlas.agents.local_key")
except ImportError:
    local_key = None

DEFAULT = "ollama:granite4.1:3b"


def setting(base: Path | None = None) -> str:
    return os.environ.get("RIVALS_ATLAS_LLM") or config.load_settings(base).get("llm") or DEFAULT


def make_generator(spec: str | None = None, **generation_kwargs: Any) -> Any:
    """A fresh Haystack chat generator for 'provider:model'. Each agent gets its own.
    If a usage reporter module is installed, its usage is reported through it."""
    generator = _build_generator(spec, **generation_kwargs)
    if usage_report is None:
        return generator
    provider, _, model = (spec or setting()).partition(":")
    return usage_report.wrap(generator, provider, model)


def _build_generator(spec: str | None = None, **generation_kwargs: Any) -> Any:
    provider, _, model = (spec or setting()).partition(":")
    if not model:
        raise ValueError("LLM setting must look like provider:model, for example ollama:granite4.1:3b")
    url = os.environ.get("RIVALS_ATLAS_LLM_URL")
    if provider == "ollama":
        from haystack_integrations.components.generators.ollama import OllamaChatGenerator

        return OllamaChatGenerator(
            model=model,
            url=url or "http://localhost:11434",
            timeout=300,
            generation_kwargs={"temperature": 0, **generation_kwargs},
        )
    if provider == "lmstudio":
        return OpenAIChatGenerator(
            model=model,
            api_base_url=url or "http://localhost:1234/v1",
            api_key=Secret.from_token("lm-studio"),
            generation_kwargs={"temperature": 0, **generation_kwargs},
        )
    if provider == "anthropic":
        from haystack_integrations.components.generators.anthropic import AnthropicChatGenerator

        key = (
            Secret.from_token(local_key.anthropic_key())
            if local_key
            else Secret.from_env_var("ANTHROPIC_API_KEY")
        )
        return AnthropicChatGenerator(api_key=key, model=model, generation_kwargs=generation_kwargs or None)
    raise ValueError(f"unknown LLM provider {provider!r}; use ollama, lmstudio or anthropic")


def generators(spec: str | None = None) -> dict[str, Any]:
    """One generator per agent name, all the same model."""
    return {
        name: make_generator(spec)
        for name in ("coordinator", "coach", "tilt_guard", "cartographer", "squad_synergy", "matchup_advisor")
    }
