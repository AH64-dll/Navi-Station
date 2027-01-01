"""The host's side of computer use in Navi OS, shared by Linux and Windows.

An agent's request is checked here, recorded without typed text, and passed to
guest_desktop.py in the guest. That program is sent when it is first needed.
"""
import json
from pathlib import Path
import re
import secrets
import time

LIMIT = 65536
FIELDS = {"screen": str, "open": str, "app": str, "keys": str, "query": str, "browser": str, "wait_for": str,
          "actions": list,
          "view": int, "window": int, "wait_ms": int, "wait": (int, float), "image": bool, "close": bool}
# Downloading the driver, starting a screen and opening a program can come together.
LONGEST = 150


def check(request):
    """Only known fields of the right type may reach the guest."""
    if not isinstance(request, dict) or len(json.dumps(request)) > LIMIT:
        raise ValueError("The request must be an object of at most 64 KiB")
    for name, value in request.items():
        kind = FIELDS.get(name)
        if kind is None or not isinstance(value, kind) or (isinstance(value, bool) and kind is not bool):
            raise ValueError(f"Unknown or wrong value: {name}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}", request.get("screen", "main")):
        raise ValueError("screen must be a short name of letters, digits, - and _")
    return request


def summary(request):
    """What the owner sees in the history. Typed text can be a password, so it stays out."""
    parts = [f"[screen {request.get('screen', 'main')}]"]
    parts += [f"{k} {request[k]}" for k in ("open", "app", "keys") if request.get(k)]
    for action in request.get("actions", []):
        for name, value in (action.items() if isinstance(action, dict) else ()):
            if isinstance(value, dict):
                value = value.get("name") or value.get("point") or value.get("row", "")
            elif name in ("set", "type", "insert"):
                value = ""
            parts.append(f"{name} {json.dumps(value, ensure_ascii=False)}" if value != "" else name)
    if request.get("close"):
        parts.append("close")
    return "; ".join(parts)[:2000] if len(parts) > 1 else ""


def serve(ask, project, folder, request, record):
    """Answer one request. `ask` sends a message to the guest and waits for its reply."""
    check(request)
    begun = time.monotonic()
    ident = secrets.token_hex(6)
    if text := summary(request):  # Only looking is not worth an entry.
        record(dict(id=ident, project=project, at=int(time.time()), script=text))
    message = dict(request, op="screen", project=project, folder=folder, wait=LONGEST)
    if "wait" in request:
        message["open_wait"] = request["wait"]
    reply = ask(message, LONGEST + 10)
    if reply.get("missing"):
        code = Path(__file__).with_name("guest_desktop.py").read_text("utf-8")
        ask(dict(op="screen-start", code=code), 60)
        reply = ask(message, LONGEST + 10)
    failed = bool(reply.get("failed"))
    if text:
        record(dict(id=ident, exit=int(failed), stopped=False, elapsed_ms=round((time.monotonic() - begun) * 1000)))
    # The guest is not trusted to send valid data.
    result = dict(text=str(reply.get("text") or "")[:40000], failed=failed)
    image, mime = reply.get("image"), reply.get("mime")
    if isinstance(image, str) and mime in ("image/jpeg", "image/png") and re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", image):
        result.update(image=image, mime=mime)
    return result
