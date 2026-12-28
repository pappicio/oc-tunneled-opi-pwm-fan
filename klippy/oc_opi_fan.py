# Orange Pi temperature and fan, in one line of the temperature panel (Mainsail, Fluidd)
#
#   [oc_opi_fan OrangePi3W]
#   temp_path / rpm_path / pwm_path: optional, files with thousandths
#
# Klipper's temperature_sensor has no RPM: this one adds "rpm" and "speed" to the same status, and Mainsail shows them
# under the temperature. Read only: it never stops Klipper, whatever the files contain.
import os
import time

SOC_DATA = "/usr/data/opencreator/bridge/data"          # Creator 5: values sent by the SBC
SBC_DATA = "~/printer_data/bridge/data"
SBC_TEMP = "/sys/class/thermal/thermal_zone0/temp"
PERIOD = 1.0
MAX_AGE = 300.0     # older values are not shown: the SBC or the fan plugin is off


def read_value(path):
    """Thousandths in the file -> value, None if missing, wrong or old."""
    try:
        if not path.startswith("/sys/") and time.time() - os.path.getmtime(path) > MAX_AGE:
            return None
        with open(path) as f:
            value = float(f.read(64)) / 1000.0
        return value if -1e6 < value < 1e6 else None
    except (OSError, ValueError):
        return None


class OpiFan:
    def __init__(self, config):
        self.printer = config.get_printer()
        self.reactor = self.printer.get_reactor()
        self.name = config.get_name().split()[-1]
        on_soc = os.path.isdir("/usr/data/opencreator")
        data = SOC_DATA if on_soc else os.path.expanduser(SBC_DATA)
        self.temp_path = config.get("temp_path", os.path.join(data, "sbc_temp") if on_soc else SBC_TEMP)
        self.rpm_path = config.get("rpm_path", os.path.join(data, "sbc_fan_rpm"))
        self.pwm_path = config.get("pwm_path", os.path.join(data, "sbc_fan_pwm"))
        self.temp = 0.0
        self.rpm = self.speed = None
        self.measured_min = 99999999.0
        self.measured_max = 0.0
        # shown as a normal temperature_sensor, so every interface finds it
        full_name = "temperature_sensor " + self.name
        self.printer.add_object(full_name, self)
        self.printer.load_object(config, "heaters").available_sensors.append(full_name)
        if self.printer.get_start_args().get("debugoutput") is None:
            self.timer = self.reactor.register_timer(self._update)
            self.printer.register_event_handler("klippy:connect", self._connect)

    def _connect(self):
        self.reactor.update_timer(self.timer, self.reactor.NOW)

    def _update(self, eventtime):
        temp = read_value(self.temp_path)
        self.temp = temp or 0.0
        if temp:
            self.measured_min = min(self.measured_min, temp)
            self.measured_max = max(self.measured_max, temp)
        self.rpm = read_value(self.rpm_path)
        pwm = read_value(self.pwm_path)
        self.speed = None if pwm is None else max(0.0, min(1.0, pwm / 100.0))
        return eventtime + PERIOD

    def get_temp(self, eventtime):
        return self.temp, 0.0

    def stats(self, eventtime):
        return False, "%s: temp=%.1f fan_rpm=%d" % (self.name, self.temp, self.rpm or 0)

    def is_adc_faulty(self):
        return False

    def get_status(self, eventtime):
        return {
            "temperature": round(self.temp, 2),
            "measured_min_temp": round(self.measured_min, 2),
            "measured_max_temp": round(self.measured_max, 2),
            "rpm": self.rpm,
            "speed": self.speed,
        }


def load_config_prefix(config):
    return OpiFan(config)
