"""Configuration. Values come from environment variables, then the config file, then defaults."""

from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_CONFIG_PATH = "/etc/snatchpark/snatchpark.env"

DEFAULT_SYSTEM_PROMPT = (
    "You are SnatchPark, a helpful AI agent. You have a long-term memory that is shared "
    "across all chat sessions, both the web chat and the API chat. "
    "When the user tells you a durable fact or preference, or asks you to remember something, "
    "call save_memory. When you need information from earlier sessions, call search_memory. "
    "When the user asks you to forget something, call delete_memory. Be concise and accurate."
)


def _read_env_file(path: str) -> dict:
    values: dict = {}
    if not path or not os.path.isfile(path):
        return values
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            values[key.strip()] = value
    return values


@dataclass
class Config:
    minimax_api_key: str = ""
    minimax_base_url: str = "https://api.minimax.io/v1"
    minimax_model: str = "MiniMax-M3"
    minimax_fallback_models: str = "MiniMax-M4,MiniMax-M3,MiniMax-M2.7,MiniMax-M2.5"
    auto_free_models: bool = True
    free_model_exclude: str = "gemma,qwen,scaledown/toolcall,lyria,stealth/"
    free_model_prefer: str = "nemotron-3-ultra,nemotron-3.5-super,particle,nemotron-3.5-lightning,flint"
    temperature: float = 1.0
    llm_timeout: int = 120
    host: str = "0.0.0.0"
    port: int = 8088
    agent_api_key: str = ""
    db_path: str = "/var/lib/snatchpark/memory.db"
    max_history: int = 20
    max_tool_rounds: int = 5
    memory_context: int = 8
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    config_path: str = ""


def load_config(path: str | None = None) -> Config:
    path = path or os.environ.get("SNATCHPARK_CONFIG", DEFAULT_CONFIG_PATH)
    file_values = _read_env_file(path)

    def get(key: str, default):
        value = os.environ.get(key, file_values.get(key))
        if value is None or value == "":
            return default
        if isinstance(default, bool):
            return value.lower() in ("1", "true", "yes", "on")
        if isinstance(default, int):
            return int(value)
        if isinstance(default, float):
            return float(value)
        return value

    d = Config()
    return Config(
        minimax_api_key=get("MINIMAX_API_KEY", d.minimax_api_key),
        minimax_base_url=get("MINIMAX_BASE_URL", d.minimax_base_url),
        minimax_model=get("MINIMAX_MODEL", d.minimax_model),
        minimax_fallback_models=get("MINIMAX_FALLBACK_MODELS", d.minimax_fallback_models),
        auto_free_models=get("AUTO_FREE_MODELS", d.auto_free_models),
        free_model_exclude=get("FREE_MODEL_EXCLUDE", d.free_model_exclude),
        free_model_prefer=get("FREE_MODEL_PREFER", d.free_model_prefer),
        temperature=get("MINIMAX_TEMPERATURE", d.temperature),
        llm_timeout=get("LLM_TIMEOUT", d.llm_timeout),
        host=get("AGENT_HOST", d.host),
        port=get("AGENT_PORT", d.port),
        agent_api_key=get("AGENT_API_KEY", d.agent_api_key),
        db_path=get("AGENT_DB_PATH", d.db_path),
        max_history=get("AGENT_MAX_HISTORY", d.max_history),
        max_tool_rounds=get("AGENT_MAX_TOOL_ROUNDS", d.max_tool_rounds),
        memory_context=get("AGENT_MEMORY_CONTEXT", d.memory_context),
        system_prompt=get("AGENT_SYSTEM_PROMPT", d.system_prompt),
        config_path=path,
    )
