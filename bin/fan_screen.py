"""What the page of the fan on the printer's touchscreen shows and does (happyscreen.py is the way there)."""
import time
import urllib.request

from happypage import HappyPage

PAGE = "oc-tunneled-opi-pwm-fan"
KLIPPER = "oc_opi_fan OrangePi3W"       # klippy/opi-fan.cfg: here and on the Creator. The graphs follow it, also with the page closed
SPAN = 1800                             # s
GAMMAS = (0.5, 0.7, 1, 1.5, 2, 3)       # those of the web page


def slider(text, low, high, form, step=1.0):
    return "slider", text, {"min": low, "max": high, "format": form, "step": step}


# What belongs to the wiring (kind of fan, inverted signal, tachometer) is only in the web page
SETTINGS = {
    "manual_override": ("switch", "Manual speed", {}),
    "manual_pwm_pct": slider("Speed in manual", 0, 100, "%.0f%%"),
    "temp_min": slider("Starts at", 20, 90, "%.0f °C"),
    "temp_max": slider("Full speed at", 30, 100, "%.0f °C"),
    "min_pwm_pct": slider("Lowest speed", 0, 100, "%.0f%%"),
    "max_pwm_pct": slider("Highest speed", 10, 100, "%.0f%%"),
    "curve_gamma": slider("Curve: 0.5 strong, 1 straight, 3 quiet", 0.5, 3, "%.1f", 0.1),
    "hysteresis": slider("Stops this much below the start", 0, 15, "%.1f °C", 0.5),
    "pwm_step_pct": slider("Changes in steps of", 1, 50, "%.0f%%"),
    "startup_boost_ms": slider("Full speed when it starts, for", 100, 3000, "%.0f ms", 100),
}
PARTS = dict({
    "graph": ("graph", "Graph: temperature and speed", {"min": 0, "max": 100, "span": SPAN, "height": 90, "series": [
        {"name": "Temperature", "object": KLIPPER, "field": "temperature", "format": "%.1f °C", "colour": "heat"},
        {"name": "Speed", "object": KLIPPER, "field": "speed", "scale": 100, "format": "%.0f%%", "colour": "accent"}]}),
    "rpm": ("graph", "Graph: RPM", {"span": SPAN, "height": 60, "series": [
        {"name": "RPM", "object": KLIPPER, "field": "rpm", "format": "%.0f", "colour": "success"}]}),
}, **SETTINGS)


class Screen(HappyPage):
    """config(): the settings. status(): the telemetry. save(key, value). creator(): IP of the printer, or None"""

    def __init__(self, config, status, save, creator, version, path, log, stop, monitor, own, port):
        self.config, self.status, self.save = config, status, save
        self.creator, self.monitor, self.own, self.mode, self.mode_at = creator, monitor, own, b"on", -99.0
        super().__init__(PAGE, "oc-opi-fan-screen", "oc_opi_fan", version, path, creator, self.in_use, log, stop, port)

    def in_use(self):
        """The Moonraker that the touchscreen uses: the one here in tunneled mode, the printer's in SoC mode."""
        now = time.monotonic()
        if now - self.mode_at > 5:
            self.mode_at = now
            try:
                with urllib.request.urlopen(self.monitor + "/status", timeout=2) as r:
                    said = r.read(16).strip()
                    self.mode = said if said in (b"on", b"off") else self.mode
            except (OSError, ValueError):
                pass                    # the last one stays
        if self.mode == b"on":
            return self.own
        ip = self.creator()
        return "http://%s:7125" % ip if ip else ""

    def parts(self):
        return PARTS

    def first(self):
        return ["graph", "rpm", "manual_override", "manual_pwm_pct", "temp_min", "temp_max", "min_pwm_pct", "max_pwm_pct"]

    def values(self):
        c = self.config()
        return {key: bool(c[key]) if key == "manual_override" else c[key] for key in SETTINGS}

    def hidden(self):
        c = self.config()
        return ([] if c["manual_override"] else ["manual_pwm_pct"]) + ([] if c["tach_enabled"] else ["rpm"])

    def line(self):
        s = self.status()
        rpm = "" if s["rpm"] is None else ", %d RPM" % s["rpm"]
        text = "%s: %.1f °C, fan %d%%%s" % ("Manual" if s["mode"] == "MANUALE" else "Auto", s["cpu_temp"], s["pwm_pct"], rpm)
        if s["fan_stall"]:
            return "THE FAN IS STOPPED: %.1f °C, power %d%%, 0 RPM" % (s["cpu_temp"], s["pwm_pct"]), "danger"
        if s["mode"] == "ERRORE":
            return "Error in the control: full speed for safety", "danger"
        if s["cpu_temp"] >= float(self.config()["temp_max"]):
            return text + ". Hot!", "danger"
        return text, "warning" if s["mode"] == "MANUALE" else "success"

    def tap(self, ident, value):
        c = self.config()
        if ident == "curve_gamma":
            value = min(GAMMAS, key=lambda g: abs(g - value))
        elif ident != "manual_override":
            step = SETTINGS[ident][2]["step"]
            value = round(round(value / step) * step, 1)
            value = value if ident == "hysteresis" else int(value)
        new = dict(c, **{ident: value})
        if float(new["temp_min"]) + 1 > float(new["temp_max"]):
            raise ValueError("The start must be below the full speed")
        if int(new["min_pwm_pct"]) > int(new["max_pwm_pct"]):
            raise ValueError("The lowest speed is above the highest")
        self.save(ident, value)
