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


def split_thinking(msg: dict) -> tuple:
    """Return (thinking, answer) from a model message.

    Thinking comes from the `reasoning` / `reasoning_content` field (Ollama, OpenRouter, DeepSeek style)
    or from <think>...</think> blocks in the content (MiniMax style).
    """
    parts = []
    for key in ("reasoning_content", "reasoning"):
        value = msg.get(key)
        if isinstance(value, str) and value.strip():
            parts.append(value.strip())
            break
    content = msg.get("content") or ""
    if not isinstance(content, str):
        content = ""
    parts += [p.strip() for p in re.findall(r"<think>(.*?)</think>", content, re.DOTALL) if p.strip()]
    rest = _THINK_RE.sub("", content)
    if "</think>" in rest:  # unbalanced block: the text before the close tag is thinking
        head, rest = rest.rsplit("</think>", 1)
        if head.replace("<think>", "").strip():
            parts.append(head.replace("<think>", "").strip())
    return "\n\n".join(parts), rest.strip()


class MiniMaxClient:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.active_model = cfg.minimax_model
        self._free_cache: list = []
        self._free_cache_time = 0.0

    def _is_openrouter(self) -> bool:
        return "openrouter.ai" in self.cfg.minimax_base_url

    def discover_free_models(self) -> list:
        """Read the live model list (OpenRouter) and return free models that support tool calls.

        Only used when the base URL is OpenRouter and AUTO_FREE_MODELS is on. Cached for 1 hour.
        """
        if not (self.cfg.auto_free_models and self._is_openrouter()):
            return []
        if self._free_cache and time.time() - self._free_cache_time < 3600:
            return self._free_cache
        url = self.cfg.minimax_base_url.rstrip("/") + "/models"
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8")).get("data") or []
        except (OSError, ValueError) as exc:
            log.warning("Cannot read the free model list: %s", exc)
            return []
        exclude = [e.strip().lower() for e in self.cfg.free_model_exclude.split(",") if e.strip()]
        prefer = [w.strip().lower() for w in self.cfg.free_model_prefer.split(",") if w.strip()]
        found = []
        for m in data:
            mid = str(m.get("id", ""))
            price = m.get("pricing") or {}
            params = m.get("supported_parameters") or []
            if str(price.get("prompt")) != "0" or str(price.get("completion")) != "0":
                continue
            if "tools" not in params or any(e in mid.lower() for e in exclude):
                continue
            rank = next((i for i, w in enumerate(prefer) if w in mid.lower()), len(prefer))
            found.append((mid == "openrouter/free", rank, -int(m.get("context_length") or 0), mid))
        # Preferred models first, then the largest context, the random router last.
        found.sort()
        self._free_cache = [item[-1] for item in found]
        self._free_cache_time = time.time()
        log.info("Free models with tool support: %s", ", ".join(self._free_cache) or "(none)")
        return self._free_cache

    def candidate_models(self) -> list:
        models = [self.active_model, self.cfg.minimax_model]
        models += [m.strip() for m in self.cfg.minimax_fallback_models.split(",")]
        seen, out = set(), []
        for m in models:
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        return out

    def chat(self, messages: list, tools: list | None = None, on_delta=None) -> dict:
        """Call the model. If a model is gone or rate limited, try the fallback models in order.

        If all configured models fail on OpenRouter, try the free models from the live model list.
        With on_delta(kind, text), the answer is streamed: kind is "thinking" or "content".
        """
        last: LLMError | None = None
        tried: set = set()
        queue = self.candidate_models() + ["__discover__"]
        while queue:
            model = queue.pop(0)
            if model == "__discover__":
                extra = [m for m in self.discover_free_models() if m not in tried]
                if extra:
                    log.warning("All configured models failed. Trying free models from the live list.")
                    picked = extra[:5]
                    if "openrouter/free" in extra and "openrouter/free" not in picked:
                        picked.append("openrouter/free")
                    queue.extend(picked)
                continue
            if model in tried:
                continue
            tried.add(model)
            try:
                try:
                    msg = self._chat_model(model, messages, tools, on_delta)
                except LLMError as exc:
                    if not (tools and _tools_unsupported(exc)):
                        raise
                    log.warning("Model %s does not support tools. Memory tools are off for this call.", model)
                    msg = self._chat_model(model, messages, None, on_delta)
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

    def _chat_model(self, model: str, messages: list, tools: list | None, on_delta=None) -> dict:
        body = {
            "model": model,
            "messages": messages,
            "temperature": self.cfg.temperature,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if on_delta is not None:
            body["stream"] = True
            return self._stream(body, on_delta)
        data = self._post("/chat/completions", body)

        base = data.get("base_resp") or {}
        if base.get("status_code") not in (None, 0):
            raise LLMError(f"MiniMax error {base.get('status_code')}: {base.get('status_msg')}", 400)
        choices = data.get("choices") or []
        if not choices or "message" not in choices[0]:
            raise LLMError(f"Unexpected MiniMax response: {json.dumps(data)[:300]}")
        return choices[0]["message"]

    def _open(self, path: str, body: dict):
        """POST the body and return the open HTTP response. Retries on 429, 5xx and connection errors."""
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
                return urllib.request.urlopen(req, timeout=self.cfg.llm_timeout)
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode("utf-8", "replace")[:300]
                last_error, last_status = f"HTTP {exc.code}: {detail}", exc.code
                if exc.code not in (429, 500, 502, 503, 504):
                    break
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = f"connection error: {exc}"
            log.warning("Model request failed (attempt %d): %s", attempt + 1, last_error)
            if attempt < 2:
                time.sleep(1.5 * (attempt + 1))
        if last_status == 402:
            last_error += (" -- The account has no credit. Add credit, or use a free model: "
                           "sudo ./install.sh --local (this CPU) or --openrouter-key KEY (https://openrouter.ai/keys).")
        raise LLMError(f"Model request failed: {last_error}", last_status)

    def _post(self, path: str, body: dict) -> dict:
        try:
            with self._open(path, body) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise LLMError(f"Model request failed: invalid JSON from model: {exc}")
        except (TimeoutError, OSError) as exc:
            raise LLMError(f"Model request failed: connection error: {exc}")

    def _stream(self, body: dict, on_delta) -> dict:
        """Read a streamed (SSE) answer. Calls on_delta for each piece; returns the full message."""
        content, reasoning, calls = [], [], {}
        try:
            with self._open("/chat/completions", body) as resp:
                for raw in resp:
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue  # empty lines and comments such as ": OPENROUTER PROCESSING"
                    data = line[5:].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if chunk.get("error"):
                        err = chunk["error"]
                        code = err.get("code") if isinstance(err, dict) else None
                        status = int(code) if str(code).isdigit() else 0
                        message = err.get("message", err) if isinstance(err, dict) else err
                        raise LLMError(f"Model request failed: HTTP {status}: {message}", status)
                    for choice in chunk.get("choices") or []:
                        delta = choice.get("delta") or {}
                        piece = delta.get("reasoning_content") or delta.get("reasoning")
                        if isinstance(piece, str) and piece:
                            reasoning.append(piece)
                            on_delta("thinking", piece)
                        piece = delta.get("content")
                        if isinstance(piece, str) and piece:
                            content.append(piece)
                            on_delta("content", piece)
                        for tc in delta.get("tool_calls") or []:
                            index = tc.get("index", len(calls))
                            cur = calls.setdefault(index, {"id": "", "type": "function",
                                                           "function": {"name": "", "arguments": ""}})
                            if tc.get("id"):
                                cur["id"] = tc["id"]
                            fn = tc.get("function") or {}
                            if fn.get("name") and not cur["function"]["name"]:
                                cur["function"]["name"] = fn["name"]
                            args = fn.get("arguments")
                            if isinstance(args, dict):
                                args = json.dumps(args)
                            if args:
                                cur["function"]["arguments"] += args
        except (TimeoutError, OSError) as exc:
            raise LLMError(f"Model request failed: connection error while streaming: {exc}")
        msg: dict = {"role": "assistant", "content": "".join(content)}
        if reasoning:
            msg["reasoning"] = "".join(reasoning)
        if calls:
            msg["tool_calls"] = []
            for index in sorted(calls):
                call = calls[index]
                call["id"] = call["id"] or f"call_{index}"
                msg["tool_calls"].append(call)
        return msg
