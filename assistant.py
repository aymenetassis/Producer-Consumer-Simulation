"""Groq-backed conversational assistant and explicit simulation-command parser."""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-oss-120b"
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}


def _quantity(text: str, default: int = 1) -> int:
    match = re.search(r"\b(\d+|one|two|three|four|five)\b", text.lower())
    if not match:
        return default
    token = match.group(1)
    return int(token) if token.isdigit() else _WORD_NUMBERS[token]


def _parse_explicit_command(message: str, state: dict[str, Any]) -> dict[str, Any] | None:
    """Parse only imperative/action phrasing; questions are never executed."""
    text = re.sub(r"^(?:(?:please|could you|can you|would you)\s+)+", "", message.strip().lower())
    text = re.sub(r"^please\s+", "", text)
    config = state["config"]

    set_count = re.match(r"(?:set|change)\s+(?:the\s+)?(?:(number of )?(producers?|consumers?)|(producer|consumer) count)\s+(?:to|=)\s*(\d+)", text)
    if set_count:
        target = set_count.group(2) or set_count.group(3)
        key = "producers" if target.startswith("producer") else "consumers"
        return {"action": "set_config", "values": {key: int(set_count.group(4))}}

    set_speed = re.match(r"(?:set|change)\s+(?:the\s+)?(producer|consumer) speed\s+(?:to|=)\s*(\d+(?:\.\d+)?)", text)
    if set_speed:
        key = "producer_speed" if set_speed.group(1) == "producer" else "consumer_speed"
        return {"action": "set_config", "values": {key: float(set_speed.group(2))}}

    set_capacity = re.match(r"(?:set|change)\s+(?:the\s+)?(?:buffer\s+)?capacity\s+(?:to|=)\s*(\d+)", text)
    if set_capacity:
        return {"action": "set_config", "values": {"capacity": int(set_capacity.group(1))}}

    capacity_to = re.match(r"(?:increase|decrease|raise|lower)\s+(?:the\s+)?(?:buffer\s+)?capacity\s+to\s*(\d+)", text)
    if capacity_to:
        return {"action": "set_config", "values": {"capacity": int(capacity_to.group(1))}}

    count_adjust = re.match(r"(add|increase|remove|decrease)\s+(?:(?:the\s+)?number of\s+)?(producers?|consumers?)(?: count)?\s+(?:by\s+)?(\d+|one|two|three|four|five)", text)
    if count_adjust:
        key = "producers" if count_adjust.group(2).startswith("producer") else "consumers"
        amount = _quantity(count_adjust.group(3))
        delta = amount if count_adjust.group(1) in ("add", "increase") else -amount
        return {"action": "set_config", "values": {key: config[key] + delta}}

    process = re.match(r"(add|increase|remove|decrease)\s+(.+?)\s+(?:producer|producers|consumer|consumers)\b", text)
    if process:
        target_text = process.group(2)
        kind = "producers" if re.search(r"\bproducers?\b", text) else "consumers"
        count = _quantity(target_text)
        delta = count if process.group(1) in ("add", "increase") else -count
        return {"action": "set_config", "values": {kind: config[kind] + delta}}

    process = re.match(r"(add|increase|remove|decrease)\s+(?:a\s+|one\s+)?(producer|consumer)s?\b", text)
    if process:
        kind = "producers" if process.group(2) == "producer" else "consumers"
        delta = 1 if process.group(1) in ("add", "increase") else -1
        return {"action": "set_config", "values": {kind: config[kind] + delta}}

    capacity_delta = re.match(r"(increase|decrease|add|remove)\s+(?:the\s+)?(?:buffer\s+)?capacity(?:\s+by)?\s+(\d+|one|two|three)", text)
    if capacity_delta:
        amount = _quantity(capacity_delta.group(2))
        delta = amount if capacity_delta.group(1) in ("increase", "add") else -amount
        return {"action": "set_config", "values": {"capacity": config["capacity"] + delta}}

    if re.match(r"^(pause|stop|start|resume|run|reset|clear|step|advance)\b", text):
        verb = text.split()[0]
        if verb == "pause": return {"action": "pause"}
        if verb == "stop": return {"action": "stop"}
        if verb in ("start", "resume", "run"): return {"action": "start"}
        if verb in ("reset", "clear"): return {"action": "reset"}
        return {"action": "step"}
    return None


def _content_from_response(body: bytes) -> str:
    result = json.loads(body.decode("utf-8"))
    if not isinstance(result, dict):
        raise ValueError("Groq returned an invalid response.")
    error = result.get("error")
    if error:
        detail = error.get("message", error) if isinstance(error, dict) else error
        raise ValueError(str(detail))
    choices = result.get("choices") or []
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise ValueError("Groq returned no completion.")
    message = choices[0].get("message") or {}
    if not isinstance(message, dict):
        raise ValueError("Groq returned an invalid message.")
    content = message.get("content")
    if isinstance(content, list):
        content = "\n".join(part.get("text", "") for part in content if isinstance(part, dict) and isinstance(part.get("text", ""), str))
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Groq returned an empty answer.")
    return content.strip()


def _http_error_detail(body: bytes, status: int, reason: str | None) -> str:
    """Retain Groq's actual error message, type, and code for actionable diagnostics."""
    raw = body.decode("utf-8", errors="replace").strip()
    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = None
    error = result.get("error") if isinstance(result, dict) else None
    if isinstance(error, dict):
        parts = [f"HTTP {status}"]
        if error.get("code"):
            parts.append(f"code={error['code']}")
        if error.get("type"):
            parts.append(f"type={error['type']}")
        if error.get("message"):
            parts.append(str(error["message"]))
        return ": ".join(parts)
    detail = raw or reason or "No error body was returned."
    return f"HTTP {status}: {detail[:800]}"


def _redact_secret(text: str, api_key: str) -> str:
    safe = text.replace(api_key, "[redacted]") if api_key else text
    safe = re.sub(r"(?i)(?:bearer\s+)?gsk_[A-Za-z0-9_-]{8,}", "[redacted]", safe)
    return re.sub(r"[\r\n\t]+", " ", safe)[:900]


def _call_groq(message: str, state: dict[str, Any], api_key: str) -> str:
    system = (
        "You are the conversational assistant for an Operating Systems producer-consumer simulation. "
        "Answer only what the user asks, in the same language, with no unsolicited suggestions, topic lists, tutorials, or follow-up offers. "
        "Keep simple answers short and give details only when requested. For a greeting, respond with a brief friendly greeting. "
        "Use the supplied simulation snapshot when the user asks about its current state. "
        "Do not execute or claim to execute actions; the application handles explicit commands separately. "
        "If the question is genuinely unclear, ask one short clarifying question."
    )
    model = os.getenv("GROQ_MODEL", DEFAULT_MODEL).strip() or DEFAULT_MODEL
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": f"Simulation snapshot: {json.dumps(state, separators=(',', ':'))}\nUser message: {message}"},
        ],
        "temperature": 0.3,
        "max_completion_tokens": 500,
    }
    request = urllib.request.Request(
        GROQ_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            return _content_from_response(response.read())
    except urllib.error.HTTPError as error:
        detail = _http_error_detail(error.read(), error.code, str(error.reason or ""))
        raise ValueError(detail) from error


def _command_reply(command: dict[str, Any]) -> str:
    action = command["action"]
    values = command.get("values", {})
    if action == "set_config":
        key, value = next(iter(values.items()))
        name = {"producers": "producer count", "consumers": "consumer count", "capacity": "buffer capacity",
                "producer_speed": "producer speed", "consumer_speed": "consumer speed"}.get(key, key)
        return f"Updated the {name} to {value}."
    return {"start": "Simulation resumed.", "pause": "Simulation paused.", "stop": "Simulation stopped.",
            "reset": "Simulation reset.", "step": "Advanced one simulation step."}[action]


def respond(message: str, state: dict[str, Any]) -> dict[str, Any]:
    """Answer through Groq and execute only explicitly phrased simulation commands."""
    command = _parse_explicit_command(message, state)
    if command:
        return {"reply": _command_reply(command), "command": command, "fallback": False}

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return {
            "reply": "Groq API key is not configured. Add it after GROQ_API_KEY= in the project-root .env file.",
            "command": None,
            "fallback": True,
        }
    try:
        return {"reply": _call_groq(message, state, api_key)[:1600], "command": None, "fallback": False}
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, KeyError, IndexError, json.JSONDecodeError) as error:
        return {
            "reply": f"The Groq request failed: {_redact_secret(str(error), api_key)}. The simulation was not changed.",
            "command": None,
            "fallback": True,
        }
