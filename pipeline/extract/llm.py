"""Minimal client for a local Ollama server, with JSON-schema constrained output."""
from __future__ import annotations

import json
import os

import requests

from ..config import load_settings


class LLMUnavailable(RuntimeError):
    pass


class LocalLLM:
    def __init__(self, model: str | None = None) -> None:
        cfg = load_settings()["llm"]
        self.host = cfg["host"].rstrip("/")
        self.model = model or cfg["model"]
        self.num_ctx = int(cfg["context_tokens"])
        self.timeout = float(cfg["timeout_seconds"])
        # Cap on answer length: a runaway answer on a dense table was hitting the timeout.
        self.max_output = int(cfg.get("max_output_tokens", 3072))
        # On a GitHub runner the whole machine is ours: the workflow sets LLM_CPU_THREADS=0.
        self.threads = int(os.environ.get("LLM_CPU_THREADS", cfg.get("cpu_threads", 0)))

    def check(self) -> None:
        try:
            tags = requests.get(f"{self.host}/api/tags", timeout=5).json()
        except requests.RequestException:
            raise LLMUnavailable(
                f"Ollama is not running at {self.host}. Install it from ollama.com, then run: "
                f"ollama pull {self.model}")
        names = {m["name"] for m in tags.get("models", [])}
        if self.model not in names and f"{self.model}:latest" not in names:
            raise LLMUnavailable(f"Model '{self.model}' is not downloaded. Run: ollama pull {self.model}")

    def json_chat(self, system: str, user: str, schema: dict) -> dict:
        """Ask for an answer that must match `schema`. Deterministic (temperature 0)."""
        r = requests.post(f"{self.host}/api/chat", timeout=self.timeout, json={
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "format": schema,
            "stream": False,
            "think": False,
            "options": {"temperature": 0, "num_ctx": self.num_ctx, "num_predict": self.max_output,
                        **({"num_thread": self.threads} if self.threads > 0 else {})},
        })
        r.raise_for_status()
        content = r.json()["message"]["content"]
        try:
            return json.loads(content)
        except json.JSONDecodeError as e:
            raise ValueError(f"Model returned invalid JSON: {content[:200]}") from e
