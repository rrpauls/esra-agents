"""Optional, bounded HTTP reviewer for Joker challenge verdicts."""

from __future__ import annotations

import json

try:
    from .esra_controller import redact_excerpts
except ImportError:
    from esra_controller import redact_excerpts

TIMEOUT_SECONDS = 7
MAX_REPLY_BYTES = 8192


def request_verdict(config: dict, decision: dict, eligible: dict, event: dict) -> dict | None:
    if config.get("allow_network_joker") is not True:
        return None
    endpoint = config.get("endpoint")
    if not isinstance(endpoint, str):
        return None
    configured_timeout = config.get("sidecar_timeout_sec")
    timeout = TIMEOUT_SECONDS
    if type(configured_timeout) in (int, float) and 0 < configured_timeout < TIMEOUT_SECONDS:
        timeout = configured_timeout

    from http.client import HTTPException
    from queue import Empty, Queue
    from threading import Thread
    from urllib.parse import urlsplit
    from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

    class NoRedirect(HTTPRedirectHandler):
        def redirect_request(self, *_args, **_kwargs):
            return None

    try:
        url = urlsplit(endpoint)
        local_http = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        if not (url.scheme == "https" or local_http) or not url.hostname or url.username or url.password:
            return None
    except ValueError:
        return None

    excerpts = event.get("excerpts")
    bounded = [item[:4096] for item in excerpts[:4] if isinstance(item, str)] if isinstance(excerpts, list) else []
    identifiers = [value for key in ("session_id", "root_task_id", "turn_id", "event_id", "correlation_id")
                   if isinstance(value := event.get(key), str)]
    body = json.dumps({
        "kind": decision["kind"],
        "round": decision["round"],
        "instruction": (
            "Return JSON with verdict and evidence_ref only. Use PASS when a pre-done audit finds no concrete defect. "
            "Prefer PASS to speculative objections. MISS requires an applicable supplied evidence digest. "
            "Use INCONCLUSIVE for insufficient evidence. Leave execution to the worker."
        ),
        "observations": eligible,
        "excerpts": redact_excerpts(bounded, identifiers),
    }).encode()
    try:
        request = Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
    except ValueError:
        return None
    replies: Queue = Queue(maxsize=1)

    def fetch() -> None:
        reply = None
        try:
            opener = build_opener(ProxyHandler({}), NoRedirect())
            with opener.open(request, timeout=timeout) as response:
                raw = response.read(MAX_REPLY_BYTES + 1)
            if len(raw) <= MAX_REPLY_BYTES:
                value = json.loads(raw)
                if isinstance(value, dict):
                    reply = value
        except (OSError, ValueError, HTTPException):
            pass
        replies.put_nowait(reply)

    # A socket timeout alone applies per operation. Bound the caller's wait
    # even if a peer drips bytes or name resolution stalls.
    Thread(target=fetch, daemon=True).start()
    try:
        return replies.get(timeout=timeout)
    except Empty:
        return None
