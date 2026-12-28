"""The page of the touchscreen: the choice, the agent and what it asks for.   python3 tests/test_happyscreen.py"""
import json, os, subprocess, sys, tempfile, threading, time, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
bad, PAGE = [], "oc-tunneled-opi-pwm-fan"
board = {"value": "", "pages": [], "up": True}
mode = [b"on"]
screen = {"agent": None, "ask": [], "answers": [], "links": 0}


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "   %s" % (detail,)))
    if not ok: bad.append(name)


def wait(test, seconds=9):
    end = time.time() + seconds
    while time.time() < end and not test(): time.sleep(0.05)
    return test()


class Fake(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def out(self, body, code=200):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def body(self): return self.rfile.read(int(self.headers["Content-Length"])).decode()


class Api(Fake):
    def do_GET(self):
        if not board["up"]: return self.out({}, 503)
        self.out({"value": board["value"]} if board["value"] else {}, 200 if board["value"] else 404)
    def do_POST(self):
        raw = self.body()
        if self.path == "/api/cmd/oc-happyscreen":
            board["pages"].append(json.loads(raw)); return self.out({"success": True, "stdout": "page %s\n" % list(json.loads(raw))[0]})
        board["value"] = raw; self.out({"success": True})


class Moon(Fake):
    def frame(self):
        head = self.rfile.read(2); size = head[1] & 0x7F
        size = int.from_bytes(self.rfile.read(2), "big") if size == 126 else size
        mask = self.rfile.read(4)
        if head[0] & 15 != 1: self.rfile.read(size); return self.frame()        # "are you there?"
        return json.loads(bytes(b ^ mask[k & 3] for k, b in enumerate(self.rfile.read(size))))
    def tell(self, message):
        raw = json.dumps(message).encode()
        self.wfile.write(b"\x81" + (bytes([len(raw)]) if len(raw) < 126 else b"\x7e" + len(raw).to_bytes(2, "big")) + raw); self.wfile.flush()
    def do_GET(self):
        if self.path == "/websocket":
            self.send_response(101); self.end_headers(); self.close_connection = True
            screen["agent"] = self.frame()["params"]; screen["links"] += 1; me = screen["links"]
            self.tell({"jsonrpc": "2.0", "result": {"connection_id": 1}, "id": 1})
            while screen["links"] == me:
                if screen["ask"]:
                    self.tell(dict(screen["ask"].pop(0), jsonrpc="2.0", id=77)); screen["answers"].append(self.frame())
                time.sleep(0.02)
            return None
        self.out(mode[0] if self.path == "/status" else {})


def serve(kind):
    s = ThreadingHTTPServer(("127.0.0.1", 0), kind); threading.Thread(target=s.serve_forever, daemon=True).start(); return s.server_port


api, moon = serve(Api), serve(Moon)
data, F = tempfile.mkdtemp(), "http://127.0.0.1:%d" % moon
os.makedirs(data + "/printer_data/bridge/data"); os.makedirs(data + "/printer_data/config")
with open(data + "/printer_data/bridge/data/creator_ip", "w") as f: f.write("127.0.0.1\n")
temp = data + "/temp"
START = ("import sys; sys.path.insert(0, %r); import fan_daemon as d; d.THERMAL_ZONE = %r; d.WEB_PORT = 18099; d.write_sysfs = lambda *a: None; "
         "d.main()" % (ROOT + "/bin", temp))


def hot(v):
    with open(temp, "w") as f: f.write(str(int(v * 1000)))


hot(50)
env = dict(os.environ, HOME=data, OC_MODE_MONITOR=F, OC_LOCAL_MOONRAKER=F, OC_PRINTER_API_PORT=str(api))
service = subprocess.Popen([sys.executable, "-B", "-c", START], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, env=env)


def call(path, body=None):
    r = urllib.request.Request("http://127.0.0.1:18099" + path, None if body is None else json.dumps(body).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=20) as x: return x.status, json.load(x)
    except urllib.error.HTTPError as e: return e.code, json.load(e)
    except OSError: return 0, {}


def touch(method, **params):
    count = len(screen["answers"]); screen["ask"].append({"method": method, "params": params})
    wait(lambda: len(screen["answers"]) > count); return screen["answers"][-1]


def state(): return touch("state")["result"]
def line(text, seconds=9): return wait(lambda: text in state()["line"]["text"], seconds)


def saved():
    with open(data + "/printer_data/config/opi-pwm-fan.json") as f: return json.load(f)


try:
    check("starts", wait(lambda: call("/api/screen")[0] == 200, 20))
    got = call("/api/screen")[1]
    check("off until it is wanted", not got["on"] and got["items"] == [] and not board["pages"] and screen["agent"] is None, got)
    got = call("/api/screen", {"on": True})[1]
    check("switched on: graphs and the main settings", got["items"][:3] == ["graph", "rpm", "manual_override"] and len(got["items"]) == 8
          and wait(lambda: board["pages"] == [{"install": PAGE}]), (got, board))
    check("signed up to Moonraker", wait(lambda: screen["agent"]) and screen["agent"]["client_name"] == "oc_opi_fan")
    call("/api/screen", {"items": [p["id"] for p in got["parts"]]})
    b = touch("buttons")["result"]
    check("graphs follow Klipper", b["items"][0]["kind"] == "graph" and b["items"][0]["series"][1]["scale"] == 100 and len(b["items"]) == 12, b["items"][0])
    check("in auto the manual speed is hidden", "manual_pwm_pct" in b["hidden"] and line("Auto: 50.0"), b)
    touch("tap", id="manual_override", value=True)
    touch("tap", id="manual_pwm_pct", value=80)
    check("manual", line("Manual: 50.0 °C, fan 80%") and state()["values"]["manual_pwm_pct"] == 80 and state()["hidden"].count("manual_pwm_pct") == 0
          and saved()["manual_override"] is True and saved()["manual_pwm_pct"] == 80, state())
    touch("tap", id="manual_override", value=False)
    touch("tap", id="temp_min", value=40.0); touch("tap", id="hysteresis", value=4.38); touch("tap", id="curve_gamma", value=1.62); touch("tap", id="startup_boost_ms", value=1234)
    c = saved()
    check("settings, as the web page writes them", (c["temp_min"], c["hysteresis"], c["curve_gamma"], c["startup_boost_ms"]) == (40, 4.5, 1.5, 1200), c)
    touch("tap", id="temp_min", value=85)
    check("start above full speed: no, and it says why", "below the full speed" in state()["line"]["text"] and saved()["temp_min"] == 40 and state()["values"]["temp_min"] == 40)
    touch("tap", id="max_pwm_pct", value=10); check("lowest above highest: no", saved()["max_pwm_pct"] == 100)
    check("wrong requests", all("error" in touch(m, **a) for m, a in (("tap", {"id": "zz"}), ("tap", {"id": "graph"}), ("tap", {"id": "temp_min", "value": 500}),
                                                                    ("tap", {"id": "temp_min", "value": True}), ("tap", {"id": "manual_override", "value": 1}), ("x", {}))))
    hot(82)
    check("hot is said", line("Hot!", 20), state())
    links = screen["links"]; mode[0] = b"off"
    check("SoC mode: it goes to the other Moonraker", wait(lambda: screen["links"] == links and not call("/api/screen")[0] == 0, 1))
    mode[0] = b"on"
    call("/api/screen", {"on": False})
    check("switched off: page away, choice kept", wait(lambda: board["pages"][-1] == {"remove": PAGE}) and len(call("/api/screen")[1]["items"]) == 12, board)
    check("the web page still works", call("/api/config", {"temp_min": 45})[1]["ok"] and call("/api/status")[1]["config"]["temp_min"] == 45)
    board["pages"].clear()
    subprocess.run([sys.executable, "-B", ROOT + "/bin/fan_daemon.py", "--remove-page"], env=env, timeout=30)
    check("uninstall takes the page away", board["pages"] == [{"remove": PAGE}], board)
finally:
    service.terminate(); log = service.communicate()[0]
check("no errors in the log", "Traceback" not in log and "[ERR]" not in log, log[-1500:])
print("ALL OK" if not bad else "FAILED: " + ", ".join(bad)); sys.exit(bool(bad))
