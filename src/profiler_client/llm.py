"""The connection from ``profiler-client app`` to the user's own LLM, for the Analyze page.

The user names the LLM and gives its key; nothing here runs before they press Connect. Requests go from this
computer straight to that LLM, never through Openly7. A key is held in memory only, is never sent to the page, and
a redirect is refused, so it can't follow one to another host.

LLMs speak four formats: Anthropic's Messages, OpenAI's Responses, the older Chat Completions that most other
servers copy, and Amazon Bedrock's Converse. Each class below keeps the conversation as its LLM wrote it, because
an LLM that reasons between tool calls needs its own messages back unchanged. ``connect`` finds the format that
works with a short test that holds nothing from a report.
"""
from __future__ import annotations

import http.client
import json
import os
import re
import secrets
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, ClassVar

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
AZURE_HOSTS = (".azure.com", ".azure.us", ".azure.cn")
TIMEOUT = 300  # an answer that needs long reasoning
MAX_ANSWER_BYTES = 16 * 1024**2
MAX_TOKENS = 16_000  # of one answer, its reasoning included
MAX_FIELD = 500
MAX_ERROR = 300
MAX_MODELS = 500  # in the list of what a key can use


class LlmError(Exception):
    """Why the LLM gave no answer, in words for the user. ``other_format``: another request format may work."""

    def __init__(self, text: str, other_format: bool = False) -> None:
        super().__init__(text)
        self.other_format = other_format


@dataclass(frozen=True)
class Call:
    """One tool call the LLM asks for. ``arguments`` is None when they can't be read."""
    id: Any
    name: str
    arguments: dict | None


@dataclass(frozen=True)
class Turn:
    text: str
    calls: list[Call]
    tokens: int


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise LlmError(f"the LLM's address answered with a redirect ({code}); give the address it really has")


def _post(url: str, headers: dict[str, str], body: dict | None, key: str) -> dict:
    """Send ``body`` and read the answer, or without one only read."""
    handlers: list = [_NoRedirects]
    if urllib.parse.urlsplit(url).hostname in LOCAL_HOSTS:
        handlers.append(urllib.request.ProxyHandler({}))  # a company proxy can't reach this computer
    request = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Accept": "application/json", "User-Agent": "profiler-client", **headers})
    try:
        with urllib.request.build_opener(*handlers).open(request, timeout=TIMEOUT) as response:
            raw = response.read(MAX_ANSWER_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise _refusal(exc, key) from None
    except TimeoutError:
        raise LlmError("the LLM did not answer in time; try again") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
        raise LlmError(f"could not reach the LLM: {_clean(str(getattr(exc, 'reason', exc)), key)}") from None
    try:
        data = json.loads(raw) if len(raw) <= MAX_ANSWER_BYTES else None
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        raise LlmError("the address answered, but not as an LLM does; check it", other_format=True)
    return data


def _clean(text: str, key: str) -> str:
    """An error text as one short line without the key: some servers repeat it."""
    if key:
        text = text.replace(key, "[key]")
    return " ".join(text.split())[:MAX_ERROR]


def _refusal(exc: urllib.error.HTTPError, key: str) -> LlmError:
    try:
        data = json.loads(exc.read(64 * 1024))
    except (ValueError, RecursionError, OSError, http.client.HTTPException):
        data = None
    if isinstance(data, list) and data:  # Gemini puts its error in a list
        data = data[0]
    detail: Any = data if isinstance(data, dict) else {}
    detail = detail.get("error", detail)
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("Message") or detail.get("detail")
    said = f": {_clean(detail, key)}" if isinstance(detail, str) and detail else ""
    if exc.code in (401, 403):
        return LlmError(f"the LLM refused the key ({exc.code}){said}")
    if exc.code == 429:
        return LlmError(f"the LLM's limit is reached (429){said}")
    return LlmError(f"the LLM answered {exc.code}{said}", other_format=exc.code in (400, 404, 405, 422))


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _dicts(value: Any) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _arguments(value: Any) -> dict | None:
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError:
            return None
    return {} if value is None else value if isinstance(value, dict) else None


def _tokens(usage: Any, *names: str) -> int:
    return sum(v for v in (_dict(usage).get(n) for n in names) if isinstance(v, int) and not isinstance(v, bool))


CUT_SHORT = "the LLM's answer was cut short: it reached its length limit. Ask for less at once"
DECLINED = "the LLM declined to answer this question"


class Format:
    """One conversation in one request format. ``tools`` are (name, description, JSON schema of the arguments)."""

    rounds = 12  # times one question may go back to the report

    def __init__(self, base: str, model: str, key: str, headers: dict[str, str]) -> None:
        self.base, self.model, self.key, self.headers = base, model, key, headers
        self.system, self.tools, self.messages = "", [], []
        self.effort = ""  # how much the model reasons; empty is its own setting

    @property
    def max_tokens(self) -> int:
        return MAX_TOKENS * 2 if self.effort == "high" else MAX_TOKENS

    def start(self, system: str, tools: list[tuple[str, str, dict]]) -> None:
        self.system, self.tools, self.messages = system, tools, []

    def ask(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def answer(self, results: list[tuple[Call, str, bool]]) -> None:
        """Give back what each call of the last turn returned, and whether it failed."""
        raise NotImplementedError

    def turn(self) -> Turn:
        """Send the conversation and add the LLM's reply to it."""
        raise NotImplementedError

    def take_back(self, before: int) -> None:
        """Leave the conversation as it was when it had ``before`` messages."""
        del self.messages[before:]

    def close(self) -> None:
        """The connection isn't used any more."""

    def post(self, path: str, body: dict) -> dict:
        return _post(self.base + path, self.headers, body, self.key)


class Messages(Format):
    """Anthropic's Messages API."""

    def turn(self) -> Turn:
        data = self.post("/v1/messages", {
            "model": self.model, "max_tokens": self.max_tokens, "system": self.system, "messages": self.messages,
            "cache_control": {"type": "ephemeral"},  # each question sends the whole chat again
            **({"output_config": {"effort": self.effort}} if self.effort else {}),
            "tools": [{"name": n, "description": d, "input_schema": s} for n, d, s in self.tools]})
        content, stop = _dicts(data.get("content")), data.get("stop_reason")
        if stop in ("max_tokens", "model_context_window_exceeded"):
            raise LlmError(CUT_SHORT)
        if stop == "refusal":
            raise LlmError(DECLINED)
        self.messages.append({"role": "assistant", "content": content})
        calls = [Call(str(b.get("id")), str(b.get("name")), _arguments(b.get("input")))
                 for b in content if b.get("type") == "tool_use"]
        return Turn("".join(str(b.get("text", "")) for b in content if b.get("type") == "text"), calls,
                    _tokens(data.get("usage"), "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens",
                            "output_tokens"))

    def answer(self, results) -> None:
        self.messages.append({"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": call.id, "content": text, "is_error": failed}
            for call, text, failed in results]})


class Responses(Format):
    """OpenAI's Responses API, which its reasoning models need for tool calls. Asks that nothing be stored there."""
    extra: ClassVar[dict] = {"include": ["reasoning.encrypted_content"]}

    def turn(self) -> Turn:
        data = self.post("/responses", {
            "model": self.model, "instructions": self.system, "input": self.messages, "store": False,
            "max_output_tokens": self.max_tokens, **self.extra, **({"reasoning": {"effort": self.effort}} if self.effort else {}),
            "tools": [{"type": "function", "name": n, "description": d, "parameters": s, "strict": False}
                      for n, d, s in self.tools]})
        if data.get("status") == "incomplete":
            reason = _dict(data.get("incomplete_details")).get("reason")
            raise LlmError(DECLINED if reason == "content_filter" else CUT_SHORT)
        if data.get("status") == "failed":
            raise LlmError(f"the LLM failed: {_clean(str(_dict(data.get('error')).get('message')), self.key)}")
        output = _dicts(data.get("output"))
        if not output:
            raise LlmError("the LLM gave an empty answer", other_format=True)
        self.messages += output
        parts = [p for item in output if item.get("type") == "message" for p in _dicts(item.get("content"))]
        if any(p.get("type") == "refusal" for p in parts):
            raise LlmError(DECLINED)
        calls = [Call(str(i.get("call_id")), str(i.get("name")), _arguments(i.get("arguments")))
                 for i in output if i.get("type") == "function_call"]
        return Turn("".join(str(p.get("text", "")) for p in parts if p.get("type") == "output_text"), calls,
                    _tokens(data.get("usage"), "input_tokens", "output_tokens"))

    def answer(self, results) -> None:
        self.messages += [{"type": "function_call_output", "call_id": call.id, "output": text}
                          for call, text, _ in results]


class PlainResponses(Responses):
    """For a model that doesn't reason, which refuses the request for its encrypted reasoning."""
    extra: ClassVar[dict] = {}


class ChatCompletions(Format):
    """The Chat Completions API, as OpenAI made it and Gemini, Ollama and most gateways copy it."""

    def turn(self) -> Turn:
        data = self.post("/chat/completions", {
            "model": self.model, "messages": [{"role": "system", "content": self.system}, *self.messages],
            **({"reasoning_effort": self.effort} if self.effort else {}),
            "tools": [{"type": "function", "function": {"name": n, "description": d, "parameters": s}}
                      for n, d, s in self.tools]})
        choice = (_dicts(data.get("choices")) or [{}])[0]
        message, stop = _dict(choice.get("message")), choice.get("finish_reason")
        if not message:
            raise LlmError("the LLM gave an empty answer", other_format=True)
        if stop == "length":
            raise LlmError(CUT_SHORT)
        if stop == "content_filter" or message.get("refusal"):
            raise LlmError(DECLINED)
        text = message.get("content")
        if isinstance(text, list):
            text = "".join(str(p.get("text", "")) for p in _dicts(text))
        text = text if isinstance(text, str) else ""
        # each call goes back as it came: Gemini signs it in a field of its own
        raw = [{**c, "id": c.get("id") or f"call_{secrets.token_hex(6)}"} for c in _dicts(message.get("tool_calls"))]
        self.messages.append({"role": "assistant", "content": text, **({"tool_calls": raw} if raw else {})})
        calls = [Call(str(c["id"]), str(_dict(c.get("function")).get("name")),
                      _arguments(_dict(c.get("function")).get("arguments"))) for c in raw]
        return Turn(text, calls, _tokens(data.get("usage"), "prompt_tokens", "completion_tokens"))

    def answer(self, results) -> None:
        self.messages += [{"role": "tool", "tool_call_id": call.id, "content": text} for call, text, _ in results]


class Converse(Format):
    """Amazon Bedrock's Converse API, one format for every model there that can use tools."""

    def ask(self, text: str) -> None:
        self.messages.append({"role": "user", "content": [{"text": text}]})

    def turn(self) -> Turn:
        data = self.post(f"/model/{urllib.parse.quote(self.model, safe='')}/converse", {
            "system": [{"text": self.system}], "messages": self.messages,
            "toolConfig": {"tools": [{"toolSpec": {"name": n, "description": d, "inputSchema": {"json": s}}}
                                     for n, d, s in self.tools]}})
        message, stop = _dict(_dict(data.get("output")).get("message")), data.get("stopReason")
        if stop in ("max_tokens", "model_context_window_exceeded"):
            raise LlmError(CUT_SHORT)
        if stop in ("guardrail_intervened", "content_filtered", "refusal"):
            raise LlmError(DECLINED)
        content = _dicts(message.get("content"))
        if not content:
            raise LlmError("the LLM gave an empty answer")
        self.messages.append({"role": "assistant", "content": content})
        calls = [Call(str(u.get("toolUseId")), str(u.get("name")), _arguments(u.get("input")))
                 for u in (_dict(b.get("toolUse")) for b in content) if u]
        return Turn("".join(b["text"] for b in content if isinstance(b.get("text"), str)), calls,
                    _tokens(data.get("usage"), "inputTokens", "cacheReadInputTokens", "cacheWriteInputTokens", "outputTokens"))

    def answer(self, results) -> None:
        self.messages.append({"role": "user", "content": [
            {"toolResult": {"toolUseId": call.id, "content": [{"text": text}], "status": "error" if failed else "success"}}
            for call, text, failed in results]})


OPENAI_FIRST = (Responses, PlainResponses, ChatCompletions)
CHAT_FIRST = (ChatCompletions, Responses, PlainResponses)
KEY = {"id": "key", "label": "API key", "secret": True}
EFFORT = {"id": "effort", "label": "Reasoning effort", "optional": True, "choices": {
    "": "The model's own setting", "low": "Low", "medium": "Medium", "high": "High: slower, and uses more tokens"}}


def _model(**models: str) -> dict:
    """The model field: a list to pick from, which the page can fill with what the key can use (``models`` below)."""
    return {"id": "model", "label": "Model", "lists": True, "models": [{"id": i, "name": n} for i, n in models.items()]}


# what the page's list offers, in its order. ``env``: where a key may already be on this computer
PROVIDERS: dict[str, dict] = {
    "anthropic": {"name": "Anthropic (Claude)", "env": ("ANTHROPIC_API_KEY",),
                  "fields": [KEY, _model(**{"claude-opus-5-6": "Claude Opus 5.6", "claude-sonnet-5-6": "Claude Sonnet 5.6",
                                            "claude-haiku-5-5": "Claude Haiku 5.5", "claude-fable-5-2": "Claude Fable 5.2"}), EFFORT]},
    "openai": {"name": "OpenAI", "env": ("OPENAI_API_KEY",),
               "fields": [KEY, _model(**{"gpt-6.3-astra": "GPT-6.3 Astra", "gpt-6.2-sol": "GPT-6.2 Sol",
                                         "gpt-6.1-terra": "GPT-6.1 Terra", "gpt-6-luna": "GPT-6 Luna"}), EFFORT]},
    "gemini": {"name": "Google Gemini", "env": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
               "fields": [KEY, _model(**{"gemini-3.8-flash": "Gemini 3.8 Flash", "gemini-4-argon": "Gemini 4 Argon",
                                         "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite"}), EFFORT]},
    "azure": {"name": "Azure OpenAI", "env": ("AZURE_OPENAI_API_KEY",),
              "fields": [{"id": "address", "label": "Resource address", "hint": "https://your-resource.openai.azure.com"},
                         {"id": "model", "label": "Deployment name"}, KEY, EFFORT]},
    "bedrock": {"name": "Amazon Bedrock", "env": ("AWS_BEARER_TOKEN_BEDROCK",),
                "fields": [{"id": "region", "label": "Region", "hint": "us-east-1"},
                           {"id": "model", "label": "Model ID", "hint": "us.anthropic.claude-sonnet-4-6"},
                           {**KEY, "label": "Bedrock API key"}]},
    "local": {"name": "A model on this computer", "env": (),
              "note": "Ollama, LM Studio and others. The model must be able to use tools and read about 32,000 tokens at "
                      "once. Ollama starts with less: run it with OLLAMA_CONTEXT_LENGTH=32768.",
              "fields": [{"id": "address", "label": "Address", "value": "http://localhost:11434/v1"},
                         _model()]},
    "other": {"name": "Another LLM or a company gateway", "env": (),
              "note": "Any LLM that speaks OpenAI's API and can use tools. The address usually ends with /v1.",
              "fields": [{"id": "title", "label": "What do you call it?", "hint": "Our company LLM", "optional": True},
                         {"id": "address", "label": "Address", "hint": "https://llm.example.com/v1"},
                         {**KEY, "label": "API key, if it needs one", "optional": True}, _model()]},
}


def key_name(provider: str) -> str | None:
    """The environment variable that holds this LLM's key on this computer, by name only."""
    return next((name for name in PROVIDERS[provider]["env"] if os.environ.get(name, "").strip()), None)


def offered() -> list[dict]:
    """The LLMs the page offers, and where a key was found. A key's value is never in it."""
    return [{"id": i, "name": p["name"], "note": p.get("note"), "key_found": key_name(i), "fields": p["fields"]}
            for i, p in PROVIDERS.items()]


# in the list of a key's models, those that can't hold this chat
_CHATS = {"openai": re.compile(r"(?:gpt-|o\d|chatgpt-)(?!.*(?:audio|realtime|image|tts|transcribe|search|instruct|live|translate))"),
          "gemini": re.compile(r"(?:gemini|gemma)-(?!.*(?:image|tts|live|audio|embedding|robotics|computer-use))")}


def _address(text: str, local: bool = False) -> urllib.parse.SplitResult:
    try:
        parts = urllib.parse.urlsplit(text)
        host, _ = parts.hostname, parts.port
    except ValueError:
        host = None
    if not host or parts.scheme not in ("https", "http") or parts.username or parts.password or parts.query or parts.fragment:
        raise LlmError("give the LLM's address as https://…, without a key or a question mark in it")
    if local and host not in LOCAL_HOSTS:
        raise LlmError("this address is not on this computer; choose Another LLM or a company gateway")
    if parts.scheme == "http" and host not in LOCAL_HOSTS:
        raise LlmError("the address must start with https, unless the LLM is on this computer")
    return parts


def _formats(provider: str, given: dict[str, str], key: str) -> list[Format]:
    """The formats to try for an LLM, the likeliest first."""
    bearer = {"Authorization": f"Bearer {key}"} if key else {}
    model = given["model"]
    if provider == "anthropic":
        return [Messages("https://api.anthropic.com", model, key, {"x-api-key": key, "anthropic-version": "2026-10-21"})]
    if provider == "openai":
        return [f("https://api.openai.com/v1", model, key, bearer) for f in OPENAI_FIRST]
    if provider == "gemini":
        return [ChatCompletions("https://generativelanguage.googleapis.com/v1beta/openai", model, key, bearer)]
    if provider == "bedrock":
        if not re.fullmatch(r"[a-z]{2,4}(-[a-z]+)+-\d{1,2}", given["region"]):
            raise LlmError("give the AWS region as us-east-1")
        return [Converse(f"https://bedrock-runtime.{given['region']}.amazonaws.com", model, key, bearer)]
    parts = _address(given["address"], local=provider == "local")
    if provider == "azure":
        if parts.scheme != "https" or not parts.hostname.endswith(AZURE_HOSTS):
            raise LlmError("an Azure address looks like https://your-resource.openai.azure.com. For your own domain, choose "
                           "Another LLM or a company gateway")
        return [f(f"https://{parts.netloc}/openai/v1", model, key, {"api-key": key}) for f in OPENAI_FIRST]
    base = f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/').removesuffix('/chat/completions')}"
    return [f(base, model, key, bearer) for f in CHAT_FIRST]


TEST_SYSTEM = "This is a short connection test."
TEST_TOOL = ("connection_test", "Returns one word.", {"type": "object", "properties": {}})
TEST_ASK = "Call the connection_test tool once. Then reply with only the word it returned."


def _test(llm: Format) -> None:
    """See that the LLM calls a tool and reads its answer. Nothing from a report is in it."""
    word = f"ready{secrets.randbelow(9000) + 1000}"
    llm.start(TEST_SYSTEM, [TEST_TOOL])
    llm.ask(TEST_ASK)
    turn = llm.turn()
    if not turn.calls:
        raise LlmError("this model answered, but it did not use the test tool, so it can't read the report. Choose a "
                       "model that can use tools")
    llm.answer([(call, word, False) for call in turn.calls])
    if word not in llm.turn().text:
        raise LlmError("this model used the test tool, but did not read its answer. Choose another model")


def _values(provider: Any, given: Any, without: str = "") -> dict[str, str]:
    """What the user filled in for this LLM, checked. ``without``: a field that isn't needed yet."""
    if not isinstance(provider, str) or provider not in PROVIDERS or not isinstance(given, dict):
        raise LlmError("choose an LLM from the list")
    spec, values = PROVIDERS[provider], {}
    for field in spec["fields"]:
        if field["id"] == without:
            continue
        value = given.get(field["id"])
        value = value.strip() if isinstance(value, str) else ""
        if field["id"] == "key" and not value and (found := key_name(provider)):
            value = os.environ[found].strip()
        if not value and not field.get("optional"):
            raise LlmError(f"fill in: {field['label']}")
        if len(value) > (8000 if field["id"] == "key" else MAX_FIELD) or not value.isprintable():
            raise LlmError(f"this does not look right: {field['label']}")
        if "choices" in field and value not in field["choices"]:
            raise LlmError(f"choose from the list: {field['label']}")
        values[field["id"]] = value
    if not values.get("key", "").isascii():
        raise LlmError("the key has a character that keys don't have; copy it again")
    return values


def models(provider: Any, given: Any) -> list[dict]:
    """The models this key or address offers, for the page's list. It asks the LLM's own server, and nothing else is sent."""
    values = _values(provider, given, without="model")
    if not any(f.get("lists") for f in PROVIDERS[provider]["fields"]):
        raise LlmError("this LLM has no list to show here; type the model's name")
    llm = _formats(provider, {**values, "model": ""}, values.get("key", ""))[0]
    path = "/v1/models?limit=1000" if provider == "anthropic" else "/models"
    found = {}
    for one in _dicts(_post(llm.base + path, llm.headers, None, llm.key).get("data")):
        name = str(one.get("id") or "").removeprefix("models/" if provider == "gemini" else "")
        if name and len(name) <= MAX_FIELD and name.isprintable() and (provider not in _CHATS or _CHATS[provider].match(name)):
            found[name] = str(one.get("display_name") or name)[:MAX_FIELD]
    if not found:
        raise LlmError("the list came back without a model for this chat; type the model's name")
    order = list(found) if provider == "anthropic" else sorted(found)  # Anthropic's comes newest first
    return [{"id": i, "name": found[i]} for i in order[:MAX_MODELS]]


def connect(provider: Any, given: Any) -> tuple[str, Format]:
    """The LLM's name on the page and a connection that passed the test."""
    values = _values(provider, given)
    key, effort = values.get("key", ""), values.get("effort", "")
    first: LlmError | None = None
    formats = _formats(provider, values, key)
    if effort and isinstance(formats[0], Responses):  # the other formats are for models that don't reason
        formats = formats[:1]
    for llm in formats:
        llm.effort = effort
        try:
            _test(llm)
        except LlmError as exc:
            if not exc.other_format:  # this format works; what failed is something else
                raise
            first = first or exc
            continue
        name = [values.get("title") or PROVIDERS[provider]["name"], values["model"], *([f"{effort} effort"] if effort else [])]
        return ", ".join(name), llm
    raise first or LlmError("the LLM could not be reached")
