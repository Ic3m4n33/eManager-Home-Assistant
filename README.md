<img width="2360" height="2576" alt="eManager-1-now-dark" src="https://github.com/user-attachments/assets/8519a808-21db-45d3-8013-97c213e4f53f" />
*Updated 31 December 2026 for version 0.39.4*

**eManager** is a Home Assistant add-on that plans your home battery for the next 48 hours: when to charge it from the grid on the cheap rate, how far, and when the sun will do the job instead. It explains each decision in plain language and runs locally on your Home Assistant.



## What it does

- **Plan:** what the battery will do over 48 hours, step by step, with the cost of each step
- **Details:** the options it compared, and what a bad day would cost you
- **Reports:** cost, solar, house use and grid by day, week, month and year
- **Learning:** adjusts to your own usage and battery


<img width="2360" height="3158" alt="eManager-2-plan-dark" src="https://github.com/user-attachments/assets/a4cda84d-e7d8-4b1c-9482-5d905b328ec1" />
<img width="2360" height="2000" alt="eManager-4-reports-dark" src="https://github.com/user-attachments/assets/9fa571e3-d3c5-4ec6-a25a-f426bc351ba3" />


*Screenshots use example data.*

## You decide how much it may do

- **Monitor:** advice only. The inverter changes only if you tap Apply.
- **Trial:** shows what it would change, without changing anything
- **Control:** changes the inverter settings for you, with as few writes as possible, and logs every one

## What it works with

- **Inverters:** Solis, SolaX, Deye / Sunsynk, GivEnergy, Huawei SUN2000, Fox ESS, SolarEdge, Sigenergy, LuxPower / EG4, Growatt, Victron, Fronius, Tesla Powerwall (through Tesla Fleet, Teslemetry or Tessie), Enphase, AlphaESS, Anker SOLIX X1, EP Cube, Hanchu. Kostal and the Growatt, AlphaESS and Fox ESS clouds are read only. For any other inverter you can pick the entities yourself.
- **Tariffs:** fixed periods, or Octopus Energy including Agile
- **Also:** Solcast, myenergi Eddi, EV chargers, and heat pumps (Panasonic, Mitsubishi Ecodan, Vaillant, Daikin, Samsung, Viessmann, Bosch, NIBE, Grant, LG and others)

I can only test on my own Solis system, so the other brands need testers.

## Will it save you money?

It depends on your tariff, the season and your inverter. It helps most with half-hourly prices, spare summer solar or an EV. On a simple day/night tariff in winter, the plan is close to a plain timer, so the extra saving is small.

## Install

You need Home Assistant OS or Supervised.

[![Add this repository to my Home Assistant](https://my.home-assistant.io/badges/supervisor_add_addon_repository.svg)](https://my.home-assistant.io/redirect/supervisor_add_addon_repository/?repository_url=https%3A%2F%2Fgithub.com%2FIc3m4n33%2Femanager-home-assistant)

1. Click the button above, or go to Settings → Add-ons → Add-on Store → ⋮ → Repositories and add:
`https://github.com/Ic3m4n33/eManager-Home-Assistant`
2. Install eManager, start it and open it from the sidebar.
3. Connect your inverter, tariff and solar forecast in Devices.
4. Stay in Monitor until you are happy with the advice.

## Testers wanted

If you have an inverter other than Solis, please run Trial for a few days and post your log in the [forum thread](https://community.home-assistant.io/t/emanager-solar-ev-battery-heating/1039648). eManager may become a paid product later, but the first 10 to 15 people who test it and post their log keep the app and its updates free for life.

Bug reports and ideas are welcome in the [forum thread](https://community.home-assistant.io/t/emanager-solar-ev-battery-heating/1039648) too.

**Full documentation:** [`emanager/DOCS.md`](emanager/DOCS.md)

## License

Source-available – see [`LICENSE`](LICENSE). You may view, install, run and modify eManager for
**personal, non-commercial home use**. Redistribution and commercial use need the author's written
permission. Contributions back to this repository are welcome. No warranty; eManager offers advice, not
professional energy, financial or electrical advice.

Third-party: the 3D view bundles [three.js](https://threejs.org) (MIT License, © 2010-2024 three.js authors);
its licence is in `emanager/app/domplan/ha/web/vendor/LICENSE-three.txt`. The eManager licence does not apply to it.
