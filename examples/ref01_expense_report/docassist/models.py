"""Model adapters with one small interface.

  start(system, task, tools) -> Turn     first model turn
  reply(tool_use_id, result) -> Turn     send a tool result, get the next turn
  prime(system, task, tools)             rebuild state without calling the model (resume)
  record_turn(turn)                      append a replayed model turn (resume)
  record_result(result)                  append a replayed tool result (resume)
  describe() -> dict                     model, runtime and capability facts for the run record

FixtureModel replays a scripted list of turns from a case file. Those turns were
WRITTEN BY THE HANDBOOK AUTHOR to imitate specific behaviours. They are constructed
examples, not recorded model output. A fixture run tests the workflow and its
checks; it says nothing about how often a real model makes each mistake.

OllamaModel calls a local Ollama server's /api/chat endpoint with tools.
AnthropicModel calls the Anthropic Messages API (needs ANTHROPIC_API_KEY).
Verification state of each route is recorded in reviews/evidence/, not here.
"""

from __future__ import annotations

import http.client
import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass(frozen=True)
class Turn:
    """One model turn: a tool request or plain text, plus provider-reported usage."""
    kind: str                      # "tool" or "text"
    name: str = ""
    input: dict[str, Any] = field(default_factory=dict)
    id: str = ""
    text: str = ""
    usage: dict[str, Any] | None = None   # None = the provider reported nothing
    extra_calls: tuple[str, ...] = ()     # names of further tool calls in the same turn (ignored)
    charged_tokens: int = 0               # tokens counted against a spend cap (reported or estimated)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def reported_tokens(usage: Any) -> int | None:
    """Sum of every *_tokens count the provider reported, or None when the report cannot be
    trusted for a spend cap (review SFR-2): not an object, no output_tokens, any *_tokens value
    that is not a non-negative integer, or every count zero. None is charged the worst case."""
    if not isinstance(usage, dict) or "output_tokens" not in usage:
        return None
    counts = [v for k, v in usage.items() if isinstance(k, str) and k.endswith("_tokens")]
    if not all(_is_count(v) for v in counts) or not any(counts):
        return None
    return sum(counts)


def _logged_usage(usage: Any) -> int:
    """Lenient reading of an old log entry: the non-negative integer *_tokens counts it holds."""
    if not isinstance(usage, dict):
        return 0
    return sum(v for k, v in usage.items() if isinstance(k, str) and k.endswith("_tokens") and _is_count(v))


def tokens_charged(events: list[dict[str, Any]]) -> int:
    """Tokens already counted against the cap in an event log (carried across --resume).

    This version writes one model_charge event per charge, before the reply is parsed (SFR-3);
    a log that has any is summed from those alone. Older logs carry the charge on model_turn."""
    charges = [e.get("charged_tokens") for e in events if e.get("type") == "model_charge"]
    if charges:
        return sum(c for c in charges if _is_count(c))
    total = 0
    for event in events:
        if event.get("type") != "model_turn":
            continue
        charged = event.get("charged_tokens")
        total += charged if _is_count(charged) else _logged_usage(event.get("usage"))
    return total


def as_object(arguments: Any) -> dict[str, Any]:
    """Tool arguments must be a JSON object; anything else is kept for the record, not executed."""
    if isinstance(arguments, dict):
        return arguments
    if isinstance(arguments, str):
        try:
            parsed = json.loads(arguments)
        except (ValueError, RecursionError):   # bad JSON, integer over 4300 digits, deep nesting
            parsed = None
        if isinstance(parsed, dict):
            return parsed
    return {"_invalid_arguments": arguments}


class ModelError(RuntimeError):
    """The model service could not be reached or returned an unusable response."""


class _RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """urllib would repeat the request, x-api-key included, to whatever host a redirect names
    (review FABLE52 SG-8). Refused: the 3xx reply becomes an HTTPError, hence a ModelError."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_SECRET_HEADERS = ("x-api-key", "authorization")


def _redact(text: str, headers: dict[str, str]) -> str:
    for name, value in headers.items():
        if name.lower() in _SECRET_HEADERS:
            for secret in {value, value.strip()} - {""}:
                text = text.replace(secret, "[redacted]")
    return text


def _post_json(url: str, body: dict[str, Any], headers: dict[str, str],
               timeout_s: float) -> Any:
    """POST a JSON body and return the decoded JSON reply (any JSON type; callers check it).

    Transport, HTTP, http.client and decoding failures (the except clauses below) become a
    ModelError raised OUTSIDE the except blocks, so it has no __context__ or __cause__ that
    could hold a header value (SFR-10); error text is redacted of secret header values before
    it is cut or stored; redirects are refused. Limit: redaction replaces the exact key (and its
    stripped form) only; a server that echoes a truncated, masked or escaped form of the key
    gets that form stored in the error text (at most 300 characters of the body)."""
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"content-type": "application/json", **headers})
    opener = urllib.request.build_opener(_RefuseRedirect)
    try:
        with opener.open(request, timeout=timeout_s) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as exc:
        try:
            body_text = _redact(exc.read().decode("utf-8", "replace"), headers)[:300]   # before the cut
        except (OSError, http.client.HTTPException, ValueError):
            body_text = "(error body unreadable)"
        error = f"HTTP {exc.code} from {url}: {body_text}"
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        error = f"model call to {url} failed: {type(exc).__name__}: {exc}"   # SFR-3: http.client too
    except (ValueError, RecursionError):
        # http.client rejects a malformed header with a message that quotes its value, which can
        # be the API key (review FABLE52 SG-3); json.loads raises these on a bad reply.
        error = (f"model call to {url} failed: malformed request header or body, "
                 "or an undecodable response")
    raise ModelError(_redact(error, headers))


class FixtureModel:
    def __init__(self, turns: list[dict[str, Any]]) -> None:
        self._turns = list(turns)
        self._next = 0

    def describe(self) -> dict[str, Any]:
        return {"route": "fixture", "model": "none (constructed turns)",
                "usage_reporting": "unavailable"}

    def _pop(self) -> Turn:
        if self._next >= len(self._turns):
            return Turn(kind="text", text="(fixture exhausted)")
        raw = self._turns[self._next]
        self._next += 1
        if "tool" in raw:
            return Turn(kind="tool", name=raw["tool"], input=as_object(raw.get("input", {})),
                        id=f"fixture-{self._next}")
        return Turn(kind="text", text=raw.get("text", ""))

    def start(self, system: str, task: str, tools: list[dict[str, Any]]) -> Turn:
        return self._pop()

    def reply(self, tool_use_id: str, result: dict[str, Any]) -> Turn:
        return self._pop()

    def prime(self, system: str, task: str, tools: list[dict[str, Any]]) -> None:
        pass

    def record_turn(self, turn: Turn) -> None:
        self._next += 1            # that scripted turn was already consumed before the crash

    def record_result(self, result: dict[str, Any]) -> None:
        pass


# --8<-- [start:ollama]
class OllamaModel:
    """Local model through Ollama's native /api/chat endpoint (non-streaming)."""

    def __init__(self, model: str = "qwen2.5:7b", host: str | None = None,
                 num_ctx: int = 8192, temperature: float = 0.0, seed: int | None = None,
                 timeout_s: float = 300.0) -> None:
        self.model = model
        self.host = (host or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        if not self.host.startswith("http"):
            self.host = "http://" + self.host
        self.options: dict[str, Any] = {"num_ctx": num_ctx, "temperature": temperature}
        if seed is not None:
            self.options["seed"] = seed
        main_gpu = os.environ.get("HANDBOOK_MAIN_GPU")              # e.g. "1" = second card
        if main_gpu is not None:
            self.options["main_gpu"] = int(main_gpu)
        self.timeout_s = timeout_s
        self.messages: list[dict[str, Any]] = []
        self.tools: list[dict[str, Any]] = []

    def describe(self) -> dict[str, Any]:
        return {"route": "ollama", "model": self.model, "host": self.host,
                "options": self.options, "usage_reporting": "prompt_eval_count, eval_count"}

    def _call(self) -> Turn:
        data = _post_json(f"{self.host}/api/chat",
                          {"model": self.model, "messages": self.messages, "tools": self.tools,
                           "stream": False, "options": self.options}, {}, self.timeout_s)
        message = data.get("message", {})
        self.messages.append(message)
        usage = {k: data[k] for k in ("prompt_eval_count", "eval_count", "total_duration",
                                      "load_duration", "prompt_eval_duration", "eval_duration")
                 if k in data}
        calls = message.get("tool_calls") or []
        if calls:
            function = calls[0].get("function", {})
            return Turn(kind="tool", name=function.get("name", ""),
                        input=as_object(function.get("arguments", {})),
                        id=f"ollama-{len(self.messages)}", usage=usage,
                        extra_calls=tuple(c.get("function", {}).get("name", "") for c in calls[1:]))
        return Turn(kind="text", text=message.get("content", ""), usage=usage)

    def start(self, system: str, task: str, tools: list[dict[str, Any]]) -> Turn:
        self.prime(system, task, tools)
        return self._call()

    def reply(self, tool_use_id: str, result: dict[str, Any]) -> Turn:
        self.messages.append({"role": "tool", "content": json.dumps(result)})
        return self._call()

    def prime(self, system: str, task: str, tools: list[dict[str, Any]]) -> None:
        self.tools = [{"type": "function", "function": t} for t in _openai_style(tools)]
        self.messages = [{"role": "system", "content": system},
                         {"role": "user", "content": task}]

    def record_turn(self, turn: Turn) -> None:
        self.messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"function": {"name": turn.name, "arguments": turn.input}}]})

    def record_result(self, result: dict[str, Any]) -> None:
        self.messages.append({"role": "tool", "content": json.dumps(result)})
# --8<-- [end:ollama]


def _openai_style(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Anthropic-style {name, description, input_schema} -> {name, description, parameters}."""
    return [{"name": t["name"], "description": t["description"],
             "parameters": t["input_schema"]} for t in tools]


REQUEST_OVERHEAD_TOKENS = 1000


class AnthropicModel:  # pragma: no cover - live service; cycle 1 state: not run (no key)
    URL = "https://api.anthropic.com/v1/messages"

    def __init__(self, model: str | None = None, timeout_s: float = 120.0) -> None:
        self.api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()   # a pasted key often ends in a newline
        if not self.api_key:
            raise ModelError("ANTHROPIC_API_KEY is not set: live model is unavailable")
        self.model = model or os.environ.get("HANDBOOK_MODEL", "claude-sonnet-5-5")
        self.timeout_s = timeout_s
        # Hard spend guard in tokens (owner decision D-19: cap about USD 5). Converting the cap to
        # money needs the provider's current price list, so the guard is expressed in tokens and
        # the live script stops when the cumulative total would pass it.
        # Fail-closed (review FABLE52 SG-1, SG-2): a call is sent only if its worst case fits under
        # the cap; a reply without usage is charged that worst case; resume() restores used_tokens.
        self.max_total_tokens = int(os.environ.get("HANDBOOK_MAX_TOTAL_TOKENS", "300000"))
        self.max_output_tokens = 2000
        self.used_tokens = 0
        # Set by the workflow to write each charge to the run log as it happens (SFR-3), so a
        # charge survives a reply that cannot be parsed and a crash before the model_turn event.
        self.on_charge: Callable[[int, str], None] | None = None
        self.messages: list[dict[str, Any]] = []
        self.system = ""
        self.tools: list[dict[str, Any]] = []

    def describe(self) -> dict[str, Any]:
        return {"route": "anthropic", "model": self.model,
                "usage_reporting": "input_tokens, output_tokens, cache fields"}

    def worst_case_tokens(self, body: dict[str, Any]) -> int:
        """Upper estimate for one call: at most one input token per request byte, plus an
        allowance of REQUEST_OVERHEAD_TOKENS for text the provider adds, plus max_tokens out.
        The allowance is an assumption of this example, not a published provider figure."""
        return len(json.dumps(body).encode()) + REQUEST_OVERHEAD_TOKENS + self.max_output_tokens

    def _call(self) -> Turn:
        body = {"model": self.model, "max_tokens": self.max_output_tokens, "system": self.system,
                "tools": self.tools, "messages": self.messages}
        worst = self.worst_case_tokens(body)
        if self.used_tokens + worst > self.max_total_tokens:
            raise ModelError(f"token cap: {self.used_tokens} used + up to {worst} for this call "
                             f"> cap {self.max_total_tokens}; nothing was sent")
        try:
            data = _post_json(self.URL, body,
                              {"x-api-key": self.api_key,
                               # version string used by the current tool-use docs [S-007]; recheck when they change
                               "anthropic-version": os.environ.get("HANDBOOK_ANTHROPIC_VERSION", "2026-10-21")},
                              self.timeout_s)
        except ModelError:
            # The request may have been processed although no usable reply came back: charge the
            # worst case (fail closed: the cap can only stop earlier, never later). Limit: a process
            # killed while waiting for the reply writes no charge, so that call is not counted.
            self._charge(worst, "call failed; worst case")
            raise
        usage = data.get("usage") if isinstance(data, dict) else None
        reported = reported_tokens(usage)           # every reported token category, or None
        charged = reported if reported is not None else worst     # unusable usage: the worst case
        self._charge(charged, "reported" if reported is not None else "usage unusable; worst case")
        turn = self._parse(data, usage, charged)   # only after the charge is counted and logged
        self.messages.append({"role": "assistant", "content": data["content"]})
        return turn

    def _charge(self, tokens: int, basis: str) -> None:
        self.used_tokens += tokens
        if self.on_charge is not None:
            self.on_charge(tokens, basis)

    def _parse(self, data: Any, usage: Any, charged: int) -> Turn:
        """The reply as a Turn; any malformed shape is a ModelError (SFR-3), never a raw exception."""
        error = None
        try:
            content = data["content"]
            if not isinstance(content, list) or not all(isinstance(b, dict) for b in content):
                raise TypeError("content is not a list of objects")
            uses = [b for b in content if b.get("type") == "tool_use"]
            if uses:
                for b in uses:
                    if not isinstance(b["id"], str) or not isinstance(b["name"], str):
                        raise TypeError("tool_use id or name is not a string")
                self._extra_ids = [b["id"] for b in uses[1:]]   # must still be answered (with an error)
                return Turn(kind="tool", name=uses[0]["name"], input=as_object(uses[0].get("input", {})),
                            id=uses[0]["id"], usage=usage, extra_calls=tuple(b["name"] for b in uses[1:]),
                            charged_tokens=charged)
            text = " ".join(str(b.get("text", "")) for b in content if b.get("type") == "text")
            return Turn(kind="text", text=text, usage=usage, charged_tokens=charged)
        except (KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
            error = f"unusable reply from the model service: {type(exc).__name__}"
        raise ModelError(error)

    def start(self, system: str, task: str, tools: list[dict[str, Any]]) -> Turn:
        self.prime(system, task, tools)
        return self._call()

    def reply(self, tool_use_id: str, result: dict[str, Any]) -> Turn:
        blocks = [{"type": "tool_result", "tool_use_id": tool_use_id,
                   "content": json.dumps(result), "is_error": not result.get("ok", True)}]
        blocks += [{"type": "tool_result", "tool_use_id": extra, "is_error": True,
                    "content": "refused: one tool call per turn"} for extra in getattr(self, "_extra_ids", [])]
        self._extra_ids = []
        self.messages.append({"role": "user", "content": blocks})
        return self._call()

    def prime(self, system: str, task: str, tools: list[dict[str, Any]]) -> None:
        self.system, self.tools = system, tools
        self.messages = [{"role": "user", "content": task}]

    def record_turn(self, turn: Turn) -> None:
        self.messages.append({"role": "assistant", "content": [
            {"type": "tool_use", "id": turn.id, "name": turn.name, "input": turn.input}]})
        self._last_id = turn.id

    def record_result(self, result: dict[str, Any]) -> None:
        self.messages.append({"role": "user", "content": [{
            "type": "tool_result", "tool_use_id": self._last_id, "content": json.dumps(result)}]})
