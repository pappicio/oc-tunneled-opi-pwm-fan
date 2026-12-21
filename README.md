# Orange Pi PWM Fan Controller (oc-tunneled-opi-pwm-fan)

Ventola PWM 4 fili (25 kHz, es. Noctua) o 2 fili via MOSFET (20 Hz) sull'Orange Pi Zero 3W, con contagiri e pagina web su porta 8099.

- PWM: `pwmchip0/pwm0` (GPIO7), polarita' invertibile da pagina
- Contagiri: filo verde su PB5 = `gpiochip0` linea 37, pull-up interno, 2 impulsi/giro (serve `gpiod`)
- Allarme "VENTOLA FERMA" se PWM > 0 e 0 RPM per 5 s
- Impostazioni utente in `~/printer_data/config/opi-pwm-fan.json` (il `config.json` del repo sono solo i default)

## Dati per Klipper (bridge SBC <-> Creator)

Ogni ciclo il plugin scrive sulla bacheca del bridge (richiede api-server >= 1.17.0 e oc-tunneled-mode-monitor >= 2.4.0):

| chiave | valore (millesimi) |
|---|---|
| `sbc_fan_rpm` | RPM x 1000 |
| `sbc_fan_pwm` | PWM % x 1000 |
| `sbc_fan_stall` | 1000 = ferma, 0 = ok |

In locale sull'SBC (`~/printer_data/bridge/data/`) e sulla Creator (`/usr/data/opencreator/bridge/data/`), usando l'IP della Creator gia' risolto dal mode monitor.

Klipper **tunneled** (SBC, `my-printer.cfg`):

```
[temperature_sensor OrangePi3W_fan_rpm]
sensor_type: temperature_host
sensor_path: /home/pi/printer_data/bridge/data/sbc_fan_rpm
```

Klipper **SoC** (Creator, `my-printer.cfg`):

```
[temperature_sensor OrangePi3W_fan_rpm]
sensor_type: temperature_host
sensor_path: /usr/data/opencreator/bridge/data/sbc_fan_rpm
```

Mainsail lo mostra come "°C": il numero sono gli RPM. Il file deve esistere prima che Klipper parta: viene creato al primo invio e resta (la bacheca non e' in /tmp).
Per disattivare l'invio: `"bridge_enabled": false` in `opi-pwm-fan.json`.
