*Updated 27 December 2026 for version 0.37.8*

**eManager** is a Home Assistant add-on that plans your home battery for the next 48 hours: when to charge it from the grid on the cheap rate, how far, and when the sun will do the job instead. It explains each decision in plain language and runs locally on your Home Assistant.

<img width="2360" height="2576" alt="eManager-1-now-dark" src="https://github.com/user-attachments/assets/d27feae4-330b-44b3-b9cb-332b8d6b0f9e" />


## What it does

- **Plan:** what the battery will do over 48 hours, step by step, with the cost of each step
- **Why:** the options it compared, and what a bad day would cost you
- **Reports:** cost, solar, house use and grid by day, week, month and year
- **Learning:** adjusts to your own usage and battery

<img width="2360" height="2576" alt="eManager-1-now-dark_1" src="https://github.com/user-attachments/assets/5b6ada1a-e8e2-41e4-9f65-6a3b3f866b64" />
<img width="2360" height="3158" alt="eManager-2-plan-dark" src="https://github.com/user-attachments/assets/a4cda84d-e7d8-4b1c-9482-5d905b328ec1" />
<img width="2360" height="2000" alt="eManager-4-reports-dark" src="https://github.com/user-attachments/assets/9fa571e3-d3c5-4ec6-a25a-f426bc351ba3" />


*Screenshots use example data.*

## You decide how much it may do

- **Monitor:** advice only. The inverter changes only if you tap Apply.
- **Trial:** shows what it would change, without changing anything
- **Control:** changes the inverter settings for you, with as few writes as possible, and logs every one

## What it works with

- **Inverters:** Solis, SolaX, Deye / Sunsynk, GivEnergy, Huawei SUN2000, Fox ESS, SolarEdge, Sigenergy. Tesla Powerwall is read only. For any other inverter you can pick the entities yourself.
- **Tariffs:** fixed periods, or Octopus Energy including Agile
- **Also:** Solcast, myenergi Eddi, EV chargers, and Panasonic heat pumps through HeishaMon (readings only)

I can only test on my own Solis system, so the other brands need testers.

## Will it save you money?

It depends on your tariff, the season and your inverter. It helps most with half-hourly prices, spare summer solar or an EV. On a simple day/night tariff in winter, the plan is close to a plain timer, so the extra saving is small.

## Install

You need Home Assistant OS or Supervised.

1. Go to Settings → Add-ons → Add-on Store → ⋮ → Repositories and add:
`https://github.com/Ic3m4n33/eManager-Home-Assistant`
2. Install eManager, start it and open it from the sidebar.
3. Connect your inverter, tariff and solar forecast in Devices.
4. Stay in Monitor until you are happy with the advice.

## Testers wanted

If you have an inverter other than Solis, please run Trial for a few days and post your log here. eManager may become a paid product later, but the first 10 to 15 people who test it and post their log keep the app and its updates free for life.

Bug reports and ideas are welcome in this thread.
