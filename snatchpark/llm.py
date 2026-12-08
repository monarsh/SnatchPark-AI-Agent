"""MiniMax chat client (OpenAI-compatible endpoint). Uses only the Python standard library."""

from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.request

from .config import Config

log = logging.getLogger("snatchpark.llm")

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


class LLMError(Exception):
    def __init__(self, message: str, status: int = 0):
        super().__init__(message)
        self.status = status


def _try_next_model(exc: LLMError) -> bool:
    """True when another model can help: the model is gone (404), or it is rate limited (429).

    OpenRouter free models have a rate limit for each model, so the next free model can still work.
    """
    if exc.status in (404, 429):
        return True
    text = str(exc).lower()
    return exc.status == 400 and "model" in text and (
        "no longer available" in text or "not found" in text or "not exist" in text
        or "not support" in text or "invalid" in text or "unknown" in text
    )


def _tools_unsupported(exc: LLMError) -> bool:
    text = str(exc).lower()
    return exc.status in (400, 404) and ("tool" in text or "function" in text) and (
        "support" in text or "endpoint" in text
    )


def strip_thinking(text: str) -> str:
    """Remove the <think>...</think> reasoning block that MiniMax models put in the answer."""
    text = _THINK_RE.sub("", text or "")
    if "</think>" in text:  # unbalanced block: keep the text after the last close tag
        text = text.rsplit("</think>", 1)[1]
    return text.strip()


class MiniMaxClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.active_model = cfg.minimax_model

    def candidate_models(self) -> list:
        models = [self.active_model, self.cfg.minimax_model]
        models += [m.strip() for m in self.cfg.minimax_fallback_models.split(",")]
        seen, out = set(), []
        for m in models:
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        return out

    def chat(self, messages: list, tools: list | None = None) -> dict:
        """Call the model. If MiniMax says the model is gone, try the fallback models in order."""
        last: LLMError | None = None
        for model in self.candidate_models():
            try:
                try:
                    msg = self._chat_model(model, messages, tools)
                except LLMError as exc:
                    if not (tools and _tools_unsupported(exc)):
                        raise
                    log.warning("Model %s does not support tools. Memory tools are off for this call.", model)
                    msg = self._chat_model(model, messages, None)
            except LLMError as exc:
                if not _try_next_model(exc):
                    raise
                log.warning("Model %s is not available, trying the next model: %s", model, exc)
                last = exc
                continue
            if model != self.active_model:
                log.warning("Using model %s. Set MINIMAX_MODEL=%s in the config to remove this warning.",
                            model, model)
                self.active_model = model
            return msg
        raise LLMError(f"No configured model is available. Last error: {last}. "
                       "Check MINIMAX_MODEL and MINIMAX_FALLBACK_MODELS in /etc/snatchpark/snatchpark.env.",
                       last.status if last else 404)

    def _chat_model(self, model: str, messages: list, tools: list | None) -> dict:
        body = {
            "model": model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        data = self._post("/chat/completions", body)

        base = data.get("base_resp") or {}
        if base.get("status_code") not in (None, 0):
            raise LLMError(f"MiniMax error {base.get('status_code')}: {base.get('status_msg')}", 400)
        choices = data.get("choices") or []
        if not choices or "message" not in choices[0]:
            raise LLMError(f"Unexpected MiniMax response: {json.dumps(data)[:300]}")
        return choices[0]["message"]

    def _post(self, path: str, body: dict) -> dict:
        url = self.cfg.minimax_base_url.rstrip("/") + path
        payload = json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.cfg.minimax_api_key:
            headers["Authorization"] = "Bearer " + self.cfg.minimax_api_key
        if "openrouter.ai" in url:
            headers["X-Title"] = "SnatchPark AI Agent"

        last_error, last_status = "", 0
        for attempt in range(3):
            req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=self.cfg.llm_timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                last_error, last_status = f"HTTP {exc.code}: {detail}", exc.code
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"connection error: {exc}"
            except json.JSONDecodeError as exc:
                last_error = f"invalid JSON from model: {exc}"
                break
            log.warning("MiniMax request failed (attempt %d): %s", attempt + 1, last_error)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        if last_status == 402:
            last_error += (" -- The account has no credit. Add credit, or use free MiniMax models: "
                           "sudo ./install.sh --openrouter-key KEY (free key at https://openrouter.ai/keys).")
        raise LLMError(f"Model request failed: {last_error}", last_status)
