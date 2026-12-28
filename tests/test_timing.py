"""Readings every second, steady RPM, power decided at poll_interval, only changes on the bridge."""
import http.server, importlib.util, os, sys, tempfile, threading, time
home = tempfile.mkdtemp(); os.environ["HOME"] = home
here = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, here + "/bin")
spec = importlib.util.spec_from_file_location("fan_daemon", here + "/bin/fan_daemon.py"); d = importlib.util.module_from_spec(spec); spec.loader.exec_module(d)
bad = 0
def check(what, ok):
    global bad
    bad += not ok; print("PASS" if ok else "FAIL", what)
s = d.Speed(0.0); got = [s.rpm(i, 33 + i % 2, 2) for i in range(1, 30)]
check("1000 RPM stays steady: %s" % sorted(set(got[3:])), all(990 <= r <= 1020 for r in got[3:]))
check("stopped fan reads 0 within the window", [s.rpm(30 + i, 0, 2) for i in range(3)][-1] == 0)
posts, writes, temps, answer = [], [], [46.0], [200]
class H(http.server.BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def do_POST(s): posts.append((time.time(), s.path.rsplit("/", 1)[1], s.rfile.read(int(s.headers["Content-Length"])).decode())); s.send_response(answer[0]); s.end_headers()
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
real = d.urllib.request.Request; d.urllib.request.Request = lambda u, **k: real(u.replace(":8765", ":%d" % srv.server_port), **k)
d.creator_ip = lambda: "127.0.0.1"; d.write_sysfs = lambda p, v: writes.append((time.time(), p, v)); d.apply_pwm_hw = lambda *a: None
d.read_cpu_temp = lambda: temps[0]
class T:
    status = "ok"
    def ensure(self, cfg): return True
    def take(self): n, self.n = getattr(self, "n", 0), 33; return n
d.tach = T(); d.config["poll_interval"] = 2.0
for f in (d.pwm_loop, d.bridge_loop): threading.Thread(target=f, daemon=True).start()
time.sleep(6)
check("history every 2 s: %d" % len(d.history), 3 <= len(d.history) <= 4)
n = len(posts); time.sleep(3); check("steady values are not sent again: %d in 3 s" % (len(posts) - n), len(posts) - n <= 3)
temps[0] = 69.0; t = time.time(); time.sleep(3.3)
check("new power decided within poll_interval, and sent", any(k == "sbc_fan_pwm" and int(v) > 80000 and p - t < 3.3 for p, k, v in posts))
with d.state_lock: d.config["manual_override"] = True; d.config["manual_pwm_pct"] = 37
t = time.time(); time.sleep(1.5); hit = [p - t for p, k, v in posts if k == "sbc_fan_pwm" and v == "37000"]
check("a setting is applied and sent in a second: %s" % hit, hit and hit[0] < 1.2)
answer[0] = 500
with d.state_lock: d.config["manual_pwm_pct"] = 40
time.sleep(1.5); answer[0] = 200; time.sleep(1.5); check("sent again after an error", [v for _p, k, v in posts if k == "sbc_fan_pwm"].count("40000") >= 2)
print("ALL OK" if not bad else "%d FAILED" % bad); os._exit(bool(bad))
