"""A page on this PC that shows Navi OS: its desktop and the screen of every agent. It can only look."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import sys
import threading
import time
import urllib.parse
import webbrowser

UNUSED = 180  # Ends this many seconds after the page was closed. Hidden tabs ask only once per minute.
PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Navi OS</title><link rel="icon" href="data:,"><style nonce="NONCE">
:root{color-scheme:light dark}
body{font:15px system-ui,sans-serif;margin:24px;background:Canvas;color:CanvasText}
h1{font-size:20px;margin:0 0 16px}
main{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,420px),1fr));gap:20px}
figure{margin:0}
figure.big{grid-column:1/-1}
button{display:block;width:100%;padding:0;border:1px solid GrayText;border-radius:8px;overflow:hidden;background:none;
cursor:zoom-in}
.big button{cursor:zoom-out}
img{display:block;width:100%;aspect-ratio:16/10;object-fit:contain;object-position:top}
.big img{aspect-ratio:auto}
figcaption{margin-top:6px;overflow-wrap:anywhere}
small{opacity:.75}
</style><h1>Navi OS</h1><p id="note" role="status">Loading</p><main></main><script nonce="NONCE">
const main = document.querySelector('main'), note = document.querySelector('#note'), shown = new Map()
function add(row) {
  const figure = document.createElement('figure'), button = document.createElement('button')
  const image = document.createElement('img'), text = document.createElement('figcaption')
  const kind = document.createElement('small')
  image.alt = button.title = row.title
  button.onclick = () => figure.classList.toggle('big')
  text.textContent = row.title
  kind.textContent = row.light ? 'Light browser, as the agent last saw it' : 'Live'
  button.append(image)
  text.append(document.createElement('br'), kind)
  figure.append(button, text)
  main.append(figure)
  return {figure, image, busy: false}
}
function refresh(id, item) {
  if (item.busy) return
  item.busy = true
  const next = new Image()
  next.onload = () => { item.image.src = next.src; item.busy = false }
  next.onerror = () => { item.busy = false }
  next.src = `view?id=${encodeURIComponent(id)}&at=${Date.now()}`
}
async function look() {
  try {
    const reply = await (await fetch('list')).json()
    const rows = new Map(reply.screens.map(row => [`${row.id} ${row.light}`, row]))
    for (const [key, item] of shown) if (!rows.has(key)) { item.figure.remove(); shown.delete(key) }
    for (const [key, row] of rows) {
      if (!shown.has(key)) shown.set(key, add(row))
      if (!document.hidden) refresh(row.id, shown.get(key))
    }
    note.textContent = reply.note
    note.hidden = !reply.note
  } catch {
    note.textContent = 'This page ended. Open Navi OS again in Navi.'
    note.hidden = false
  }
  setTimeout(look, 1000)
}
look()
</script></html>"""


def server(ask):
    """`ask` returns the list of screens for "" and an image for the id of a screen."""
    key, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(16)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            # Other users of this PC and other web pages do not know the key. The name check stops DNS tricks.
            place = urllib.parse.urlsplit(self.path)
            if self.headers.get("Host") != f"127.0.0.1:{http.server_port}" or not place.path.startswith(f"/{key}/"):
                return self.reply(404, "text/plain", b"Not found")
            http.used = time.monotonic()
            name = place.path[len(key) + 2:]
            if name == "":
                return self.reply(200, "text/html; charset=utf-8", PAGE.replace("NONCE", nonce).encode())
            try:
                if name == "list":
                    found = ask("")
                    return self.reply(200, "application/json", json.dumps(found).encode())
                if name == "view":
                    found = ask(urllib.parse.parse_qs(place.query).get("id", ["-"])[0])
                    if "image" in found:
                        return self.reply(200, found["mime"], base64.b64decode(found["image"]))
            except (RuntimeError, OSError, ValueError) as exc:
                if name == "list":
                    return self.reply(200, "application/json", json.dumps(dict(screens=[], note=str(exc))).encode())
            self.reply(404, "text/plain", b"Not found")

        def reply(self, status, kind, data):
            self.send_response(status)
            for name, value in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                                ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "no-referrer"),
                                ("Content-Security-Policy", "default-src 'none'; connect-src 'self'; img-src 'self' data:; "
                                 f"style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; frame-ancestors 'none'; "
                                 "base-uri 'none'; form-action 'none'")):
                self.send_header(name, value)
            self.end_headers()
            try:
                self.wfile.write(data)
            except OSError:  # The page was closed.
                pass

        def log_message(self, *_):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    http.daemon_threads = True
    http.timeout = 5
    http.used = time.monotonic()
    http.address = f"http://127.0.0.1:{http.server_port}/{key}/"
    return http


def watch(ask, start):
    """Turn Navi OS on if needed and show the page until it is closed. `ask` returns None while Navi OS is off."""
    state = dict(note="Navi OS is starting. This takes up to a minute.")

    def begin():
        try:
            start()
            state["note"] = "Navi OS is off."
        except (RuntimeError, OSError, ValueError) as exc:
            state["note"] = str(exc)

    def answer(wanted):
        found = ask(wanted)
        if wanted:
            return found or {}
        rows = found["screens"] if found else []
        busy = any(row["id"] != "desktop" for row in rows)
        return dict(screens=rows, note=state["note"] if found is None else "" if busy else "No agent uses a screen now.")
    threading.Thread(target=begin, daemon=True).start()
    with server(answer) as http:
        print(f"Navi OS: {http.address}\nThis address is private. Press Ctrl+C to stop.", file=sys.stderr, flush=True)
        webbrowser.open(http.address)
        try:
            while time.monotonic() - http.used < UNUSED:
                http.handle_request()
        except KeyboardInterrupt:
            pass
    return dict(closed=True)
