# eManager – home energy advisor for Home Assistant

eManager plans your home battery for the next 48 hours: when to charge it from the grid on the cheap rate, how
far, and when the sun will do the job instead. It explains every decision in plain language and shows what it
saves. It runs locally as a Home Assistant add-on – nothing leaves your home.

**PL:** eManager planuje baterię domową na 48 godzin: kiedy i do ilu ładować z sieci w taniej taryfie, a kiedy
zrobi to słońce. Każdą decyzję tłumaczy prostymi słowami i pokazuje, ile oszczędza. Działa lokalnie jako dodatek
Home Assistant – żadne dane nie opuszczają domu.

[![Add this repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FIc3m4n33%2Femanager-home-assistant)

![eManager – Energy now: a 3D model of the house with live power flows](docs/energy-now.png)

<p align="center"><img src="docs/energy-flows.gif" width="720" alt="Animated power flows at night: the grid charges the battery on the cheap rate"></p>

<sub>Screenshots use example data.</sub>

## Features
- 48-hour battery plan with an exact optimiser (30-minute slots, inverter limits, clipping, efficiency)
- Tested against many realistic futures (solar forecast range, usage range) – safe on a "bad day"
- Learns your home: usage by time of day, weekends and bank holidays, battery capacity and efficiency
- Monitor / Trial / Control modes – it never touches the inverter unless you allow it
- Devices are recognised by their Home Assistant integration and stable entity keys – it works in any Home Assistant language and with renamed entities
- Fewest possible inverter writes (protects the inverter's EEPROM); every change is logged
- Inverters (read, advise and control): Solis and SolaX (ESPHome, Solax Modbus, Solis Modbus), Deye / Sunsynk
  (Solarman or the Sunsynk add-on) and other inverters on Solarman, GivEnergy (GivTCP), Huawei SUN2000, Fox ESS,
  SolarEdge and Sigenergy; Tesla Powerwall (read and advise); any other inverter by picking its entities
- Adding the inverter: pick the integration, then the inverter – or type its name – then the readings
- EV chargers: any OCPP charger (read and control); myenergi Zappi, Ohme, Wallbox, Easee, Hypervolt, Pod Point,
  Tesla Wall Connector and Zaptec cloud (read and advise)
- Tariffs: fixed-period or **Octopus Energy including Agile** (real half-hourly prices from the Octopus integration)
- Other devices: Solcast, weather, heating oil; myenergi Eddi hot water (smart solar diversion in Control mode)
- Currencies: £ / € / zł / $
- Polish and English, light and dark theme

## What to expect

How much eManager saves depends on your **tariff**, **season** and **inverter**, not on the app alone. With a
half-hourly / agile tariff, surplus summer solar, or an EV to schedule, it has real decisions to make and saves
the most. On a simple **two-rate tariff** (a day rate plus a cheap night window, e.g. Economy 7) in winter, the
best plan is close to a plain timer, so the *extra* saving over a timer is small — with only two prices there is
little to optimise. A battery that stays high in the evening is cheap-rate and solar energy stored for the next
day, not waste. eManager is a planner and advisor; it cannot beat the limits of your tariff, the weather or your
inverter. See **What to expect** in the [documentation](emanager/DOCS.md).

## Install
1. Click the **Add repository** button above – or in Home Assistant go to **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and paste this repository's URL.
2. Install **eManager** and start it; open it from the sidebar.
3. On the **Devices** tab connect your inverter and battery, weather and solar forecast, and set your tariff.
   eManager detects most entities by itself.
4. Start in **Monitor** mode (advice only). Switch to Trial or Control when you're happy with the advice.

**Full documentation:** [`emanager/DOCS.md`](emanager/DOCS.md) – also shown on the add-on's **Documentation** tab in Home Assistant.

## Requirements
- Home Assistant OS or Supervised (add-ons), aarch64 or amd64
- A battery inverter visible in Home Assistant (battery %, solar power, house load as a minimum)
- Optional: Solcast PV Forecast, a weather integration, the Workday integration

## License

Source-available – see [`LICENSE`](LICENSE). You may view, install, run and modify eManager for
**personal, non-commercial home use**. Redistribution and commercial use need the author's written
permission. Contributions back to this repository are welcome. No warranty; eManager offers advice, not
professional energy, financial or electrical advice.

Third-party: the 3D view bundles [three.js](https://threejs.org) (MIT License, © 2010-2024 three.js authors);
its licence is in `emanager/app/domplan/ha/web/vendor/LICENSE-three.txt`. The eManager licence does not apply to it.
