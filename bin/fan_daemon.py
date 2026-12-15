#!/usr/bin/env python3
import os
import subprocess
import sys
import json
import time
import signal
import threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
WEB_INDEX = os.path.join(BASE_DIR, "web", "index.html")

PWM_CHIP = "/sys/class/pwm/pwmchip0"
PWM_CHANNEL = f"{PWM_CHIP}/pwm0"
THERMAL_ZONE = "/sys/class/thermal/thermal_zone0/temp"
DEFAULT_FREQUENCY_HZ = 20
PWM_POLARITY = "inversed"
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
    "startup_boost_ms": 1000
}

startup_boost_until = 0.0

state_lock = threading.Lock()
config = DEFAULT_CONFIG.copy()
telemetry = {
    "cpu_temp": 0.0,
    "pwm_pct": 0,
    "duty_ns": 0,
    "period_ns": 1_000_000_000 // DEFAULT_FREQUENCY_HZ,
    "fan_active": False,
    "mode": "AUTO"
}
running = True


def load_config():
    global config
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r") as f:
                loaded = json.load(f)
                config.update(loaded)
        except Exception as e:
            print(f"[WARN] Errore lettura config.json, uso default: {e}", flush=True)
    else:
        save_config()


def save_config():
    try:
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


def get_period_ns(cfg):
    freq = int(cfg.get("pwm_frequency_hz", DEFAULT_FREQUENCY_HZ))
    freq = max(5, min(100, round(freq / 5) * 5))
    return 1_000_000_000 // freq


def _read_sysfs_str(path_str):
    try:
        with open(path_str, "r", encoding="utf-8") as f:
            return f.read().strip()
    except Exception:
        return None


def setup_pwm():
    if not os.path.exists(PWM_CHANNEL):
        write_sysfs(f"{PWM_CHIP}/export", 0)
        time.sleep(0.2)
    with state_lock:
        period_ns = get_period_ns(config)
    cur_enable = _read_sysfs_str(f"{PWM_CHANNEL}/enable")
    cur_polarity = _read_sysfs_str(f"{PWM_CHANNEL}/polarity")
    if cur_enable == "1" and cur_polarity != PWM_POLARITY:
        write_sysfs(f"{PWM_CHANNEL}/enable", 0)
        cur_enable = "0"
    if cur_polarity != PWM_POLARITY:
        write_sysfs(f"{PWM_CHANNEL}/polarity", PWM_POLARITY)
    write_sysfs(f"{PWM_CHANNEL}/period", period_ns)
    # Inverted polarity: duty 0 means maximum fan speed.
    write_sysfs(f"{PWM_CHANNEL}/duty_cycle", 0)
    if cur_enable != "1":
        write_sysfs(f"{PWM_CHANNEL}/enable", 1)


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
        ratio = (temp - t_min) / (t_max - t_min)
        raw_pct = min_pct + ratio * (max_pct - min_pct)

    stepped_pct = round(raw_pct / step) * step
    stepped_pct = max(min_pct, min(max_pct, int(stepped_pct)))
    return stepped_pct, True


def pwm_loop():
    last_duty = -1
    last_period = -1
    fan_active = False

    while running:
        temp = read_cpu_temp()
        with state_lock:
            cfg = config.copy()

        period_ns = get_period_ns(cfg)
        pct, fan_active = compute_pwm_pct(temp, cfg, fan_active)
        remaining = startup_boost_until - time.monotonic()
        if remaining > 0:
            pct, fan_active = 100, True

        # Logical fan speed is inverted for the hardware duty.
        duty_ns = int(((100 - pct) / 100.0) * period_ns)

        if period_ns != last_period:
            write_sysfs(f"{PWM_CHANNEL}/enable", 0)
            write_sysfs(f"{PWM_CHANNEL}/period", period_ns)
            write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_ns)
            write_sysfs(f"{PWM_CHANNEL}/enable", 1)
            last_period = period_ns
            last_duty = duty_ns
        elif duty_ns != last_duty:
            write_sysfs(f"{PWM_CHANNEL}/duty_cycle", duty_ns)
            last_duty = duty_ns

        with state_lock:
            telemetry["cpu_temp"] = temp
            telemetry["pwm_pct"] = pct
            telemetry["duty_ns"] = duty_ns
            telemetry["period_ns"] = period_ns
            telemetry["fan_active"] = fan_active
            telemetry["mode"] = "MANUALE" if cfg.get("manual_override") else "AUTO"

        poll = max(0.5, float(cfg.get("poll_interval", 2.0)))
        remaining = startup_boost_until - time.monotonic()
        time.sleep(min(poll, remaining) if remaining > 0 else poll)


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
        if self.path == "/api/config":
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            try:
                new_cfg = json.loads(raw.decode("utf-8"))
                with state_lock:
                    for key in DEFAULT_CONFIG:
                        if key in new_cfg:
                            config[key] = new_cfg[key]
                    freq = int(config.get("pwm_frequency_hz", DEFAULT_FREQUENCY_HZ))
                    config["pwm_frequency_hz"] = max(5, min(100, round(freq / 5) * 5))
                    save_config()
                    updated = config.copy()
                self._send_json({"ok": True, "config": updated})
            except Exception as e:
                self._send_json({"ok": False, "error": str(e)}, 400)
        else:
            self._send_json({"error": "Not found"}, 404)


def cleanup(signum=None, frame=None):
    global running
    running = False
    # Inverted polarity: keep the fan at full speed on daemon shutdown.
    write_sysfs(f"{PWM_CHANNEL}/duty_cycle", 0)
    sys.exit(0)


def main():
    signal.signal(signal.SIGTERM, cleanup)
    signal.signal(signal.SIGINT, cleanup)

    subprocess.run(
        ["sudo", "/home/pi/printer_data/plugins/oc-tunneled-opi-pwm-fan/bin/pwm_prepare.sh"],
        check=False,
    )

    global startup_boost_until
    load_config()
    setup_pwm()
    with state_lock:
        startup_boost_until = time.monotonic() + max(100, min(3000, int(config.get("startup_boost_ms", 1000)))) / 1000.0

    t = threading.Thread(target=pwm_loop, daemon=True)
    t.start()

    server = ThreadingHTTPServer(("0.0.0.0", WEB_PORT), WebHandler)
    print(f"[INFO] Web UI attiva su http://0.0.0.0:{WEB_PORT}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
