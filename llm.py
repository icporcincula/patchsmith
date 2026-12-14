"""OpenAI-compatible client restricted to loopback and private network addresses."""

import ipaddress
import json
import os
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

NETWORKS = tuple(map(ipaddress.ip_network, (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7",
)))
RESPONSE_LIMIT = 1024 * 1024


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def local_url(endpoint: str) -> str:
    url = urlsplit(endpoint)
    if (url.scheme not in {"http", "https"} or not url.hostname or "@" in url.netloc
            or url.query or url.fragment or url.path.rstrip("/") != "/v1"):
        raise ValueError("Endpoint must be a local HTTP(S) URL ending in /v1.")
    try:
        address = ipaddress.ip_address("127.0.0.1" if url.hostname == "localhost" else url.hostname)
    except ValueError:
        raise ValueError("Use localhost or a literal local IP for the endpoint.") from None
    if (getattr(address, "scope_id", None)
            or not (address.is_loopback or any(address in net for net in NETWORKS))):
        raise ValueError("Endpoint address must be loopback or on a private network.")
    host = f"[{address}]" if address.version == 6 else str(address)
    authority = host if url.port is None else f"{host}:{url.port}"
    return urlunsplit((url.scheme, authority, "/v1/chat/completions", "", ""))


def model_listed(endpoint, model):
    url = local_url(endpoint).removesuffix("/chat/completions") + "/models"
    opener = build_opener(ProxyHandler({}), NoRedirects())
    with opener.open(url, timeout=2) as response:
        payload = response.read(RESPONSE_LIMIT + 1)
    if len(payload) > RESPONSE_LIMIT:
        raise ValueError("Model list exceeds the response limit.")
    listing = json.loads(payload)
    if not isinstance(listing, dict) or not isinstance(listing.get("data"), list):
        raise ValueError("Invalid model list.")
    return any(isinstance(row, dict) and row.get("id") == model for row in listing["data"])


def transient(exc: Exception) -> bool:
    """A timeout, or a 400 whose body says the server ran out of memory. Other 400s are real and not retried."""
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, URLError) and isinstance(exc.reason, (TimeoutError, socket.timeout)):
        return True
    if isinstance(exc, HTTPError) and exc.code == 400:
        try:
            return "out of memory" in exc.read(4096).decode("utf-8", "replace").lower()
        except Exception:
            return False
    return False


_HARMONY_FINISH = re.compile(r"<\|channel\|>final\s*<\|constrain\|>finish(?:<\|constrain\|>\w+)?<\|message\|>(\{.*\})", re.S)


def recover_harmony_finish(exc: HTTPError) -> dict | None:
    """gpt-oss sometimes addresses its finish call to the 'final' channel, which llama-server rejects with a
    500 'Failed to parse input'. The body still carries the call, so rebuild it as a normal finish tool call."""
    if exc.code != 500:
        return None
    try:
        body = json.loads(exc.read(RESPONSE_LIMIT).decode("utf-8", "replace"))
        match = _HARMONY_FINISH.search(body["error"]["message"])
        args = json.loads(match.group(1)) if match else None
    except Exception:
        return None
    if not isinstance(args, dict) or not isinstance(args.get("status"), str):
        return None
    args = {"status": args["status"], "note": str(args.get("note", ""))}
    return {"role": "assistant", "content": "", "tool_calls": [{
        "id": "recovered-finish", "type": "function",
        "function": {"name": "finish", "arguments": json.dumps(args)}}]}


class LocalModel:
    @staticmethod
    def cancelled():
        return False

    def __init__(self, endpoint: str, model: str):
        self.url = local_url(endpoint)
        self.model = model
        self.opener = build_opener(ProxyHandler({}), NoRedirects())

    def _post(self, request) -> bytes:
        """POST once; retry one time on a transient server fault (timeout, or 400 caused by server memory)."""
        for attempt in (1, 2):
            try:
                cap = float(os.environ.get("PS_REQUEST_TIMEOUT", "420"))
                with self.opener.open(request, timeout=min(cap, getattr(self, "request_timeout", None) or cap)) as response:
                    return response.read(RESPONSE_LIMIT + 1)
            except Exception as exc:
                if attempt == 2 or self.cancelled() or not transient(exc):
                    raise

    def complete(self, messages: list, tools: list, max_tokens: int) -> tuple[dict, dict]:
        body = {
            "model": self.model, "messages": messages, "tools": tools, "temperature": 0,
            "max_tokens": max_tokens, "stream": False, "think": False,
            "chat_template_kwargs": {"enable_thinking": False},
        }
        request = Request(self.url, data=json.dumps(body).encode(),
                          headers={"Content-Type": "application/json"}, method="POST")
        try:
            try:
                raw = self._post(request)
            except HTTPError as exc:
                recovered = recover_harmony_finish(exc)
                if recovered is None:
                    raise
                return recovered, {}
            if len(raw) > RESPONSE_LIMIT:
                raise ValueError("response exceeded 1 MiB")
            data = json.loads(raw)
            message = data["choices"][0]["message"]
            content = message.get("content")
            calls = message.get("tool_calls")
            if content is not None and not isinstance(content, str):
                raise ValueError("expected an assistant message")
            if calls is not None and not isinstance(calls, list):
                raise ValueError("expected a list of tool calls")
            clean = {"role": "assistant", "content": content or ""}
            for call in calls or []:
                function = call["function"]
                call_id, name, args = call["id"], function["name"], function["arguments"]
                if not all(isinstance(value, str) for value in (call_id, name, args)) or not call_id or not name:
                    raise ValueError("invalid tool call")
                clean.setdefault("tool_calls", []).append({
                    "id": call_id, "type": "function", "function": {"name": name, "arguments": args},
                })
            usage = data.get("usage")
            return clean, usage if isinstance(usage, dict) else {}
        except Exception as exc:
            raise RuntimeError(f"Local model request to {self.url} failed: {exc}") from exc
