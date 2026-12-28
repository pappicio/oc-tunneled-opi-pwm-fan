#!/usr/bin/env python3
import os
import subprocess
import sys
import json
import time
import signal
import shutil
import threading
import collections
import re
import traceback
import urllib.request
import urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE_DIR, "bin"))
sys.dont_write_bytecode = True
from fan_screen import PAGE, Screen  # noqa: E402
from happyscreen import ask as ask_printer  # noqa: E402

# Default nel repo (mai scritto); config utente fuori dal repo, cosi' git resta pulito
DEFAULTS_FILE = os.path.join(BASE_DIR, "config.json")
CONFIG_DIR = os.path.expanduser("~/printer_data/config")
CONFIG_FILE = os.path.join(CONFIG_DIR, "opi-pwm-fan.json")
WEB_INDEX = os.path.join(BASE_DIR, "web", "index.html")

PWM_CHIP = "/sys/class/pwm/pwmchip0"
PWM_CHANNEL = f"{PWM_CHIP}/pwm0"
THERMAL_ZONE = "/sys/class/thermal/thermal_zone0/temp"
DEFAULT_FREQUENCY_HZ = 25000  # Noctua/Intel 4-pin: 25 kHz
FREQ_MIN_HZ = 10
FREQ_MAX_HZ = 50000
WEB_PORT = 8099

DEFAULT_CONFIG = {
    "temp_min": 45.0,
    "temp_max": 70.0,
    "min_pwm_pct": 25,
    "max_pwm_pct": 100,
    "pwm_step_pct": 5,
    "hysteresis": 3.0,
    "poll_interval": 2.0,
    "manual_override": False,
    "manual_pwm_pct": 50,
    "pwm_frequency_hz": DEFAULT_FREQUENCY_HZ,
    "pwm_inverted": True,
    "startup_boost_ms": 1000,
    "tach_enabled": True,
    "tach_chip": "gpiochip0",
    "tach_line": 37,
    "tach_ppr": 2,
    "stall_alarm_s": 5,
    "bridge_enabled": True,
    "curve_gamma": 2.0
}

SAMPLE = 1.0            # seconds between two readings, on the page and on the bridge
CONTROL_MIN = 0.5       # poll_interval, when the curve decides the power again, is not under this
TACH_WINDOW = 2.0       # RPM over the last seconds: with fewer pulses the number would jump
HISTORY_EVERY = 2.0
BRIDGE_ALL_EVERY = 30   # an unchanged value is sent again after these seconds: the Creator hides old ones

startup_boost_until = 0.0

# ------------------------------------------------------------------ bridge
# Pubblica i dati della ventola sulla bacheca del ponte SBC <-> Creator:
#  - in locale  ~/printer_data/bridge/data/<chiave>  (Klipper in tunneled)
#  - sulla Creator  POST http://<IP Creator>:8765/api/data/<chiave>  (Klipper in SoC)
# Valori in millesimi, pronti per [temperature_sensor] sensor_type: temperature_host
BRIDGE_DATA = os.path.join(os.path.expanduser("~"), "printer_data", "bridge", "data")
BRIDGE_KEYS = ("sbc_fan_rpm", "sbc_fan_pwm", "sbc_fan_stall")
IP_RE = re.compile(r"[0-9]{1,3}(\.[0-9]{1,3}){3}")
bridge_latest = {}
bridge_event = threading.Event()


def bridge_local_put(key, value):
    """Stesso file, riempito di spazi: Klipper (temperature_host) tiene il file
    aperto e lo rilegge col seek, quindi niente file nuovo + rename."""
    os.makedirs(BRIDGE_DATA, exist_ok=True)
    data = str(value).encode()
    try:
        fd = os.open(os.path.join(BRIDGE_DATA, key), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            size = os.fstat(fd).st_size
            buf = data + b" " * max(0, size - len(data) - 1) + b"\n"
            os.pwrite(fd, buf, 0)
        finally:
            os.close(fd)
    except OSError:
        pass


def creator_ip():
    """IP della Creator tenuto aggiornato dal mode monitor (niente mDNS qui)."""
    path = os.path.join(BRIDGE_DATA, "creator_ip")
    try:
        if time.time() - os.path.getmtime(path) > 300:
            return None
        with open(path) as f:
            ip = f.read().strip()
        return ip if IP_RE.fullmatch(ip) else None
    except OSError:
        return None


def bridge_loop():
    last_error = None
    sent, sent_all = {}, 0.0
    while running:
        bridge_event.wait(10)
        bridge_event.clear()
        with state_lock:
            enabled = config.get("bridge_enabled", True)
            values = dict(bridge_latest)
        if not enabled or not values:
            continue
        if time.monotonic() - sent_all >= BRIDGE_ALL_EVERY:
            sent, sent_all = {}, time.monotonic()
        fresh = {key: value for key, value in values.items() if sent.get(key) != value}
        if not fresh:
            continue
        for key, value in fresh.items():
            bridge_local_put(key, value)
        sent.update(fresh)
        ip = creator_ip()
        if not ip:
            sent = {}
            continue
        error = None
        for key, value in fresh.items():
            try:
                req = urllib.request.Request(f"http://{ip}:8765/api/data/{key}",
                                             data=str(value).encode(), method="POST",
                                             headers={"Content-Type": "text/plain"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    resp.read()
            except Exception as exc:
                error = f"{key}: {exc}"
                sent = {}       # all of them again
                break
        if error != last_error:
            print(f"[BRIDGE] {'errore ' + error if error else 'invio alla Creator ok (' + ip + ')'}", flush=True)
            last_error = error

state_lock = threading.Lock()
config = DEFAULT_CONFIG.copy()
telemetry = {
    "cpu_temp": 0.0,
    "pwm_pct": 0,
    "duty_ns": 0,
    "period_ns": 1_000_000_000 // DEFAULT_FREQUENCY_HZ,
    "fan_active": False,
    "mode": "AUTO",
    "rpm": None,
    "tach_status": "off",
    "fan_stall": False
}
running = True
# storico per il grafico: (epoch, temp, pwm%, rpm) a ogni ciclo, ~30 min a 2 s
history = collections.deque(maxlen=900)


def load_config():
    global config
    # 1) default del repo, 2) sopra il config utente (se manca, lo crea dai default)
    for path in (DEFAULTS_FILE, CONFIG_FILE):
        if os.path.exists(path):
            try:
                with open(path, "r") as f:
                    config.update(json.load(f))
            except Exception as e:
                print(f"[WARN] Errore lettura {path}: {e}", flush=True)
    # Solo due modi: 4 fili (25 kHz, priorita') o 2 fili (20 Hz). Altro -> 4 fili.
    try:
        f = int(config.get("pwm_frequency_hz") or 0)
    except Exception:
        f = 0
    config["pwm_frequency_hz"] = 20 if f == 20 else DEFAULT_FREQUENCY_HZ
    for k, v in DEFAULT_CONFIG.items():
        config.setdefault(k, v)
    for k in ("off_duty_ns", "active_duty_ns"):
        config.pop(k, None)
    save_config()


def save_config():
    try:
        os.makedirs(CONFIG_DIR, exist_ok=True)
        with open(CONFIG_FILE, "w") as f:
            json.dump(config, f, indent=2)
    except Exception as e:
        print(f"[ERR] Errore salvataggio config.json: {e}", flush=True)


def write_sysfs(path, value):
    try:
        with open(path, "w") as f:
            f.write(str(value))
    except Exception as e:
        print(f"[ERR] Scrittura sysfs {path}={value}: {e}", flush=True)


def read_cpu_temp():
    try:
        with open(THERMAL_ZONE, "r") as f:
            return round(float(f.read().strip()) / 1000.0, 1)
    except Exception:
        return 60.0


def clamp_freq(freq):
    try:
        freq = int(freq)
    except Exception:
        freq = DEFAULT_FREQUENCY_HZ
    return max(FREQ_MIN_HZ, min(FREQ_MAX_HZ, freq))


def get_period_ns(cfg):
    return 1_000_000_000 // clamp_freq(cfg.get("pwm_frequency_hz", DEFAULT_FREQUENCY_HZ))


def polarity_of(cfg):
    return "inversed" if cfg.get("pwm_inverted", True) else "normal"


def duty_for(pct, period_ns, cfg):
    # Con polarita' "inversed" il kernel inverte gia' l'uscita: il duty scritto
    # resta il tempo "attivo" logico. Qui manteniamo la logica storica del plugin:
    # inversed -> duty = (100-pct), normal -> duty = pct.
    if cfg.get("pwm_inverted", True):
        return int(((100 - pct) / 100.0) * period_ns)
    return int((pct / 100.0) * period_ns)


def _read_sysfs_str(path_str):
    try:
        with open(path_str, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return None


def apply_pwm_hw(period_ns, duty_ns, polarity):
    """Riprogramma il canale: disable -> duty 0 -> polarity -> period -> duty -> enable.
    Il duty va azzerato PRIMA di cambiare period, altrimenti il kernel rifiuta."""
    write_sysfs(f"{PWM_CHANNEL}/enable", 0)
    write_sysfs(f"{PWM_CHANNEL}/duty_cycle", 0)
    if _read_sysfs_str(f"{PWM_CHANNEL}/polarity") != polarity:
        write_sysfs(f"{PWM_CHANNEL}/polarity", polarity)
    write_sysfs(f"{PWM_CHANNEL}/period", period_ns)
    write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_ns)
    write_sysfs(f"{PWM_CHANNEL}/enable", 1)


def setup_pwm():
    if not os.path.exists(PWM_CHANNEL):
        write_sysfs(f"{PWM_CHIP}/export", 0)
        time.sleep(0.2)
    with state_lock:
        cfg = config.copy()
    period_ns = get_period_ns(cfg)
    apply_pwm_hw(period_ns, duty_for(100, period_ns, cfg), polarity_of(cfg))


class Tach:
    """Conta i fronti di discesa del filo tach (verde) tramite gpiomon (libgpiod v1/v2),
    con pull-up interno: niente resistenza esterna."""

    def __init__(self):
        self.lock = threading.Lock()
        self.count = 0
        self.proc = None
        self.sig = None
        self.status = "off"
        self.v2 = None

    def _detect_v2(self):
        if self.v2 is None:
            try:
                out = subprocess.run(["gpiomon", "--version"], capture_output=True, text=True, timeout=3).stdout
                self.v2 = " v2" in out
            except Exception:
                self.v2 = False
        return self.v2

    def _cmd(self, chip, line):
        if self._detect_v2():
            cmd = ["gpiomon", "-b", "pull-up", "-e", "falling", "-c", chip, str(line)]
        else:
            cmd = ["gpiomon", "-B", "pull-up", "-f", chip, str(line)]
        if shutil.which("stdbuf"):
            cmd = ["stdbuf", "-oL"] + cmd
        return cmd

    def _reader(self, proc):
        for _ in proc.stdout:
            with self.lock:
                self.count += 1

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except Exception:
                self.proc.kill()
        self.proc = None

    def ensure(self, cfg):
        """Avvia/riavvia gpiomon se serve. Ritorna True se il tach e' attivo."""
        if not cfg.get("tach_enabled", True):
            self.stop()
            self.status = "off"
            return False
        sig = (cfg.get("tach_chip", "gpiochip0"), int(cfg.get("tach_line", 37)))
        if self.proc and self.proc.poll() is None and sig == self.sig:
            return True
        self.stop()
        if not shutil.which("gpiomon"):
            self.status = "gpiomon mancante (sudo apt install gpiod)"
            return False
        try:
            self.proc = subprocess.Popen(self._cmd(*sig), stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE, text=True, bufsize=1)
        except Exception as e:
            self.status = f"errore avvio gpiomon: {e}"
            return False
        time.sleep(0.3)
        if self.proc.poll() is not None:
            err = (self.proc.stderr.read() or "").strip().splitlines()
            self.status = "gpiomon: " + (err[-1] if err else "terminato")
            self.proc = None
            return False
        self.sig = sig
        self.status = f"ok ({sig[0]} line {sig[1]})"
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        return True

    def take(self):
        with self.lock:
            c = self.count
            self.count = 0
        return c


tach = Tach()


def compute_pwm_pct(temp, cfg, currently_active):
    if cfg.get("manual_override", False):
        pct = max(0, min(100, int(cfg.get("manual_pwm_pct", 50))))
        return pct, (pct > 0)

    t_min = float(cfg["temp_min"])
    t_max = max(t_min + 1.0, float(cfg["temp_max"]))
    min_pct = max(0, min(100, int(cfg["min_pwm_pct"])))
    max_pct = max(min_pct, min(100, int(cfg["max_pwm_pct"])))
    step = max(1, int(cfg["pwm_step_pct"]))
    hyst = max(0.0, float(cfg["hysteresis"]))

    active = currently_active
    if not active:
        if temp >= t_min:
            active = True
        else:
            return 0, False
    else:
        if temp <= (t_min - hyst):
            return 0, False

    if temp >= t_max:
        raw_pct = max_pct
    else:
        # Nella fascia di isteresi temp < t_min: senza max() la potenza con gamma
        # non intero darebbe un numero complesso (crash del ciclo).
        ratio = max(0.0, (temp - t_min) / (t_max - t_min))
        # curva: 1 = retta, 2 = morbida (sale piano e accelera vicino a temp_max), 3 = molto morbida
        try:
            gamma = max(0.5, min(4.0, float(cfg.get("curve_gamma", 2.0))))
        except (TypeError, ValueError):
            gamma = 2.0
        raw_pct = min_pct + (ratio ** gamma) * (max_pct - min_pct)

    stepped_pct = round(raw_pct / step) * step
    stepped_pct = max(min_pct, min(max_pct, int(stepped_pct)))
    return stepped_pct, True


class Speed:
    """RPM from the pulses of the last TACH_WINDOW seconds."""

    def __init__(self, now):
        self.reads = collections.deque([(now, 0)])      # (time, pulses since the one before)

    def rpm(self, now, pulses, ppr):
        self.reads.append((now, pulses))
        while len(self.reads) > 2 and now - self.reads[1][0] >= TACH_WINDOW:
            self.reads.popleft()
        dt = now - self.reads[0][0]
        return int(round(sum(n for _t, n in list(self.reads)[1:]) / dt * 60.0 / ppr)) if dt > 0 else None


def pwm_loop():
    last_duty = -1
    last_hw = None
    fan_active = False
    tach.take()
    speed = Speed(time.monotonic())
    stall_since = None
    decided_at, decided_cfg, pct = None, None, 0
    history_at = -HISTORY_EVERY

    while running:
        temp = read_cpu_temp()
        with state_lock:
            cfg = config.copy()

        period_ns = get_period_ns(cfg)
        polarity = polarity_of(cfg)
        # the power changes at poll_interval, not at every reading: or it would follow each small jump of the temperature
        poll = max(CONTROL_MIN, float(cfg.get("poll_interval", 2.0)))
        now = time.monotonic()
        if decided_at is None or now - decided_at >= poll - 0.1 or cfg != decided_cfg:
            pct, fan_active = compute_pwm_pct(temp, cfg, fan_active)
            decided_at, decided_cfg = now, cfg
        boosting = (startup_boost_until - time.monotonic()) > 0
        if boosting:
            pct, fan_active = 100, True
            decided_at = None

        duty_ns = duty_for(pct, period_ns, cfg)

        if (period_ns, polarity) != last_hw:
            apply_pwm_hw(period_ns, duty_ns, polarity)
            last_hw = (period_ns, polarity)
            last_duty = duty_ns
        elif duty_ns != last_duty:
            write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_ns)
            last_duty = duty_ns

        # --- contagiri ---
        rpm = None
        now = time.monotonic()
        if tach.ensure(cfg):
            rpm = speed.rpm(now, tach.take(), max(1, int(cfg.get("tach_ppr", 2))))
        else:
            tach.take()
            speed = Speed(now)

        stall = False
        if rpm is not None and pct > 0 and not boosting:
            if rpm == 0:
                stall_since = stall_since or now
                stall = (now - stall_since) >= float(cfg.get("stall_alarm_s", 5))
            else:
                stall_since = None
        else:
            stall_since = None
        if stall and not telemetry.get("fan_stall"):
            print(f"[ALARM] Ventola ferma: PWM {pct}% ma 0 RPM", flush=True)

        with state_lock:
            telemetry["cpu_temp"] = temp
            telemetry["pwm_pct"] = pct
            telemetry["duty_ns"] = duty_ns
            telemetry["period_ns"] = period_ns
            telemetry["fan_active"] = fan_active
            telemetry["mode"] = "MANUALE" if cfg.get("manual_override") else "AUTO"
            telemetry["rpm"] = rpm
            telemetry["tach_status"] = tach.status
            telemetry["fan_stall"] = stall
            if now - history_at >= HISTORY_EVERY - 0.1:
                history.append((round(time.time(), 1), temp, pct, rpm))
                history_at = now
            if rpm is not None:
                bridge_latest["sbc_fan_rpm"] = rpm * 1000
                bridge_latest["sbc_fan_stall"] = 1000 if stall else 0
            bridge_latest["sbc_fan_pwm"] = pct * 1000
        bridge_event.set()

        remaining = startup_boost_until - time.monotonic()
        time.sleep(min(SAMPLE, remaining) if remaining > 0 else SAMPLE)


def pwm_supervisor():
    """Il controllo ventola non deve mai morire: su errore lo scrive nel log,
    mette la ventola al 100% e riavvia il ciclo dopo 5 s."""
    while running:
        try:
            pwm_loop()
        except Exception:
            if not running:
                return
            print("[ERR] Ciclo ventola interrotto, 100% di sicurezza e riavvio tra 5 s:\n"
                  + traceback.format_exc(), flush=True)
            try:
                with state_lock:
                    cfg = config.copy()
                period_ns = get_period_ns(cfg)
                duty_ns = duty_for(100, period_ns, cfg)
                apply_pwm_hw(period_ns, duty_ns, polarity_of(cfg))
                with state_lock:
                    telemetry.update(cpu_temp=read_cpu_temp(), pwm_pct=100, duty_ns=duty_ns,
                                     period_ns=period_ns, fan_active=True, mode="ERRORE",
                                     rpm=None, fan_stall=False)
            except Exception:
                traceback.print_exc()
            time.sleep(5)


class WebHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _send_json(self, data, status=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/" or self.path == "/index.html":
            try:
                with open(WEB_INDEX, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
            except Exception as e:
                self._send_json({"error": str(e)}, 500)
        elif self.path == "/api/screen":
            self._send_json(screen.for_web(screen.fresh()))
        elif self.path == "/api/history":
            with state_lock:
                rows = list(history)
            self._send_json({"history": rows})
        elif self.path == "/api/status":
            with state_lock:
                payload = {
                    "telemetry": telemetry.copy(),
                    "config": config.copy()
                }
            self._send_json(payload)
        else:
            self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        if self.path == "/api/screen":
            try:
                raw = self.rfile.read(min(16384, int(self.headers.get("Content-Length", 0))))
                self._send_json(screen.for_web(screen.set(json.loads(raw.decode("utf-8")))))
            except (ValueError, AttributeError) as e:
                self._send_json({"error": str(e)}, 400)
            except OSError as e:
                self._send_json({"error": str(e)}, 500)
        elif self.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            try:
                new_cfg = json.loads(raw.decode("utf-8"))
                with state_lock:
                    for key in DEFAULT_CONFIG:
                        if key in new_cfg and new_cfg[key] is not None:
                            config[key] = new_cfg[key]
                    try:
                        f = int(config.get("pwm_frequency_hz") or 0)
                    except Exception:
                        f = 0
                    config["pwm_frequency_hz"] = 20 if f == 20 else DEFAULT_FREQUENCY_HZ
                    save_config()
                    updated = config.copy()
                self._send_json({"ok": True, "config": updated})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 400)
        else:
            self._send_json({"error": "Not found"}, 404)


# ------------------------------------------------------------------ pagina su HappyScreen
API_PORT = int(os.environ.get("OC_PRINTER_API_PORT") or 8765)
stopped = threading.Event()
screen = None


def screen_config():
    with state_lock:
        return config.copy()


def screen_status():
    with state_lock:
        return telemetry.copy()


def screen_save(key, value):
    with state_lock:
        config[key] = value
        save_config()


def make_screen():
    with open(os.path.join(BASE_DIR, "opencreator-plugin.json"), encoding="utf-8") as f:
        version = json.load(f)["version"]
    return Screen(screen_config, screen_status, screen_save, creator_ip, version,
                  os.path.join(CONFIG_DIR, "opi-pwm-fan-screen.json"), lambda text: print(text, flush=True), stopped,
                  os.environ.get("OC_MODE_MONITOR") or "http://127.0.0.1:8765",
                  os.environ.get("OC_LOCAL_MOONRAKER") or "http://127.0.0.1:7125", API_PORT)


def cleanup(signum=None, frame=None):
    global running
    running = False
    stopped.set()
    tach.stop()
    # In uscita lascia la ventola al 100%.
    with state_lock:
        cfg = config.copy()
    write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_for(100, get_period_ns(cfg), cfg))
    sys.exit(0)


def main():
    if "--remove-page" in sys.argv[1:]:
        try:
            print(ask_printer(creator_ip(), API_PORT, "cmd/oc-happyscreen", json.dumps({"remove": PAGE}).encode()).get("stdout", "").strip())
        except (OSError, ValueError):
            pass                # nessuna pagina, o stampante spenta
        return
    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    # Prima la porta: se un'altra istanza e' gia' attiva, esci SENZA toccare il PWM
    try:
        server = ThreadingHTTPServer(("0.0.0.0", WEB_PORT), WebHandler)
    except OSError as e:
        print(f"[ERR] Porta {WEB_PORT} occupata (altra istanza attiva?): {e}", flush=True)
        sys.exit(1)

    subprocess.run(
        ["sudo", "-n", os.path.join(BASE_DIR, "bin", "pwm_prepare.sh")],
        check=False,
    )

    global startup_boost_until, screen
    load_config()
    screen = make_screen()
    setup_pwm()
    with state_lock:
        startup_boost_until = time.monotonic() + max(100, min(3000, int(config.get("startup_boost_ms", 1000)))) / 1000.0

    t = threading.Thread(target=pwm_supervisor, daemon=True)
    t.start()
    threading.Thread(target=bridge_loop, name="bridge", daemon=True).start()
    screen.start()

    print(f"[INFO] Web UI attiva su http://0.0.0.0:{WEB_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
