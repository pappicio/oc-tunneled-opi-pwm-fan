"""The page of a plugin on the printer's touchscreen (a HappyPlugin of HappyScreen 0.8.0 or later), from the SBC.

The same file in every plugin that has such a page. Two parts:
- the choice of the user: "on" (the page is there or not) and "items" (what he ticked). One for the plugin on the SBC and for the
  one on the printer: it is on the board of the API Server of the printer, with a copy here, and the higher "rev" wins. It is read
  when the service starts, when a page (web or touchscreen) opens and when the Moonraker in use changes, and written when it
  changes. The API Server also puts the page on the touchscreen and takes it away. While it does not answer: once a minute.
- the agent: the service signs up to Moonraker and the page calls server.extensions.request. Nothing goes through Klipper, so a
  print is never touched. Only while the page is on. Standard library only."""
import base64
import json
import os
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request

import oc_net

AGAIN = 60.0
MAX_MESSAGE = 1024 * 1024


class Closed(OSError):
    pass


def ask(ip, port, path, data=None):
    request = urllib.request.Request("http://%s:%d/api/%s" % (ip, port, path), data=data)
    go = oc_net.send if path.startswith("cmd/") else oc_net._open      # one for all: a new one each time loads all the certificates again
    with go(request, timeout=8) as r:
        return json.load(r)


class HappyScreen:
    def __init__(self, page, key, agent, version, path, printer, moonraker, valid, answer, log, stop, port=8765, on=False, items=(),
                 most=40):
        """page: its folder in the API Server. key: on the board. agent: name for Moonraker. path: the copy here.
        printer(): IP of the printer or None. moonraker(): URL in use or "". valid(item): may it be ticked.
        answer(method, asked): what the page gets; ValueError is told to it."""
        self.page, self.key, self.agent, self.version, self.path = page, key, agent, version, path
        self.printer, self.moonraker, self.valid, self.answer, self.log = printer, moonraker, valid, answer, log
        self.stop, self.port, self.most = stop, port, most
        self.lock, self.asking, self.wake = threading.RLock(), threading.Lock(), threading.Event()
        self.placed, self.note, self.changes = None, "", 0
        self.connected, self.url, self.buffer = False, "", bytearray()
        try:
            with open(path, encoding="utf-8") as f:
                self.now = self.clean(json.load(f))
        except (OSError, ValueError):
            self.now = None
        self.now = self.now or {"rev": 0, "on": on, "items": list(items)}
        if not self.now["rev"] and not self.now["on"]:
            self.placed = False         # never used: nothing to take away

    def start(self):
        for work in (self.run_choice, self.run_agent):
            threading.Thread(target=work, daemon=True).start()
        self.wake.set()

    # ------------------------------------------------------------ the choice

    def clean(self, raw):
        if not isinstance(raw, dict) or not isinstance(raw.get("items"), list) or not isinstance(raw.get("rev"), int) or raw["rev"] < 0:
            return None
        items = []
        for x in raw["items"]:
            if isinstance(x, str) and 0 < len(x) <= 80 and x not in items:
                items.append(x)
        return {"rev": raw["rev"], "on": raw.get("on") is True, "items": items[:self.most]}

    def keep(self, new):
        self.now = new
        temp = str(self.path) + ".tmp"
        with open(temp, "w", encoding="utf-8") as f:
            json.dump(new, f)
        os.replace(temp, self.path)

    def set(self, data):
        """{"items": [...]} and/or {"on": true}"""
        items, on = data.get("items", self.now["items"]), data.get("on", self.now["on"])
        if not ("items" in data or "on" in data) or not isinstance(items, list) or not isinstance(on, bool):
            raise ValueError("'items' or 'on' expected")
        if "items" in data and not all(isinstance(x, str) and (x in self.now["items"] or self.valid(x)) for x in items):
            raise ValueError("unknown item")
        with self.lock:
            new = self.clean({"rev": self.now["rev"] + 1, "on": on, "items": items})
            if new is None or len(new["items"]) != len(items):
                raise ValueError("at most %d, each one once" % self.most)
            self.keep(new)
        self.wake.set()
        return self.shown()

    def shown(self):
        return dict(self.now, note=self.note)

    def fresh(self):
        """For the web page: the choice of the printer if it answers at once, else the one here."""
        t = threading.Thread(target=self.sync, daemon=True)
        t.start()
        t.join(1.5)
        return self.shown()

    def edited(self):
        """The names of the items may be others."""
        self.changes += 1

    def label(self):
        return "%d.%d" % (self.now["rev"], self.changes)

    def run_choice(self):
        while not self.stop.is_set():
            self.wake.wait()
            self.wake.clear()
            while not self.stop.is_set() and not self.sync():
                self.wake.wait(AGAIN)
                self.wake.clear()

    def sync(self):
        with self.asking:
            try:
                ip = self.printer()
                return bool(ip) and self.sync_choice(ip) and self.sync_page(ip)
            except (OSError, ValueError) as e:
                self.log("touchscreen: the API Server of the printer does not answer: %s" % e)
                return False

    def sync_choice(self, ip):
        there = None
        try:
            there = self.clean(json.loads(ask(ip, self.port, "data/" + self.key).get("value") or "null"))
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
        except (ValueError, AttributeError):
            pass
        with self.lock:
            mine = self.now
            if there and there["rev"] > mine["rev"]:
                self.keep(there)
                return True
        if mine["rev"] and (not there or there["rev"] < mine["rev"]):
            ask(ip, self.port, "data/" + self.key, json.dumps(mine).encode())
        return self.now is mine         # changed meanwhile: once more

    def sync_page(self, ip):
        """The page put there or taken away: once at start, then only when that changes."""
        on = self.now["on"]
        if on == self.placed:
            return True
        try:
            said = ask(ip, self.port, "cmd/oc-happyscreen", json.dumps({"install" if on else "remove": self.page}).encode())
            self.note = str(said.get("stdout") or said.get("stderr") or "").strip()
            if self.note == "bad request":
                self.note = "Update api-server on the printer."
        except urllib.error.HTTPError as e:
            if e.code != 404:
                raise
            self.note = "Update api-server on the printer." if on else ""
        self.placed = on
        if self.note:
            self.log("touchscreen: " + self.note)
        return self.now["on"] == on

    # ------------------------------------------------------------ the agent

    def reply(self, message):
        out, asked = {"jsonrpc": "2.0", "id": message["id"]}, message.get("params")
        asked = asked if isinstance(asked, dict) else {}
        if message["method"] == "buttons" or asked.get("opened"):
            self.wake.set()             # the screen has started, or its page was opened: the choice again
        try:
            out["result"] = self.answer(message["method"], asked)
        except (ValueError, OSError, RuntimeError) as e:
            out["error"] = {"code": 400, "message": str(e)}
        return out

    @staticmethod
    def send(s, data, opcode=1):
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        size, mask = len(data), os.urandom(4)
        head = bytes([0x80 | opcode, 0x80 | size]) if size < 126 else bytes([0x80 | opcode, 0xFE]) + size.to_bytes(2, "big")
        s.sendall(head + mask + bytes(b ^ mask[k & 3] for k, b in enumerate(data)))

    def wanted(self):
        try:
            return (self.moonraker() or "") if self.now["on"] else ""
        except (OSError, RuntimeError, ValueError):
            return ""

    def exactly(self, s, size):
        """The next bytes. A quiet line is asked if it is still there: after 20 seconds without an answer, it is not."""
        quiet = 0
        while len(self.buffer) < size:
            if self.stop.is_set() or self.wanted() != self.url:
                raise Closed("the address has changed")
            try:
                data = s.recv(65536)
            except socket.timeout:
                quiet += 1
                if quiet > 8:
                    raise Closed("no answer") from None
                if quiet % 4 == 0:
                    self.send(s, b"", 9)
                continue
            if not data:
                raise Closed("closed")
            quiet = 0
            self.buffer += data
        data = bytes(self.buffer[:size])
        del self.buffer[:size]
        return data

    def headers(self, s):
        while b"\r\n\r\n" not in self.buffer:
            if len(self.buffer) > 16384:
                raise Closed("no websocket")
            self.buffer = bytearray(self.exactly(s, len(self.buffer) + 1)) + self.buffer
        head, _, self.buffer = self.buffer.partition(b"\r\n\r\n")
        if b" 101" not in head.split(b"\r\n")[0]:
            raise Closed("no websocket")

    def messages(self, s):
        text = b""
        while True:
            head = self.exactly(s, 2)
            size, op = head[1] & 0x7F, head[0] & 0x0F
            if size > 125:
                size = int.from_bytes(self.exactly(s, 2 if size == 126 else 8), "big")
            if size + len(text) > MAX_MESSAGE:
                raise Closed("message too long")
            data = self.exactly(s, size)
            if op == 8:
                raise Closed("closed")
            if op == 9:
                self.send(s, data[:125], 10)
            elif op in (0, 1):
                text = data if op == 1 else text + data
                if head[0] & 0x80:
                    yield text
                    text = b""

    def talk(self):
        parts = urllib.parse.urlsplit(self.url)
        with socket.create_connection((parts.hostname, parts.port or 80), timeout=5) as s:
            s.sendall(("GET /websocket HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                       "Sec-WebSocket-Version: 13\r\n\r\n" % (parts.netloc, base64.b64encode(os.urandom(16)).decode())).encode())
            s.settimeout(2.5)
            self.buffer = bytearray()
            self.headers(s)
            self.send(s, {"jsonrpc": "2.0", "id": 1, "method": "server.connection.identify", "params": {
                "client_name": self.agent, "version": self.version, "type": "agent", "url": "https://github.com/pappicio"}})
            for text in self.messages(s):
                if b'"id"' not in text:                     # the news Moonraker sends to everybody
                    continue
                message = json.loads(text)
                if message.get("id") == 1 and "method" not in message:
                    if "error" in message:                  # the one before is still there: later
                        raise Closed(str(message["error"].get("message")))
                    self.connected = True
                    self.wake.set()                         # another Moonraker: SoC or tunneled mode
                elif "method" in message and "id" in message:
                    self.send(s, self.reply(message))

    def run_agent(self):
        while not self.stop.is_set():
            self.url = self.wanted()
            if self.url.startswith("http://"):
                try:
                    self.talk()
                except (OSError, ValueError, KeyError, AttributeError, TypeError):
                    pass
                self.connected = False
            self.stop.wait(5.0 if self.url else 1.0)
