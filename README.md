# Orange Pi PWM Fan Controller (oc-tunneled-opi-pwm-fan)

<img src="https://repository-images.githubusercontent.com/1497268215/dc233321-1c2d-4a16-ac6c-bdec8441361d" alt="Web page of the fan controller" width="700">

OpenCreator plugin for **tunneled mode**: it cools the SBC that runs Klipper with a PWM fan that follows the CPU temperature, with a web page on **port 8099**:

`http://<SBC IP>:8099/`

> **Disclaimer**
>
> This plugin is provided "as is", without warranty of any kind, express or implied. Whoever installs or uses it does so entirely at
> their own risk and under their own full responsibility. To the maximum extent permitted by law, the author accepts no
> liability of any kind for any damage, loss or injury, direct or indirect, to the printer, to prints, to property, to data or
> to people, arising from installing it, using it or not being able to use it. By installing it you accept these terms.

- **4-wire fan with tachometer: recommended**, for example a **Noctua 5V PWM**. 25 kHz, silent, real RPM and an alarm if the fan stops.
- **2-wire fan through a MOSFET**: works too, at 20 Hz. No RPM and no alarm.

Made and tested on the **Orange Pi Zero 3W**. The wiring below is the same for any board; for a Raspberry Pi or others read [Other boards](#other-boards) first.

## Features

- Automatic curve: start and full speed temperature, minimum and maximum power, hysteresis, smooth or straight curve
- Manual speed for tests, full speed boost at start
- Temperature, power and RPM chart
- **Fan stopped** alarm: power on but 0 RPM for 5 seconds
- If the control loop fails, the fan goes to 100%
- RPM in Klipper and Mainsail, both on the SBC and on the Creator

## Wiring

**Turn the board off and unplug it first.** Check the pin numbers on the pinout of your own board: the position of the pins changes from board to board.

![Wiring of a 4-wire and of a 2-wire fan](docs/wiring.svg)

### 4 wires (recommended)

| Fan wire (Noctua colours) | Goes to |
|---|---|
| 1 black, GND | GND |
| 2 yellow, power | **5V**, for a 5V fan |
| 3 green, tachometer | a free GPIO |
| 4 blue, PWM | a GPIO with **hardware PWM** |

- No resistors needed: a 3.3V signal is enough for the PWM wire, and the pull-up of the tachometer is the one inside the board.
- Never bring 5V to a GPIO, and never 12V to the blue wire: it damages the fan.
- 12V fan: power it from a 12V supply and connect the GND of that supply to the GND of the board.
- Other brands can use other colours: follow the position in the connector.

### 2 wires, through a MOSFET

A GPIO cannot power a motor: it only switches the MOSFET.

- **Logic level** N-channel MOSFET (for example IRLZ44N or AO3400): source to GND, drain to the black wire of the fan
- 220 ohm between GPIO and gate, 10 kohm between gate and GND (fan off while the board starts)
- Diode across the fan (for example 1N5819), with the stripe on the + side
- In the web page choose `2 fili via MOSFET - 20 Hz` and turn the tachometer (`Contagiri`) off

The web page is in Italian.

## Install

On the SBC:

```sh
oc-plugin install https://github.com/pappicio/oc-tunneled-opi-pwm-fan
```

On the Orange Pi Zero 3W the defaults are already right:

| | |
|---|---|
| PWM | GPIO7, `pwmchip0/pwm0` |
| Tachometer | PB5, `gpiochip0` line 37 |

Your settings are in `~/printer_data/config/opi-pwm-fan.json`; the `config.json` of the repository only holds the defaults.

## Other boards

The plugin always uses **`/sys/class/pwm/pwmchip0/pwm0`**, and the tachometer line can be changed in the page. So another board works if:

1. its hardware PWM is on and appears as `pwmchip0`, channel 0;
2. your user can write there;
3. you set the GPIO line of the tachometer.

Check, before and after connecting the fan:

```sh
ls -l /sys/class/pwm/                    # pwmchip0 must be there
gpiodetect; gpioinfo | less              # chips and lines, for the tachometer
```

On Orange Pi, Radxa and similar boards the PWM is usually turned on with an overlay (`armbian-config`, `orangepi-config`, `rsetup`).

### Raspberry Pi (up to the 4, not tested)

1. Add this to `/boot/firmware/config.txt` (`/boot/config.txt` on older systems) and reboot. It puts PWM channel 0 on GPIO18, physical pin 12:

   ```
   dtoverlay=pwm,pin=18,func=2
   ```

   The analog audio output uses the same PWM: do not use both.
2. Blue wire to GPIO18 (pin 12), green to a free GPIO, for example GPIO24 (pin 18), power to 5V (pin 4), black to GND (pin 6).
3. In the page set the tachometer line to `24`, the GPIO number.

The Raspberry Pi 5 numbers its PWM channels in another way and already has its own fan connector: use that one.

If you make it work on another board, open an issue with the model and the pins.

## If it does not work

- **Fan always at full speed**: the PWM signal does not arrive. Check the blue wire, and that `pwm0` exists in `/sys/class/pwm/pwmchip0/`.
- **0 RPM but it spins**: wrong tachometer line, or `gpiomon` missing (`sudo apt install gpiod`).
- **Wrong RPM**: check the pulses per turn, 2 for almost all fans.

## Data for Klipper (bridge SBC <-> Creator)

Every second the plugin writes what has changed on the bridge (needs api-server 1.17.0+ and oc-tunneled-mode-monitor 2.4.0+):

| Key | Value (thousandths) |
|---|---|
| `sbc_fan_rpm` | RPM x 1000 |
| `sbc_fan_pwm` | PWM % x 1000 |
| `sbc_fan_stall` | 1000 = stopped, 0 = ok |

On the SBC in `~/printer_data/bridge/data/`, on the Creator in `/usr/data/opencreator/bridge/data/`, at the Creator IP already found by the mode monitor.

To turn the sending off: `"bridge_enabled": false` in `opi-pwm-fan.json`.

### In Klipper and Mainsail

One line in the temperature panel, on the SBC (tunneled) and on the Creator (SoC):

```
OrangePi3W     45 %     45.2 C
                        1019 RPM
```

It comes from a small Klipper module, `klippy/oc_opi_fan.py`, with the section `[oc_opi_fan OrangePi3W]`. The RPM turn red if the fan is stopped while it should run. When the values are older than 5 minutes (SBC or fan plugin off) the RPM disappear, and on the Creator the temperature is 0.

You do not have to write anything: `oc-plugin` links module and section at every Klipper start, and takes both away with the plugin.

- **SBC**: they are part of this plugin.
- **Creator**: the API Server has the sensor, from version 1.28.1. Nothing of this plugin is installed there. The small plugin `oc-opi-fan-sensor` of the versions before 1.9.0 still works, and can be removed: `oc-plugin remove oc-opi-fan-sensor`.

Versions before 1.7.0 showed the RPM as degrees, with `[temperature_sensor OrangePi3W_mcu]` and `[temperature_sensor OrangePi3W_fan_rpm]` in `my-printer.cfg`. The update removes those two sections on the SBC, after a backup `my-printer.cfg.bak.opi-fan-<date>`. Klipper restarts only if no print is running.

## On the touchscreen

With [HappyScreen](https://opencreatorcfw.github.io/happyscreen/) 0.8.0 or newer the printer's touchscreen can have an **SBC fan** page.
Turn on **Aggiungi a HappyScreen** in the web page and tick what you want there; it is saved at once. It is off until you want it. On
the screen: **Settings**, **HappyPlugins**, or hold a widget on the home screen and add **SBC fan**.

- Graphs of temperature, speed and RPM of the last 30 minutes (they start when the screen starts), and sliders for the settings of
  the curve and the manual speed. What belongs to the wiring (kind of fan, inverted signal, tachometer) is only in the web page.
- It works in tunneled and in SoC mode. The graphs come from the sensor in Klipper; the settings go through Moonraker, never through
  Klipper. The API Server of the printer (1.26.1 or newer) puts the page there and takes it away.

## Sources

Fan signals: [Noctua microcontroller guide](https://noctua.at/en/support/faqs/microcontroller-guide-pwm-setup-and-rpm-monitoring) and [Noctua PWM specifications](https://noctua.at/pub/media/wysiwyg/Noctua_PWM_specifications_white_paper.pdf). Raspberry Pi: [overlay documentation](https://github.com/raspberrypi/firmware/blob/master/boot/overlays/README).

Wire at your own risk: no responsibility is taken for damage to boards or fans.

## What it installs or checks

The OpenCreator plugins work together, so installing or updating any of them checks that these are present on both
machines, and installs the missing ones:

| Machine | Plugin | What it is for |
|---|---|---|
| Creator 5 (SoC) | [api-server](https://github.com/pappicio/api-server) | dashboard of the Creator, SoC / tunneled switch, sync with the SBC |
| SBC | [oc-plugin manager for SBC](https://github.com/pappicio/oc-plugin-manager-for-SBC-) | `oc-plugin` on the SBC: installs and starts its plugins |
| SBC | [oc-tunneled-mode-monitor](https://github.com/pappicio/oc-tunneled-mode-monitor) | dashboard of the SBC, SoC / tunneled switch, sync with the Creator |

The two machines find each other with OpenCreator's own link ([oc-plugin link](https://opencreatorcfw.github.io/cfw/rpi-klipper/link/)): mDNS is not needed any more. The plugins opencreator-mdns and oc-tunneled-mdns are removed when all the plugins on both machines are up to date.

For itself, this plugin also installs or checks:

- `gpiod`, if missing, and a sudo rule for the PWM
- the Klipper sensor `OrangePi3W`, on the SBC; on the Creator it comes with the API Server, 1.28.1 or later

- **At install** it asks the IP address of the Creator (suggested when the two are linked), user `[opencreator]`,
  SSH port `[22]` and password.
- What is already there is updated only when its repository has a newer version; its settings stay. The password goes to `ssh` only and is not stored.
- **An update** asks for the other machine only if something is missing there or too old.
- If the other machine is off or the password is wrong, this plugin is installed all the same.
- During a print nothing of this is installed. To run the check later, from the plugin folder: `sh scripts/oc-peer.sh`
- **Uninstalling** removes only this plugin, never the ones in the table.
