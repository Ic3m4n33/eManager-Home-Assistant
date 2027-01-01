# eManager – user guide

eManager is a home energy **advisor** for Home Assistant. It reads your inverter, battery, solar forecast,
tariff and other devices, plans the next 48 hours and explains its decisions. In **Monitor** and **Trial** it only
reads and publishes its own `sensor.emanager_*` sensors. It changes the inverter, battery, Eddi, charger or heat pump
only in **Control**, and only the devices you switch on there.

This guide shows **what** each part does, **where** to find it, and **how** to set it up. The app's labels are
written as *English / Polish*.

---

## Contents

Start here: **What to expect — will it save you money?** (just below)

1. Install and update
2. First run: the setup guide
3. The tabs
4. Devices: what to connect, and where
5. Power signs: charging, discharging, import, export
5a. How eManager knows what the battery is doing, and the battery watchdog
6. Solar forecast: with an API key or without
7. Tariff and currency
8. What the numbers mean
8a. The options compared, and choosing one yourself
8b. Your intentions: away, battery by a time, dishwasher
9. Why the numbers can differ from other apps
10. Sensors for your dashboards and automations
10a. Phone notifications
11. Troubleshooting
12. Safety and privacy

---

## What to expect — will it save you money?

eManager's job is to buy electricity when it is cheapest and lean on your own solar when it is free, then
carry that energy through the expensive part of the day. **How much that saves depends on three things that are
outside the app** — your tariff, your season and your inverter:

- **Your tariff decides how much there is to optimise.** On a tariff with many prices through the day
  (half-hourly / "agile" style) eManager has real decisions to make and can save a lot. On a simple **two-rate
  tariff** — a day rate plus a cheap night window, such as Economy 7 — there is exactly one good move: fill the
  battery in the cheap window and use it through the day. So eManager's plan comes out close to a plain timer,
  and the *extra* saving over a timer is small. That is not the app failing; with only two prices there is
  little to optimise.
- **The season decides how much solar there is to place.** In spring and summer, when the panels make more than
  the house uses, eManager leaves room in the battery so the sun fills it for free instead of exporting it
  cheaply — real money. In a dark winter there is almost no surplus solar, so this lever does nothing and the
  battery simply fills on the cheap rate.
- **Your inverter decides how fast the battery can help.** The battery can only cover the house as fast as the
  inverter's AC power limit allows. When the house draws more than that, the rest comes from the grid *even with
  a full battery*. eManager cannot change this — it is hardware. A bigger inverter is what unlocks those evening
  peaks, not the app.

**So, honestly:** on a fixed two-rate tariff in winter, eManager works out to about the same as setting the
cheap window by hand — the savings over a timer are small, because there is little to squeeze. It earns its keep
when you have **surplus solar** (spring–summer), a **tariff with more than two prices**, or an **EV** to
schedule. eManager is a planner and advisor; it cannot beat the limits of your tariff, the weather or your
inverter.

**A full battery in the evening is not waste.** If the battery is still high at night, that is cheap-rate and
solar energy stored and ready — it carries over, and you buy less the next day. A battery sitting high in winter
usually means your home did not need all of it, not that eManager ignored it.

---

## 1. Install and update

eManager is a local add-on.

1. Upload `emanager_addon.zip` to your config folder, for example by dragging it in **Studio Code Server**.
2. In the editor's terminal (**☰ → Terminal → New Terminal**), unpack it:
   ```
   cd /addons && (unzip -o /config/emanager_addon.zip || python3 -m zipfile -e /config/emanager_addon.zip .) && rm -f /config/emanager_addon.zip
   ```
3. Go to **Settings → Add-ons → Add-on Store → ⋮ → Check for updates**, then **Local add-ons → eManager**.
   Click **Install** (or **Update**), then **Start**, and turn on **Show in sidebar**.

Your settings, history and what eManager has learned are kept across updates.

---


### Backup and restore

**Settings → App → Backup.** *Download backup* saves everything eManager knows — your history, the learned patterns,
the change log, reports, devices and tariff — as one file. *Restore from file* loads it back on any install.
Use it to move to the GitHub-installed version without losing your history: download a backup on the old install,
restore it on the new one. The file never contains your Home Assistant token or address.

## 2. First run: the setup guide

A new eManager opens with **Welcome to eManager / Witaj w eManager**. Press **Get started / Zaczynamy**. You don't
need to know what an entity is, and nothing changes in your inverter.

| Step | What happens |
|---|---|
| 1. What was found | eManager lists the battery, solar, home, grid and weather readings it found, with live values |
| 2. The check | it compares solar and grid with home and battery. If they don't add up, it looks for the right sensor, tells you what it changed and offers **Undo**. One question (does the inverter's app show the same?), an optional kettle test, and two numbers it can't read: battery capacity (kWh) and panel size (kWp) |
| 3. Tariff | cheaper at night, one price, half-hourly (Octopus) or something else, with the prices from your bill |
| 4. Weather and other equipment | the weather source, the solar forecast if you have one, and other devices it recognised |
| 5. First plan | the result of the checks and your first plan |

It needs a home with a battery. To run it again, use **Devices → Run the setup guide / Uruchom kreator**; your
existing settings stay.

**What the labels mean.** *Checked / Sprawdzone*: there is evidence the sensor is right. *Reading works / Odczyt
działa*: the value looks fine, and proof will come once power flows through it (panels can't be proven at night).
*Needs attention / Wymaga uwagi*: something is missing or doesn't match. Checking continues in the background.

You never need to edit `configuration.yaml`, and nothing has to be typed into the add-on's Configuration tab.

---

## 3. The tabs

The tab bar has five tabs: **Now, Plan, Reports, Details, Learning**. Everything else is in
**Settings** (the gear icon at the top), in five tabs: **Mode · Devices · Notifications · Diagnostics · App**.

| Tab | What you see |
|---|---|
| **Now / Teraz** | **one battery card**: what the battery should do now, **Tonight / Dziś w nocy** (why this much, charging hours, battery % at the start, kWh from the grid, sun tomorrow and the battery level it should reach) and the inverter settings check (a change needed appears right under the headline); **Energy now / Energia teraz** – a live 3D model of your home (drag to turn it; panels, windows, battery level and energy flows follow live readings, and the sky, clouds, rain, snow and fog follow your weather entity; devices without 3D support show a 2D diagram); the **next 24 hours** as one bar per hour (battery level), with totals for solar, house use, grid and cost; **Electricity cost today / Koszt prądu dziś**; water heating and oil |
| **Plan** | **48-hour totals** (cost without the standing charge and with export earnings taken off, grid, solar, house use, each with its likely range where there is one), then **the plan in short steps** grouped by day: when, what happens, battery %, kWh from and to the grid, cost. Below, **hour by hour**: one chart with a price strip, the battery level coloured by what is happening, solar and use; tap or hover for the numbers. The half-hour table is folded underneath |
| **Settings → Mode / Tryb pracy** | Monitor, Trial or Control, the **risk attitude**, what eManager may control, and – under **More options** – how often it recalculates, and exactly what it may do in Home Assistant. The Trial log is in **Diagnostics → Change log** |
| **Settings → Notifications / Powiadomienia** | which phones get messages, which kinds, how often and at what time, a test, and a button that sends the evening message again. Choices are saved at once |
| **Settings → Diagnostics / Diagnostyka** | **Status**: a list of checks with a coloured dot and a button to fix each problem; **Change log**; **History** (every calculation, the log, and **Clear errors and check again / Wyczyść błędy i sprawdź ponownie**). The technical view (inverter now, entities) is folded at the bottom of Status |
| **Settings → App / Aplikacja** | language (screens on this device, and notifications), **currency** (GBP, EUR, PLN, USD — all amounts and the price symbol follow it), theme, version, backup, and **Download your data**: everything as JSON (your Home Assistant token is never included), history by day and half-hours as CSV |
| **Reports / Raporty** | history by day / week / month / year in one chart (solar, house use, grid import and export, battery % and cost; tap the legend to show or hide each line, hover or touch the chart to see the values), with ‹ › arrows to go back to any earlier day, week, month or year (tap a day for its figures, tap a month in the year view to open it; in the year view the bars are whole months, with the cost written above each one; the day view shows solar, house use and battery % half-hour by half-hour for the last 62 days). Costs include your standing charge, so they match your bill; the month view also shows a forecast for the whole month and a comparison with last month; battery (measured capacity, health, cycles); solar panels (best days compared with your best days on record, so dirt or shade shows up; tap a day for its figures); heat: what 1 kWh of heat costs from oil, an immersion and a heat pump |
| **Settings → Devices / Urządzenia** | every connected device, plus **Found in your home / Znalezione w Twoim domu** (devices eManager recognised, added with one tap), and your home and tariff (battery, panels, prices, fuse) |
| **Details / Szczegóły** | three short answers: **tonight** (how far the battery charges and why), **what it gives you** (how much cheaper it is than leaving the inverter as it is) and **if the forecast is wrong** (how much more a bad day costs). Then **the ways compared** in one table: battery % by morning, average cost and the cost on a bad day; each row opens *How to set this*. Folded underneath: the weather variants checked and a glossary |
| **Learning / Nauka** | **How much eManager saves** against what really happened; **forecast vs reality** for solar and house use, day by day; **your electricity use**: today so far against a typical day of the same kind (workday or weekend/bank holiday), hour by hour, workday vs day-off average, busiest hour; folded **technical details**: corrections, how accurate each solar forecast is, self-tuning |

Change the language in **Settings → App**. Notifications use the language chosen last, on any device. The log follows the language too.

---

## 4. Devices: what to connect, and where

### Inverter and battery / *Falownik i bateria* (required)

| Field | Sensor type | Unit | Notes |
|---|---|---|---|
| Battery level / *Poziom baterii* | battery state of charge | % | required |
| Solar power / *Moc paneli* | current PV production | W or kW | required |
| House load / *Zużycie domu* | current house consumption | W or kW | required |
| Battery power / *Moc baterii* | battery charge/discharge power | W or kW | optional; for the energy diagram. **Any sign** (see section 5) |
| Grid power / *Moc sieci* | grid import/export power | W or kW | optional; for the energy diagram. **Any sign** (see section 5) |
| TOU charge current, window times, modes | inverter settings | A, h, min | optional; lets eManager say which settings would change, and set them when you press **Apply** (needs `number.*` entities) |

**Battery current / *Prąd baterii*** (A) and **Battery health – SoH / *Zdrowie baterii*** (%) are optional: the
current shows on the battery tile on **Now** (e.g. *52 A · charging*), the SoH reported by the inverter/BMS in
**Reports → Battery** and in **Diagnostics** (a warning below 80%).

**Battery condition and inverter thresholds** (optional, pick them in Devices → Inverter and battery): **battery temperature** (shown on the **Battery** tile on **Now**;
Diagnostics notes cold and warns below 0 °C or above 45 °C), **battery voltage** (Diagnostics checks the battery
power sensor against voltage × current), **second battery temperature** (if you have two batteries: both temperatures
are on the Battery tile, and Diagnostics looks at the one that is too cold or too hot), and the **minimum level** and **force-charge level** set in the inverter.
When the inverter's minimum level is connected, the plan uses it instead of the value typed in the settings.

**BMS current limits** and **solar inputs PV1 / PV2** (optional): when the BMS
allows less than the inverter (cold battery), the plan charges with the lower limit; Diagnostics shows which one is
limiting right now, and whether a solar input sits at the inverter's 11 A per-input limit.

**Power limits (optional).** *Max battery charge / discharge power*, *Most the inverter delivers*, *Most it charges from the grid* and *Grid export
limit* (W) tell the plan what your system can do. Empty = Solis RHI-3K values (3124 W; AC output 3000 W). They do
not change the inverter – its own charge/discharge currents are set in amps, see *How fast the battery charges and discharges* below.

**How fast the battery charges and discharges.** The card with this name in *Settings → Devices* sets how hard the inverter charges and
discharges the battery. Enter a value, press **Set on the inverter** and confirm. eManager reads the value back and lists
the change on the Changes tab as *set by hand*. It is an upper limit – the inverter or the battery may give less.

| Inverter | What you can set | Good to know |
|---|---|---|
| **Solis, SolaX** | TOU charge and discharge current, max discharge current (A) | only currents whose entity is connected |
| **Deye (Solarman)** | grid charge, max charge and max discharge current (A) | range shared by many models; other Solarman inverters show what their profile has |
| **Sunsynk add-on** | grid charge, max charge and max discharge current (A) | range shared by many models |
| **Huawei Solar** | grid charge (if available), max charge and max discharge power (W) | needs write access in the integration's options |
| **GivEnergy (GivTCP)** | charge and discharge rate (W) | GivTCP rounds to a percentage of battery capacity, so the value read back differs a little |
| **Fox ESS** | max charge and max discharge current (A) | range shared by many models |
| **SolarEdge** | storage charge and discharge limit (W) | only while the battery is in *Remote Control* |
| **Sigenergy** | ESS max charging and discharging limit (kW) | enable the two entities in Home Assistant first |
| **Tesla Powerwall** | – | the local integration can't change it |
| **LuxPower / EG4, Growatt, Victron, Fronius, Tesla cloud, Enphase, AlphaESS, Anker, EP Cube, Hanchu** | – | change it in the inverter's app; enter here only what the inverter can do |

**What you will really get.** A higher current changes nothing if something else limits more. The card takes the lowest of
three limits – the value set in the inverter, what the battery accepts now (its BMS, if connected) and the inverter's AC
power – and says which one it is. It updates while you type. Enter your inverter's power under *What your inverter can do*
on the same card: the most it **delivers to the house** and the most it **charges the battery from the grid**, which is
often a little less (for example 3300 W out and 3050 W in; look at the battery charge power at night). Leave the second one
empty to use the same value. Until you enter the output, 3000 W is used and the card says so. These two fields only
affect the calculations, not the inverter.

Where the range is shared by many models there is no **Fastest** button, and eManager warns you before you raise a value:
check your battery's and inverter's data sheet first. The plan uses the new values: the grid limit slows charging from the
grid only, the other limits slow all charging or discharging. In Control mode on Solis and SolaX, eManager can set the
charge current to 0 A on nights when no grid charge is needed, and then goes back to your value.

**Battery wear (optional).** Fill in *Battery price (£)* and *Battery cycles* and the plan counts the wear of every
kWh that goes in and out of the battery, so it never cycles the battery for less than the wear costs. Leave them
empty and eManager uses an estimate for a typical LiFePO4 battery, about 1p for every kWh in or out. Enter 0 as the price for no wear cost. If your battery will more likely age with time than with cycles (typical at under one cycle a
day), enter a higher cycle count, e.g. 10000.

**Battery efficiency is measured for you.** From charges and discharges of at least 25 % points eManager works out
the energy needed to add 1% and the energy you get back from 1%; their ratio is the battery's round-trip efficiency
(Reports → Battery). The plan uses it, together with an assumed 5% inverter conversion loss, instead of a fixed guess.

**Battery capacity is detected for you.** eManager reads it from the integration if it is published (kWh, or Ah ×
battery voltage). Otherwise it measures it: once *Battery power* is connected, it compares the energy that went in
or out with how much the battery % changed, over charges or discharges of at least 25 points. It takes the
median of several such events. The card then shows *Detected from measurements: about 9.6 kWh (from 4
charges/discharges)* with a **Use** button. The measured figure includes battery losses, so it can be a few
percent above the nameplate. That is the right figure for planning.

**Example for Solis (your entity names may differ):**

| eManager field | Solis entity |
|---|---|
| Battery power | *Aktualna Mocy Kierunek Baterii* (signed: minus = charging) |
| Grid power | *Sygnowana Moc Licznika* (signed: minus = import) |

Avoid the unsigned versions (*Aktualna Moc Baterii*, *Aktualna Moc Pobierana z Sieci*) where possible. eManager
can work with them, but a signed sensor gives the direction directly.

**Minimum battery level / *Minimalny poziom baterii*** (default 20%): set it to the same value as the inverter's
over-discharge SoC. Below it the battery doesn't power the house, so the plan never counts on that energy.

**Will the battery be full by the end of the cheap window?** eManager measures how fast the battery really charges
from the grid (from recent nights; until then it uses the TOU charge current setting). The **Tonight** card shows
*full by about 04:10*, or an orange warning if the battery won't get to the target in time, for example *about 88%
at 08:00 at 2.2 kW*. In that case a higher TOU charge current helps, if the battery allows it.
**Settings → Diagnostics** shows how last night went (*Full at 04:00, 3.0 kW*) and any **forced charging**: the
inverter charging from the grid outside the cheap window because the battery dropped to its force-charge level,
with how much that cost.

#### Inverter drivers (how eManager talks to your inverter)

eManager reads the inverter through Home Assistant, so the "driver" is the integration you use there. In
**Devices → Inverter and battery → Brand**, pick the entry that matches how your inverter is connected.
eManager then knows the exact entity names for that integration and fills in every field for you, including the
TOU settings. The brand is recognised from the integration actually present in Home Assistant (for example
`huawei_solar`, `solarman`), so it is picked correctly even when other integrations are installed alongside; if the
integration isn't recognised (for example Solis over ESPHome), it falls back to the entity names. Once a brand is
chosen, the core readings (battery %, solar, battery power, grid, status) are taken **only from that inverter's own
integration**, so sensors from other integrations — another inverter, a thermostat, a backup helper — are never
picked by mistake. Within the integration the readings are matched by Home Assistant's own classification — each
entity's device class and which device it belongs to — so when the inverter is split into separate devices
(inverter, batteries, power meter) the solar, battery and grid readings are told apart by their device, whatever
language Home Assistant shows and even without stable keys. You can still pick any sensor by hand if you prefer.

**Adding the inverter** (Devices → Inverter and battery, and the first-run wizard) goes in this order:
1. **How do you connect to the inverter?** – the integrations found in your Home Assistant that have an inverter.
   If yours isn't listed, type the inverter's name as Home Assistant shows it; when several inverters match (for
   example two Deye and you type *deye*), all of them are listed and you pick one.
2. **Which inverter?** – only the inverters of that integration, each with its own battery and meter. With one
   inverter it is picked for you; with several nothing is filled in until you choose.
3. **What to call it** – a suggestion from Home Assistant that you can change.
4. **Readings** – taken only from that inverter. When eManager isn't sure, the field stays empty with suggestions
   and their current values.

**Remove inverter** (in the inverter's card, with a confirmation) disconnects all its readings and switches inverter
control off; the battery and panel settings stay. The plan then waits for a new inverter.

If the integration isn't in Home Assistant, eManager says so and fills nothing in. **Change connection or inverter**
later clears the old readings first.

| Brand / driver | Connection | What eManager looks for |
|---|---|---|
| **Solis – Solax Modbus (RS485 → Ethernet)** | Solax Modbus integration (wills106) with the Solis plugin, over an RS485-to-Ethernet converter (Modbus TCP) | `battery_capacity` (%), `pv_power_total`, `house_load`, `battery_power_charge`, `measured_power`, `timed_charge_*` |
| **Solis – Solis Modbus (RS485 → Ethernet)** | Solis Modbus integration (Pho3niX90) | `battery_soc`, `total_dc_output`, `battery_power`, `ac_grid_port_power`, `time_charging_*` |
| **Solis – ESPHome (RS485)** | an ESP32 with an RS485 module, running ESPHome | common Polish and English names, e.g. *Poziom naładowania baterii*, *Aktualna moc PV*, *Kierunek baterii*, *Sygnowana moc licznika*, *TOU prąd ładowania* |
| **Solis – SolisCloud (cloud)** | no cable: Solis Inverter integration (HACS: hultenvp/solis-sensor); for Control also Solis Cloud Control (HACS: mkuthan/solis-cloud-control) | `remaining_battery_capacity`, `battery_power`, `total_consumption_power`, `power_grid_total_power`, `daily_grid_energy_purchased`; solar power needs a helper with two strings (below) |
| **SolaX – Solax Modbus** | Solax Modbus integration with a SolaX inverter | same names as the first row |
| **Deye / Sunsynk – Solarman** (e.g. SUN-8K-SG04LP3) | Solarman integration (Marketplace: davidrapan/ha-solarman), profile `deye_p3` (three-phase) or `deye_hybrid` (single-phase) | `…_battery` (%), `pv_power`, `load_power`, `battery_power`, `grid_power`, `today_energy_import/export`, `battery_shutdown_soc`, `battery_bms_*_current_limit` |
| **Huawei SUN2000 – Huawei Solar** | Huawei Solar integration (Marketplace: wlcrs/huawei_solar), Modbus over the SDongle or the inverter's own Wi-Fi | `batteries_state_of_capacity`, `inverter_input_power`, `batteries_charge_discharge_power`, `power_meter_active_power`, `batteries_end_of_discharge_soc` |
| **GivEnergy – GivTCP** | GivTCP add-on (local) | `givtcp_<serial>_soc`, `…_pv_power`, `…_load_power`, `…_battery_power`, `…_grid_power`, `…_battery_power_reserve` |
| **Fox ESS – foxess_modbus** | foxess_modbus integration (Marketplace: nathanmarlor) | `battery_soc`, `pv_power_now`, `load_power`, `invbatpower`, `grid_ct`, `min_soc_on_grid` |
| **Sunsynk / Deye – Sunsynk add-on** | Sunsynk add-on (kellerza, MQTT), usually with the `ss_` prefix | `ss_battery_soc`, `ss_pv_power`, `ss_load_power`, `ss_battery_power`, `ss_grid_power`, `ss_day_grid_import/export` |
| **SolarEdge – SolarEdge Modbus Multi** | SolarEdge Modbus Multi (Marketplace: WillCodeForCats) | `solaredge_b1_state_of_energy`, `…_b1_dc_power`, `…_m1_ac_power`, plus two Template helpers (below) |
| **Sigenergy (SigenStor, Hybrid)** | Sigenergy ESS (Marketplace: TypQxQ/Sigenergy-Local-Modbus, local) or the Sigenergy cloud | `sigen_plant_battery_state_of_charge`, `…_plant_pv_power`, `…_plant_consumed_power`, `…_plant_battery_power`, `…_plant_grid_active_power` |
| **Tesla Powerwall** | built-in Powerwall integration | `powerwall_charge`, `powerwall_solar_power`, `powerwall_load_power`, `powerwall_battery_power`, `powerwall_site_power`, `powerwall_backup_reserve` |
| **LuxPower / EG4** | LuxPower Inverter Modbus (Marketplace: ant0nkr) or EG4 Web Monitor (joyfulhouse) | found by the integration, any entity names |
| **Growatt** | Growatt Modbus (Marketplace: 0xAHA, local); the built-in Growatt Server is read only | found by the integration; helpers for the cloud version below |
| **Victron (Venus GX, ESS)** | built-in Victron GX, or Victron MQTT (Marketplace); Victron over Modbus is read only | found by the integration; three phases need the helpers below |
| **Fronius GEN24** | built-in Fronius, or Fronius Modbus (Marketplace) | found by the integration |
| **Tesla Powerwall over the internet** | built-in Tesla Fleet, Teslemetry or Tessie | found by the integration; cars in the same integration are ignored |
| **Enphase IQ Battery** | built-in Enphase Envoy | found by the integration; enable *Balanced net power consumption* |
| **AlphaESS** | AlphaESS Modbus (Marketplace: senalse, local); Alpha ESS cloud is read only | found by the integration |
| **Anker SOLIX X1** | Anker X1 (Marketplace: afewyards, local) | found by the integration; house load needs a helper (below) |
| **Canadian Solar EP Cube** | EP Cube (Marketplace: SkiLtY) | found by the integration |
| **Hanchu ESS** | Hanchuess (Marketplace: upton68) | found by the integration |
| **Kostal Plenticore, Fox ESS cloud** | built-in Kostal Plenticore, FoxESS Cloud (Marketplace: macxq) | read only |

**Control for every detected integration.** You choose the mode (Monitor, Trial or Control) for any inverter. In
**Control** eManager takes the same decision from the plan for every brand – the next grid charge (from, to, up to
what %) – and sets it the way that integration works:

| Integration | What Control sets |
|---|---|
| **Solis, SolaX** | TOU charge window and current, as before; the **Apply** button works in Monitor |
| **Solis over SolisCloud** | charge slot 1: hours, plus target SOC and the slot's switch on inverters with six slots |
| **GivEnergy (GivTCP)** | charge slot, target SOC and grid charging, as before |
| **Deye – Solarman, Sunsynk add-on** | the *Time of Use* programs: time, SOC and grid charging, and *Battery Grid Charging* on |
| **Other inverters on Solarman** (Kstar, Afore, Sofar, Solis) | the grid charge window: start, end, enable and SOC where the profile has them |
| **Huawei Solar** | a forcible charge from the grid to the planned % during the cheap window, then stop |
| **Fox ESS (foxess_modbus)** | grid charge periods 1 and 2 (a window over midnight uses both) |
| **Sigenergy** | Remote EMS *Command Charging (Grid First)* during the window, then hands control back |
| **SolarEdge Modbus Multi** | *Storage Control: Remote Control* with *Charge from Solar Power and Grid* during the window, then the previous mode |
| **Tesla Powerwall** | nothing – the local integration can't change charging; eManager reads and advises |
| **LuxPower / EG4** | AC charge windows 1 and 2, the target and the *AC Charge* switch. Selling: the *Forced discharge* window |
| **Growatt Modbus** | periods 1 and 2 on *Battery First* with grid charging, and the target on SPH models. MIN, MOD and MID charge to the level set on the inverter. Selling: a *Grid First* period |
| **Victron (ESS)** | the first *Scheduled charging* slot: start, duration, target. Selling: *Grid setpoint* and *Minimum SOC* |
| **Fronius, built-in** | the battery power limits (below 0% means charge from the grid) and *Battery grid charging*. Selling: the charge limit and the battery reserve |
| **Fronius Modbus** | the mode *Charge from grid*, then *Block discharging*, then *Auto*. Selling: *Discharge to grid* |
| **Tesla Fleet, Teslemetry, Tessie** | the backup reserve and *Allow charging from grid*. No selling |
| **Enphase** | *Charge from grid* and the *Backup* mode. No selling |
| **AlphaESS Modbus** | *Force Charging* and *Force Discharging* with power, level and time |
| **Anker SOLIX X1** | *Modbus Control* and *Battery Setpoint* |
| **EP Cube** | the actions *Force charge* and *Force export*. Selling needs the *Dynamic* tariff set up in the EP Cube app |
| **Hanchu** | the action *Fast charge / Fast discharge* with a duration |
| **Growatt Server, AlphaESS cloud, Fox ESS cloud, Kostal** | nothing – read and advise only; the inverter's card says why |

**Inverters without charge hours** (Fronius, Tesla, Enphase, AlphaESS, Anker, EP Cube, Hanchu) charge on command, so Home
Assistant has to be running. eManager starts the charge when the planned hours begin. At the target it keeps the battery
from discharging until those hours end, so that the car and the house use cheap power from the grid. Then it puts your
earlier settings back: also when the plan changes, when you leave Control and when the add-on stops. If you change
one of these settings during the charge, yours stays. LuxPower / EG4, Growatt and Victron keep the hours themselves and
charge even when Home Assistant is off.

These brands were built from each integration's published code and checked on simulated inverters, not on real
ones. Start in Trial and compare what eManager would write with what you expect.

The same safeguards apply to every brand: only the inverter you picked is touched, only values that differ are
written, every write is read back, and after two unconfirmed writes in a day control pauses until tomorrow.
eManager never stops a forcible charge or remote mode it didn't start. Monitor writes nothing; Trial logs what
Control would write. If something is missing, the Mode page says what (for example *enable the Remote EMS
entities*).

What each integration needs:
- **Solis over SolisCloud:** both integrations, set up for the same inverter, and API access from Solis (see below).
- **Huawei Solar:** settings changes (write access) enabled in the integration's options.
- **Sigenergy:** the *Remote EMS* switch and *Remote EMS control mode* entities enabled in Home Assistant (they
  are off by default).
- **SolarEdge:** *Storage Control* enabled in the integration. If the inverter's *AC Charge Policy* is *Disabled*,
  eManager doesn't change it and doesn't charge from the grid.
- **Deye:** grid charging stays on only in the programs inside the cheap window. Every other program gets your
  *Battery Low SOC* (in a Deye program the SOC is the level the battery won't discharge below, so 100% there would
  keep the battery full while the house uses the grid). If *Time of Use* was off, eManager switches it on. Program
  times are moved only between their neighbours, so the order of the six programs is never broken. Without a
  *Battery Low SOC* entity eManager writes nothing and says so.
- **Fox ESS:** the battery charges up to the inverter's *Max SoC*; eManager doesn't change it, because it also
  limits solar charging.

These controllers are checked against each integration's own entities, not yet on every real inverter: run
**Trial** for a few nights first – the log shows exactly what Control would write.

**Solis over the internet (SolisCloud).** For homes where the Solis inverter is connected only to the maker's cloud. A
local connection (RS485) is still better when it is possible: it is faster and works without the internet.
1. Ask Solis support for API access to your SolisCloud account, then copy the *KeyID* and *KeySecret* from
   SolisCloud → API management.
2. Install **Solis Inverter** (HACS) – the readings, refreshed about every 5 minutes.
3. For Control, also install **Solis Cloud Control** (HACS) and choose the same inverter. The data logger has to
   support it (S2-WL-ST, S3-WiFi-ST and S5-WiFi-ST do; DLS-W and DLS-L don't).
4. Solar power: the cloud gives each string separately. With one string pick *DC Power PV1*. With two or more, go to
   **Settings → Devices & services → Helpers → Create helper → Combine the state of several sensors**, choose all the
   *DC Power PV…* sensors and the type **Sum**, then pick that helper as *Solar power*.

eManager only sets charge slot 1; your other slots and all discharge slots stay as they are. Because the cloud is slow,
a write is confirmed only after at least 4 minutes, when the integration has really read the inverter again. After a
failed write eManager tries again after 5, 10, 20 and 40 minutes, and after five failures pauses until tomorrow. When
SolisCloud has had no data from the inverter for 45 minutes, nothing is written. If the internet goes down, the inverter
keeps the last hours it was given. Older inverters with three slots have no target SOC, so they charge for the whole slot.

**Huawei: house load.** Huawei Solar has no "house load" sensor. Add one without touching any file:
**Settings → Devices & services → Helpers → Create helper → Template → Template a sensor**, name it
*House consumption*, unit **W**, device class **Power**, state class **Measurement**, and as the state template:

```
{{ (states('sensor.inverter_active_power') | float(0) - states('sensor.power_meter_active_power') | float(0)) | round(0) }}
```

eManager finds it by itself (`house_consumption`). Its history starts the day you create it, so the plan needs about
10 days before it runs.

**SolarEdge: solar and house load.** Add two Template helpers the same way (unit **W**, device class **Power**):
*Power solar generation* `{{ (states('sensor.solaredge_i1_dc_power') | float(0) + states('sensor.solaredge_b1_dc_power') | float(0)) | round(0) }}`
and *Power consumption* `{{ (states('sensor.solaredge_i1_ac_power') | float(0) - states('sensor.solaredge_m1_ac_power') | float(0)) | round(0) }}`.

**Growatt cloud, Fox ESS cloud, Fronius Modbus: one signed value.** These integrations give battery (or grid) power as two
sensors, one for each direction. Add a Template helper (unit **W**, class **Power**) that subtracts them, for example
`{{ states('sensor.CHARGE') | float(0) - states('sensor.DISCHARGE') | float(0) }}` for the battery and
`{{ states('sensor.IMPORT') | float(0) - states('sensor.EXPORT') | float(0) }}` for the grid, and choose it in Devices.

**Victron with three phases.** Add two helpers of the type *Combine the state of several sensors* → *Sum*: one for the three
*grid power* sensors and one for the three *consumption* sensors.

**Anker X1: house load.** A Template helper: solar + battery + grid, with signs so that power flowing into the house is
positive: `{{ states('sensor.PV') | float(0) + states('sensor.BATTERY') | float(0) + states('sensor.METER') | float(0) }}`.

Other inverters: choose **Other** and pick the entities yourself – the plan works the
same, only the automatic filling is missing.

Signs differ between integrations. With Solax Modbus, `measured_power` is **plus = export, minus = import**,
and `battery_power_charge` is **plus = charging**. eManager does not rely on this. It checks the signs against the
energy balance (section 5), so a wrong guess cannot mislead the plan.

**Moving from one connection to another** (for example, from ESPHome to an RS485-to-Ethernet converter): add the
new integration in Home Assistant first, then open **Inverter and battery**, choose the new driver and tap
**Detect**. Check the fields and save. **Your history carries over.** Home Assistant only has history for the
new entities from the day you added them. eManager keeps its own half-hour measurements and moves them to the new
entities, so the plan keeps running without another 10-day wait. Any half-hours the old connection missed are
read from the new entities instead. If the battery level stops updating during the switch, the plan pauses with
*No battery level reading from …* until you choose the new entity. It does not show wrong numbers.

Power sensors can be in W or kW. eManager converts kW to W, in history as well as in live readings.

**ESPHome register file.** Register addressing (0-based or 1-based, scaling, signed or unsigned) differs between
firmware versions, and a wrong register can show nonsense or, later in control mode, write the wrong setting.
So eManager does not ship a ready-made register list. Send your existing ESPHome YAML, and a matching
configuration with eManager-friendly names will be prepared from it.

### Weather and solar forecast / *Pogoda i prognoza słońca* (required: weather)

This card holds the **main** solar forecast. To compare it with a second one, add **Extra solar forecast /
Dodatkowa prognoza słońca** in Settings → Devices (section 6).

### Other devices

Hot water (Eddi, iBoost), EV chargers (**OCPP – local**, Zappi, **Zaptec Go / Go 2**, Ohme, Wallbox, Easee, Hypervolt, Pod Point,
Tesla), heat pumps, smart plugs and grid meters are added with **Add device / Dodaj urządzenie**, or with one tap
from **Found in your home**. Any device with a **power** reading appears automatically on the **Energy now**
diagram.

#### Home circuits / *Obwody domu*

Meters on single circuits or appliances. eManager recognises them **by their Home Assistant integration**, so it doesn't
matter what the sensors are called or which language Home Assistant uses: Emporia Vue (cloud), ESPHome (including a local Emporia), Shelly, Sonoff,
Refoss, TP-Link Tapo/Kasa, Tuya, Meross, Zigbee (ZHA, Zigbee2MQTT, deCONZ), Z-Wave, Matter, HomeWizard, Sense, SPAN, IoTaWatt, Smappee, eGauge and others.
Names and "part of" already set in Home Assistant's Energy dashboard (*individual devices*) are taken over.

1. In **Devices**, open **Circuit meters / Mierniki obwodów** (or **Add device → Home circuits**). Nothing is added by itself.
2. Tick the circuits and choose what each one is. The suggestion comes from the name; correct it if it is wrong.
3. If a circuit contains another one (an oven on the kitchen circuit), set **Part of another circuit** on the smaller one.
4. Something missing? Type its name in **My circuit is not on the list**: this searches every power and energy sensor you have.

| You get | How it works |
|---|---|
| **Reports → Where the electricity goes** | cost and kWh per circuit for 7 days, 30 days or a year; tap a row for each day. Solar costs 0, grid power costs that half-hour's price, battery power costs what it was charged at, including losses. The rest of the house is shown too |
| **A steadier plan** | an exceptional day of cooking, laundry or dishwashing is trimmed to the top of your normal range before the usage forecast learns from it. A habit (the same weekday, or three such days in a week) is kept. Weather-dependent circuits are never trimmed |
| **Warnings** (on Now and on the phone) | a fridge or freezer that has used nothing for 6 hours; something always-on that uses clearly more for two days running; an oven or hob on for longer than ever before. The first ones are possible after about 9 days of data |

One circuit often has two sensors: power (W) and a daily counter (kWh). Tick one; ticking the other swaps them. Untick a circuit and it leaves
Reports at once, past days included; what no other circuit covers goes back to *Rest of the house*. Tick it again and its history returns.

Whole-house and "balance" sensors are never added up. A car, Eddi or heat pump with its own meter in Devices **and** a circuit is counted
once. If the circuits together use more than the house, Devices says so and suggests which one is part of which.
Circuits are read only: they never switch anything and never take part in decisions about surplus sun or selling.

#### Panasonic Aquarea heat pumps (HeishaMon)

Needs the [HeishaMon integration](https://github.com/kamaradclimber/heishamon-homeassistant) (HACS) in Home Assistant.
eManager then offers the pump under **Found in your home** and fills in its power, temperatures, mode and what it is heating.
Readings your pump doesn't have stay empty. **Indoor temperature** is optional and you pick it yourself: any room sensor or
thermostat. Tap the pump's tile on **Now** for 24-hour charts and all readings; the charts come from Home Assistant's own history.

You choose the pump's work mode in **Settings → Mode → Heat pump**. eManager finds the entities it writes to by the integration's
own fixed identifiers, so you can rename them freely and never have to pick them.

- **Comfort** (default): the pump does its own thing, eManager changes nothing.
- **Smart**: for every half hour eManager works out what one more kWh costs your home (bought, taken from the battery, or not
  sold). When power is dear, or the battery is selling, the pump uses less: heating goes down by 3°C on the curve (5°C with a direct
  water temperature, 1°C with a room thermostat) and the hot water target to your lowest temperature. When power is much cheaper than
  right after, it stores a little heat instead. Your settings come back afterwards. It acts only when moving the heat saves at least
  5 p per kWh; the hours are on the **Plan** tab. Works in *Control*; in *Trial* it only logs what it would do.
- **Manual**: you set the heating, hot water and quiet mode yourself, and only what you confirm is written.

Limits that always apply: eManager never switches the pump off or changes its operating mode; heating is not lowered without an
indoor sensor, near your lowest house temperature, or in frost close to the outdoor temperature at which the pump's electric heater starts;
defrosting, forced hot water and sterilisation come first; at most 4 changes a day, 3 hours each. If you change a setting
meanwhile, yours stays. After a restart eManager still remembers what to put back.

#### Other heat pumps popular in the UK, Ireland and Poland

eManager recognises these pumps by the integration's own fixed identifiers, so entity names don't matter. It offers the pump under
**Found in your home** and fills in the readings that integration has. Work modes and limits are the same as above.

| Heat pump | Home Assistant integration | Readings | Heating control | Hot water control |
|---|---|---|---|---|
| **Mitsubishi Ecodan** | MELCloud | yes | room or flow temperature; not when the zone runs on its curve | yes |
| | MELCloud Home (HACS) | yes | room temperature; not in flow or curve mode | yes |
| | MELCloud Home (built in) | yes | no: it doesn't say what the number means | yes |
| **Vaillant** | myVAILLANT (HACS) | yes | room temperature; with a schedule, a 3-hour Quick Veto | yes |
| **Daikin Altherma** | Daikin Onecta, Daikin Altherma (HACS) | yes | curve shift, room or flow temperature | yes |
| **Samsung EHS** | SmartThings | yes | room or flow temperature; not in Auto | yes |
| **Viessmann** | ViCare | yes | curve shift | yes |
| **Grant Aerona** | Grant Aerona3 (HACS) | yes | no: the integration can't shift the curve | yes |
| | ecoNET24 (HACS) | yes | curve shift or fixed flow temperature | yes |
| **Bosch / Worcester / Buderus** | EMS-ESP, Bosch HomeCom (HACS) | yes | room temperature | EMS-ESP: Comfort or Auto mode; HomeCom: Manual mode |
| **LG Therma V** | LG ThinQ, LG Heat Pump (HACS) | yes | room or flow temperature; Modbus: curve shift or flow temperature | yes |
| **NIBE** | Nibe Heat Pump, myUplink | yes (myUplink S series: pick them from the list) | curve offset | no: it depends on the comfort level chosen in the pump |
| **Midea and related** | Midea AC LAN (HACS) | yes | room or flow temperature; not when the zone runs on its curve | yes |
| **Hitachi Yutaki** | Hitachi (HACS) | yes | room temperature | yes |
| **Stiebel Eltron** | Stiebel Eltron ISG (HACS) | yes | room temperature | yes |
| **Alpha Innotec / Novelan** | Luxtronik (HACS) | yes | curve shift | yes |

If an integration doesn't report the outdoor temperature (SmartThings, LG ThinQ), choose an outdoor sensor in the pump's settings: without it
eManager leaves the heating alone. A pump connected in another way, for example through your own ESPHome or MQTT controller, is read only:
pick its readings from the list. The pump's card always says what eManager doesn't change and why.

#### EV chargers popular in the UK

eManager has ready templates for these chargers: it recognises the integration from the entity names and fills in
power, status, car connected, mode and session energy by itself (most appear under **Found in your home**).

| Charger | Home Assistant integration | eManager |
|---|---|---|
| **myenergi Zappi** | myenergi (Marketplace: CJNE/ha-myenergi) | **reads and controls**: Fast, Eco+ and Stopped |
| **Ohme** (Home Pro, ePod) | built-in Ohme integration | **reads and controls**: charge at full power or pause |
| **Wallbox** (Pulsar Plus, Pulsar Max) | built-in Wallbox integration | **reads and controls**: current and pause |
| **Easee** | Easee (Marketplace: nordicopen/easee_hass) | reads and advises |
| **Hypervolt** | Hypervolt (Marketplace: gndean/home-assistant-hypervolt-charger) | **reads and controls**: current and pause |
| **Pod Point** (Solo 3) | Pod Point (Marketplace: mattrayner/pod-point-home-assistant-component) | reads and advises – no live power: pick a circuit monitor (e.g. Emporia) as **Power**, so add it with **Add device** |
| **Tesla Wall Connector** | built-in Tesla Wall Connector integration | reads and advises |
| **Zaptec Go / Go 2** (cloud) | Zaptec (Marketplace: custom-components/zaptec) | **reads and controls**: current and pause |
| **Any OCPP charger** – Zaptec, Wallbox, Easee, GivEnergy, Hypervolt 3 and others that speak OCPP 1.6J | OCPP (Marketplace) | **reads and controls** |

**How eManager controls each charger.**
- **OCPP** is local and the most precise: eManager sets the current every minute, 0 A means pause.
- **Wallbox and Hypervolt**: eManager sets the current (from 6 A) and uses the integration's own pause switch.
- **Zappi**: *Fast* for the grid hours, *Eco+* for the sun (the Zappi follows the surplus itself), *Stopped* to wait.
- **Zaptec through its cloud**: eManager pauses and resumes with the integration's *Charging* switch and sets the current of the installation, which is
  what Zaptec recommends (with several chargers in one installation it sets the charger's own maximum instead). Zaptec advises against changing the current
  more often than every 15 minutes, so eManager raises it at most that often. It lowers it at once when the main fuse needs it. On surplus sun it uses 80% of
  the surplus, so a small cloud doesn't call for a change. A newly plugged-in car can charge for a minute or two before eManager sees it and pauses it.
  *You need:* the Owner or Service role on the Zaptec account, and stand-alone mode and Zaptec Sense switched off in the Zaptec Portal.
- **Ohme** can't be given a current. eManager charges at full power only when that fits within your main fuse, otherwise it pauses.

All except OCPP answer through the maker's cloud, so a change can take about a minute. eManager repeats a command only when it had no
effect, waits 10 minutes before starting again after a pause, and tells you when the charger doesn't react. Before its first command
it remembers the charger's own settings and puts them back when you switch control off.

**The same Zaptec over OCPP and through the cloud.** You can add both. eManager recognises that it is one charger (by its serial number), then controls and
counts only the OCPP one, so the charger never gets conflicting commands. If you go back to the Zaptec cloud, remove the OCPP charger in **Devices**.

**When the charger stops answering** (the maker's cloud, your internet, the charger's Wi-Fi or OCPP), eManager can't stop it, so it assumes the car keeps
charging as before. The home battery doesn't feed the car. After 5 minutes you get a notification, and if the car and the battery's grid charging together
wouldn't fit on the main fuse, the battery charges more slowly and the heat pump eases off. When the charger answers again, the earlier settings come back.

eManager recognises the entities by the integration's fixed keys, so names and language don't matter. If something is missing,
the form says exactly what and takes you to the list to pick it from.




#### EV charge optimiser

The car charger plans, not just pauses. In **Control** or **Trial** mode eManager charges the car in the cheap
window up to a **target %** and stops there, reading the car's battery level from Home Assistant.

Set these under **Devices → your charger**:
- **Charge car to (%)** — eManager charges until the car's battery reaches this level, then pauses. 0 or empty = just charge whenever the window is cheap.
- **Car battery (SOC) entity** — map the car's battery-% sensor (often from the car's own integration, not the charger). Needed for the target.
- **Use surplus solar** — during the day, when you're exporting, charge the car from the free surplus. The house battery comes first (if it's still charging there's no surplus for the car).
  A car on one phase needs at least 1.4 kW of surplus, a car on three phases at least 4.1 kW. eManager works out the phases from the charging power: until it
  knows, it gives the car only the lowest current for a few minutes. If the surplus is too small for three phases, the car then waits for more sun. A charger without a power reading stays at the lowest current on surplus sun.
- **Ready by (departure)** — the time the car should be ready. It ends the cheap window it falls in; it never blocks *Charge now* or the sun.

The charger's work mode is in **Settings → Mode → EV charger**:
- **Comfort**: charges as soon as you plug in, at any price. The house battery is held meanwhile, so it doesn't empty into the car.
- **Smart**: picks the cheapest half-hours before the ready-by time and shows them on the **Plan** tab. With a minimum % set, the grid
  is used only up to it; above it the car takes only the sun, or grid power cheaper than your export price.
- **Manual**: eManager doesn't touch the charger.

It still keeps the car within your main fuse, still offers **Charge now**, and controls the chargers marked *reads and controls* above. Monitor mode writes nothing; Trial logs what it would do.

**Two or more cars.** Add every charger in Devices. Each car gets its own target, ready-by time, *Charge now* and its own card on the **Plan**
tab. They share one main fuse and one surplus: eManager subtracts what the first charger was just given before it decides about the next one.
Surplus sun goes to the first car that still wants it. The work mode in Settings applies to all chargers. The house battery feeds none of them.

#### Octopus extras: cheap car hours and sessions

Needs the **Octopus Energy** integration (BottlecapDave). Add it in Devices as **Energy supplier**; without it nothing here works. eManager only
reads it, unless you turn on *Join every Power Down session for me*. Each part has its own switch in the form.

- **Intelligent Go, extra cheap hours.** When Octopus charges the car outside the night, the whole home pays the cheap rate for those
  half-hours, up to 6 hours a day. The plan then charges the battery too, unless your main fuse can't take both. If the car doesn't really start
  within a few minutes, the plan goes back to the normal price. Octopus controls the charger on this tariff, so eManager leaves it alone and only
  makes sure the car doesn't empty the house battery.
- **Power Down.** You join in the Octopus app, or let eManager do it: *Join every Power Down session for me* is off until you turn it on and works
  only in Control mode. If joining fails twice, you get a message in time to join yourself. For a joined session the plan takes as little as possible from the grid in that hour. The reward only
  influences the choice of plan; it is not in the costs shown, because Octopus settles it later.
- **Power Up.** Power above your usual use is free. Turn the switch on only if you take part.

The hours are on the **Plan** tab in the *Special hours* card, and a notification can tell you about a session you haven't joined.

#### Paid grid events: Axle Energy

[Axle](https://axle.energy) pays for what your battery exports in announced hours: £1 per kWh by its own pages, usually for one hour. Its terms
accept only residents of Great Britain; ask Axle first if you live in Northern Ireland. Needs an Axle account and Home Assistant's built-in
**Axle Energy** integration (2026.10 or newer). Add it in Devices as **Paid grid events (Axle)**. After adding it eManager only shows the events until you
choose who exports. Pick the same as in your Axle account, because Home Assistant doesn't pass that setting on:

| Who exports | In Axle | What eManager does |
|---|---|---|
| Nobody, just show events | any | Shows the events and notifies you. Changes nothing |
| eManager | Self-Dispatch | Charges the battery beforehand if it pays, exports at full power during the event down to the level you set (30% unless you change it), then restores the inverter settings. Only in *Control* |
| Axle | Events Only | Charges the battery beforehand and writes nothing to the inverter from 10 minutes before the event to 30 minutes after it. Axle decides how low the battery goes, possibly almost empty. If the battery is still exporting 15 minutes after the event, you are told |

- During an event the car, the immersion and the heat pump don't start by themselves. *Charge now* still works: when eManager exports, it ends the export; when Axle does, the car charges at the lowest current so that it doesn't drain the battery.
- **When something fails:** if Axle hasn't answered for 15 minutes, eManager doesn't start; an event already running ends at its announced time. If the grid
  meter stops for 10 minutes or the battery level can't be read, eManager stops, restores the settings and tells you.
- A storm reserve comes before the event. An event comes before ordinary selling.
- Inverters that can't sell (see battery export) get a message with the reason and are never written to. The same goes for two battery inverters.
- The amount shown is what the grid meter measured times the rate. The final amount is Axle's. It isn't in the electricity costs eManager shows.
- Don't use Axle's short-notice events together with Octopus Power Down: a meter can be registered with only one of them.
- Events for taking power from the grid are shown, but eManager does nothing about them.

The event is on the **Plan** tab in the *Special hours* card.

#### Battery reserve before a storm

Needs Home Assistant's built-in **MeteoAlarm** integration. Add it in Devices as **Weather warnings** and choose the warning level (yellow, amber or
red) and the battery level to keep. On a warning for wind, snow, ice or thunderstorms the plan reaches that level by the cheapest route before it starts
and keeps it until it ends, for at most 36 hours. Then the normal plan returns.

- Solis and SolaX have one charge window and can hold the battery only inside it, so there the reserve is 100%.
- MeteoAlarm gives only the most serious warning for your area. Check that your area is covered before you rely on it.
- A reserve powers the house in a power cut only if your inverter has a backup output.

#### Second inverter / *Drugi falownik*

Add it in Devices as **Second inverter**. eManager finds it in the same integration as the main one, or you pick the entities yourself. Enter its battery
capacity and panel size. The plan then sees one home: solar, battery power and capacity are added up, and the battery level is weighted by capacity.

| Second inverter | What eManager does |
|---|---|
| Same brand as the main one, Solis or SolaX, with its charge hours and currents chosen | In *Control* it keeps it set like the main one: same charge hours, and held when the main battery is held. Its own currents stay as they were. After three refused changes in a day it stops, and tells you |
| Same brand as the main one, Deye, Sunsynk or another inverter through Solarman | In *Control*, once the main inverter has taken the plan, the second one gets the same charge hours and target level, and is held together with it while the car charges. After three refused changes, or 12 changes in a day, eManager leaves it alone until tomorrow and tells you |
| Another brand, or one that charges on command (Huawei, Sigenergy, SolarEdge, Fox ESS, GivEnergy) | Only counted in the plan. Set the same charge hours in it yourself |
| No battery | Its panels are added to the plan; nothing in it is changed |

With two battery inverters eManager doesn't sell from the battery to the grid: the second battery could charge from what the first one gives out.

#### GivEnergy control (GivTCP)

eManager can control GivEnergy, not only read it. GivTCP works differently from Solis — instead of charge
start/end hours and a charge current, it has a **charge time-slot** and a **target SOC**: the inverter charges
from the grid during the slot until it reaches the target, then stops.

eManager makes the same plan it would for any inverter and writes it the GivTCP way: charge time-slot 1
start/end = the plan's cheap-window charge block, target SOC = the level the plan charges to, and grid charging
on during the window / off outside it (self-use). It writes only values that differ, follows the write rules
under *Control mode* below, reads every change back, logs it and can notify. After two changes in a day that the
inverter didn't take, control pauses until tomorrow. In **Monitor** mode it writes nothing; in **Trial** it only
logs what it would do; in **Control** it writes.

Map these under Devices → inverter when you pick GivEnergy:
- **Charge window start / end:** the `time` or `select` entities `…charge_start_time_slot_1` / `…charge_end_time_slot_1`.
- **Charge target SOC:** the `number` entity `…target_soc` (or `…charge_target_soc`).
- **Grid-charge enable:** the `switch` `…enable_ac_charge` (or your mode `select`).
eManager finds these automatically when the GivTCP entity names are standard.

#### Hot water: smart solar diversion (myenergi Eddi)

In **Control** or **Trial** mode eManager can decide when to let the Eddi take surplus solar for hot water. Both the
battery and the Eddi want that surplus, and the battery is worth more – water can be heated cheaply at night or by
oil – so by default the **battery charges first**.

eManager only lets the Eddi divert when the forecast is **optimistic**: the plan (the same 24-member forecast
ensemble as the rest of eManager) expects the battery to reach almost full **and** leave spare solar that would
otherwise be exported at the export price (~10 p). Then free hot water from the sun beats exporting it. When the
forecast is poor it keeps the Eddi stopped so the battery fills first.

**Live, every minute.** On top of the forecast, eManager watches the house load (without the heater itself), grid import
and export, the battery and the solar power – using the **median of the last few minutes**, so a kettle or a passing
cloud changes nothing:

- **Normal** (the Eddi takes only surplus) when the battery is at **95 %** or more and, for **5 minutes**, you've been
  exporting typically **400 W** or more (never less than 150 W). Only power **from the panels** counts: energy leaving the
  battery isn't surplus. With an optimistic forecast it can switch on earlier, but only once the panels give more than the
  house uses.
- **Stopped** when, for **3 minutes**, typically more than **300 W** comes from the grid, or the heater is running off the
  battery (battery discharging over 300 W while the heater runs) – then a 15-minute pause; also when the battery drops
  below **90 %**, or the sun stays below the house load for **10 minutes**.
- No flapping: once on it heats for at least **20 minutes** (unless it draws from the grid or the battery), once stopped it
  waits at least **10 minutes**, and it switches at most **4 times an hour**.
- **At night** the *Surplus sun* card leaves the Now tab and comes back when the panels start; where the sun went during the
  day is at the end of the Details tab. The *Hot water* card stays only while the water is heating or something isn't working.
- While eManager **sells from the battery**, the Eddi is stopped first and stays off until the sale ends. An Eddi left in
  *Normal* outside eManager's control sees the exported battery power on its own meter and takes it for hot water, so
  stop it yourself before you use battery selling.

The work mode is in **Settings → Mode → Hot water**: **Comfort** gives the water the sun first and, when it is still cooler than you set
(50 °C by default, needs a water temperature sensor), heats it in the cheap hours; **Smart** uses only spare sun, as above; **Manual**
leaves the Eddi alone. Neither automatic mode heats water from the house battery.

Turn off any Home Assistant automation that also switches the Eddi, otherwise the two will fight.

To control it, add the Eddi under **Hot water** with its **operating mode** entity (`select.<eddi>_operating_mode`,
options such as *Normal* / *Stopped*). The **Hot water (Eddi)** switch in *Settings → Mode* then unlocks. eManager
switches the mode between *Normal* (takes surplus solar) and *Stopped*. These are not inverter writes, so they don't use
the inverter's EEPROM. The **Now** tab shows the Eddi's power, the water temperature and its state next to the 3D model,
plus what eManager decided and why (house, solar above the house, grid and heater power).


**Household and workdays / *Domownicy i dni pracy*** – people (from the Home Assistant phone app) and the
**Workday** integration (Settings → Devices & services → Add integration → Workday; it knows weekends and bank
holidays). Read only for now; the next version uses it to decide whether the car charges at night or from the sun.

#### Selling from the battery to the grid

**Settings → Mode → Selling from the battery to the grid.** Off by default.

| Setting | What it does |
|---|---|
| **Off** | The plan never counts on selling. |
| **Trial** | Works out when selling would pay and logs what it would set. Writes nothing. |
| **Sells** | Sets the inverter to discharge to the grid for the planned time. Needs Control mode; otherwise it works as a Trial. |
| **Don't sell below** | Selling stops at this battery level (20–95%, 50% to start with). The house may still use the rest. |

- eManager sells only when the plan gains at least 10p over 48 hours, after battery losses and wear. With a low, fixed export price that is
  usually never.
- It checks every minute. Selling ends at the planned time, at the chosen level, when the plan changes, when you switch it off, when there is
  no battery reading for 10 minutes, or when no power reaches the grid within 10 minutes. The previous settings then go back.
- It never undoes a setting someone else changed in the meantime, and it starts at most 4 times a day. After two failed starts it pauses until tomorrow.
- While the battery sells, eManager doesn't switch anything else on: the Eddi stays stopped, and the cheap window or surplus solar doesn't start
  the car. Charging that eManager started itself is paused before a sale. *Charge now*, or a charger that starts by itself, ends the sale instead.
- It never sells inside the cheap window, and outside it never adds grid charging just to sell that energy later.
- **Now → Tonight** shows the next hours when the battery sells to the grid. Reports count sold battery energy separately, so it doesn't change
  self-sufficiency.
- **Short test:** in Control mode the button *Short test on the inverter (10 minutes)* sells for 10 minutes and reports how much power went to the grid.
- Check first that your export contract allows power from a battery.

| Inverter | How it sells | Good to know |
|---|---|---|
| Solis (Solax Modbus, Solis Modbus, ESPHome, Solarman) | timed discharge window 1 and its current | The inverter has no target level of its own, so eManager ends the sale. If Home Assistant stops, selling goes on until the end of the window, and the window repeats daily until eManager is back. |
| SolaX GEN4, GEN5, GEN6 | Remote Control, Mode 1 | The command runs out by itself. **GEN2 and GEN3 can't**: they have no remote power control. |
| GivEnergy (GivTCP) | discharge slot 1, target level, *Timed Export* | Stops at the target level by itself on models that have the setting. |
| Deye, Sunsynk | *Export First* / *Allow Export* and the level in the programs of that time | If Home Assistant stops during a sale, later programs may sell down to their own level. |
| Sofar G3 HYD, Kstar | timed discharge window | **Afore can't**: its integration has no discharge window. |
| Huawei | forcible discharge to the chosen level | Stops at the level by itself. |
| Fox ESS | *Force Discharge* work mode | Only models that have this mode in the integration. |
| Sigenergy | Remote EMS, *Command Discharging (ESS First)* and the discharge cut-off level | Stops at the cut-off by itself. |
| SolarEdge | Storage Control, *Discharge to Maximize Export* | The command runs out by itself. |
| Tesla Powerwall | – | **Can't**: the local integration only reads. |

#### Mode: Monitor, Trial, Control

In **Settings → Mode** (gear icon) you choose what eManager may do. The current mode is always shown at the top
of every page.

| Mode | What it does |
|---|---|
| **Monitor** | Works out the plan, shows it and gives advice. On Solis and SolaX it changes inverter settings only when you press **Apply** and confirm; other inverters are only advised. |
| **Trial** | A **dry run of Control**: exactly the same decisions (same timing, only the values that differ, same protection against flip-flopping), but instead of writing it logs *Control would now write: Charge start – hour 9 → 1 … (2 today)*. One entry per situation, not per calculation. Changes nothing by itself. Run it for a few nights before switching Control on. |
| **Control** | Runs the inverter by itself: the **charge window** (back to the cheap window, e.g. 01:00–08:00) and the **TOU charge current** (0 A on nights when tomorrow's sun will fill the battery, full otherwise). It can also end the charge window early when that works out cheaper, write cost included, so the charged battery powers the house before the cheap rate ends; if the plan changes later it can lengthen the window again. There is no limit on the number of changes; instead a change is made only when the plan saves at least 10 p, wants it on two runs in a row, and the same setting wasn't changed by eManager in the last hour (going back from 0 A to charging always happens straight away). Settings for the next night are written as soon as they show on the card (up to 14 h ahead), so the inverter is ready even if Home Assistant is down at 01:00. If you change a setting outside eManager and the plan wants something else, it says so and goes back to the plan by itself after 10 minutes, once two calculations in a row give the same result; *Keep mine* leaves your setting until the end of the next cheap window. With the **EV charger** switched on, it also charges the car in the cheap window within the main fuse. With **Hot water (Eddi)** on, it sends surplus solar to the immersion only when the forecast is optimistic (battery nearly full, spare sun). All of this belongs to Control – there are no separate switches. Switching Control on needs a confirmation. |

Below the modes every device has a card of its own (inverter and battery, EV charger, hot water, heat pump, surplus sun, selling) with
its own mode and settings, and a description of what the chosen mode does and never does. **Detailed log** adds
what eManager saw, what it would change and why it skipped writes to the log after every calculation.

In **Trial**, the log also gets one **evening check** a day (after 20:00), even when nothing needs changing:
*Evening check: settings already match the plan* or what would change and what that is worth. An empty day in the
log then means "checked, nothing to do", not "not working".

**Change before 01:00.** eManager never changes anything by itself, so it tells you *in advance* what to set. If
the inverter's settings won't carry out tonight's plan (for example the TOU window was moved to 09:00–10:00, or the
TOU charge current is 0 A), the **Now** tab shows *Change before 01:00* (or *Change now*, if it already matters)
with the setting, the value to set and what it saves. The advice is complete in one go: if a new window also needs
a different charge current, both are on the card together. The evening notification includes it, and if the
settings change after that, a separate notification is sent once. The cheap window always comes from your
**tariff**, not from the inverter, so moving the TOU window never moves "tonight".

How eManager decides (so there are no pointless changes):
- the TOU window must cover every grid charge in the plan, and must not cover expensive half-hours where the plan
  doesn't charge; if either is wrong, the answer is always the whole cheap window (01:00–08:00);
- the window is **never shortened** inside the cheap window: while the TOU window is on, the inverter doesn't
  discharge the battery until the window ends, so 01:00–03:00 would let the battery run the house on the cheap rate;
- a TOU charge current that is set (above 0 A) is left as it is. When it is 0 A and the plan needs a grid charge,
  eManager puts back the current you had before it was set to 0 A, or, if it doesn't know it, the maximum the
  inverter's entity accepts (e.g. 62.5 A on a Solis RHI-3K). The same goes for the max discharge current after a hold;
- a change worth less than **5p** over the next 48 h is not suggested at all;
- a change for *tomorrow* night is shown from about 14 hours before (the evening notification covers it). In Control, a charge current of 0 A for the night is written only about 20 minutes before the cheap hours (earlier if the plan is recalculated less often than every 5 minutes), so the battery still charges if eManager stops in the meantime. Until then the Now tab says what is planned and when. A setting changed *outside* eManager doesn't wait: it is noticed within about 2 minutes.

**Apply button.** The card has **Apply on the inverter**. Press it, then **Confirm**. eManager reads each value
fresh from the inverter first and **writes only what is different** (e.g. for 09:00–10:00 → 01:00–08:00 it writes
the two hours; the minutes are already 0 and are skipped). After writing it reads the values back (RS485 can take a
few seconds) and shows *confirmed*, *already set – not written*, *not confirmed* or *error* for each one, then
recalculates the plan. It refuses if the plan was recalculated since you looked (check the card again), if there is
nothing to change, or for anything other than the TOU window, TOU charge current and max discharge current. The
button is for Solis and SolaX in Monitor; in Trial it is hidden, and other inverters are set by Control mode.

**Tariffs with several cheap periods (Solis and SolaX, Control and Trial).** This is the default; *Protect* limits it (section 8a, Inverter memory). Half-hourly prices (Agile), Cosy, or a cheap weekend have
more than one good time to charge, but these inverters are given one charge window. So eManager writes the hours of the next worthwhile
charge into it and, once that has passed or the battery has reached its target, the hours of the one after. When nothing more is
planned the window is empty (00:00–00:00), because the inverter repeats it every day. In simulation *Automatic* wrote about 9 to 32 values a day. A plain
two-rate tariff works as before: the window stays on the whole cheap period. **If you switch Control off or remove eManager, set your
usual charge hours on the inverter again**, because it is left with the last window written.

**Control mode (automatic).** Right after each calculation, if the TOU window needs to go back to the cheap
window, eManager writes it itself – only the values that differ (usually just the two hours), reads them back,
recalculates and sends your phones *eManager changed: Charge window 09:00–10:00 → 01:00–08:00 – confirmed*
(Devices → Phone notifications → *Automatic inverter changes*). Safeguards:
- with a two-rate tariff the charge window goes only back to the cheap window from your tariff (never a window outside it), and the TOU
  current only to 0 A, or to the current set in the inverter or its maximum; holding the battery happens only for the
  car during *Charge now* (see below); partial charging stays advice;
- no limit on the number of writes; protection against needless writes instead. **Solis and SolaX:** at least 10 p
  saving, the same change wanted on two runs in a row, and at least an hour between changes of the same setting.
  Two exceptions: back from 0 A to charging is written straight away, and putting the window back in the hour before
  the cheap window starts doesn't wait for the second run;
- **every other brand:** charging that starts within the hour and isn't set yet is written straight away. Anything else
  waits until two runs in a row want it (or an hour has passed) and an hour since the last change. A target that
  moves by less than 3% isn't written, and the start of a window that is already running is left alone. Huawei,
  Sigenergy and SolarEdge have no window, so their start and stop are always written on time;
- **many writes in a day** (more than 10, GivEnergy more than 100) bring one notification. It's only a warning, Control keeps
  running. On a tariff with several cheap periods *Automatic* doesn't warn, and *Protect* warns only above the limit you chose. The Changes tab shows today's writes and the daily average for up to 30 days;
- **loop protection** (every inverter, GivEnergy included): if eManager flips the same setting back and forth
  (A → B → A → B → A, three reversals within 6 hours), it switches Control off (Advisor mode), leaves the inverter on
  its last settings and tells your phones. Many changes in one direction are not a loop and are never stopped.
  Switch Control back on in Settings once you've checked the Changes tab.
  On a tariff with several cheap periods, where the hours move with the plan, 15 separate changes within 6 hours count as a loop too, and
  Control stays on: eManager puts the usual cheap hours back, leaves them alone for 24 hours and tells your phones. The car, hot water and
  the fuse limit work as usual. Only if the loop goes on during those 24 hours is Control switched off;
- if the inverter twice doesn't confirm a change, Control pauses until the next day and tells you;
- it never writes while a previous write is still being checked, and never writes a value that's already set.
On a normal night with the window already right, Control writes **nothing**.

**EV charger (Control mode).** This describes OCPP; Zappi, Ohme, Wallbox and Hypervolt follow the same rules through their own integrations. Add the charger in Devices with its **current limit**
(`number.<charger>_maximum_current`) and **status** (`sensor.<charger>_status_connector`), then switch **EV charger**
on in Settings → Mode → Devices. eManager then, every minute:
- lets the car charge in the cheap window and pauses it outside (limit 0 A – the session isn't ended). **Charge now**
  on the Now tab overrides this until the car is unplugged or for 6 hours; **Back to the cheap window** cancels it;
- keeps the whole house under the **main fuse** (Tariff): the car gets the remaining headroom minus 10%, lowered at
  once and raised at most every 2 minutes; with less than 6 A available it pauses;
- keeps the **house battery out of the car**: during "Charge now" outside the cheap window it sets the inverter's max
  discharge current to 0 A and restores the previous value afterwards (in the cheap window the TOU window already
  does this).
Test it once with the car: switch to **Trial** first – the Trial log shows what eManager would set – then Control.

**Tracing changes.** Every change is recorded three ways:
- **Settings → Diagnostics → Change log**: the last 20 changes to the inverter and the charger – time, from → to, and status for each
  value, plus how many writes today.
  Changes made **outside** eManager (inverter app, HA, an automation) are listed too, marked *outside eManager*;
- the **Home Assistant logbook**, on the entity that changed (also visible in that entity's history);
- the sensor **`sensor.emanager_last_inverter_change`**: time of the last write, with what changed, the result
  and writes today as attributes – handy for a dashboard or an automation.

**Recalculate every** 5, 10, 15 or 30 minutes (default 30). eManager also recalculates straight away after you save
a setting, when the car is plugged in or unplugged, and when the battery watchdog sees the battery not following the
plan. The live diagram and the cost "now" update every few seconds either way.

#### Diagnostics

Also in Settings: a list of checks with a coloured dot – Home Assistant connection, last calculation, errors in the last
24 h, battery watchdog, entities that are missing, unavailable or have not reported for 15 minutes, the same entity in
two fields, meters and inverter status not connected, the power sensor balance and measured vs set battery capacity –
and the problems of the last 7 days. **Check again** reruns them.

#### Battery replaced or extended

After replacing the battery or adding modules, open **Inverter and battery**, enter the new capacity and tap
**Battery changed today**. From that day eManager measures capacity and battery health from scratch; earlier days keep
the figures they had.

#### Exact cost: the inverter's energy meters

Without meters, eManager works out grid import and export from house use, solar and the change in battery %.
That ignores inverter and battery losses, so costs come out **about 5–10% low**. Add the inverter's daily counters in
**Devices → Inverter and battery → Energy meters**: *grid import today* and *grid export today* (on a Solis over
ESPHome, for example `…pobor_z_sieci_dzisiaj` and `…oddanie_do_sieci_dzisiaj`). eManager then takes import and export
for every half-hour from the meters, and History notes which days come from the meter.

#### Main fuse

Enter your main fuse (for example 100 A) in **Devices → Electricity tariff**. The **Now** tab then shows the load on
your connection in amps, in both directions (exporting loads the fuse too). The bar turns orange from 80% and red from 95%.

**When the main current sensor (CT) stops reading**, eManager can't see how much the house takes, so in Control it limits everything it can:

| Device | What happens |
|---|---|
| Car | At most 6 A, or it waits if even that might not fit next to your home's highest usual use and a charging battery. A second car waits. |
| Hot water (Eddi) | Grid heating stops after 2 minutes. Surplus sun keeps going to water, because the Eddi has its own sensor. |
| Battery | After 5 minutes (10 if the reading is stuck rather than missing) the charge current is lowered, but only if full power might not fit. Charge hours stored in the inverter are not touched. |
| Heat pump | In Smart mode it gives up extra heating. It is never switched off. |

You get one warning on screen and one phone message, then a note when readings are back. Normal settings return after 5 minutes of good readings.

It can't limit the house itself, or the battery if the whole inverter stops answering: a Solis then keeps charging in the hours stored inside it, at the current set earlier. Inverters without a charge power setting in Home Assistant can't be lowered either. Your fuse is always the real protection, so set battery power and car current so that they normally fit together.

**When the panels' power stops being read by day**, the Now tab shows a dash instead of 0 W and eManager starts nothing on surplus sun. After 15 minutes you get one phone message (once a day at most), then a note when the reading is back. At night, with the sun below about 3°, a missing reading is normal for many inverters, so nothing is sent.

#### Inverter and battery on the Now tab

Under the connection load, the **Now** tab shows what your inverter and battery are doing, live and read-only:
**inverter load** (AC power against the most your inverter delivers, set in Devices; bar orange from 80%, red from 95%), with the direction below it: *supplies 2.10 kW* when it feeds the house
and the grid, *takes from the grid 90 W* when it draws power, and the backup output in brackets when something is running on it,
**inverter temperature**, **voltage**, **current** (charging / discharging / idle) and
**health (SoH)**. The temperature of one or two batteries is on the **Battery** tile. Only the readings you have connected are shown. Connect *Inverter AC output power* and *Inverter
temperature* (and *Backup output power*, if you use that output) in **Devices → Inverter and battery**; without the AC power sensor the load is estimated and marked so.
Without an inverter limit the tile shows the power only.

#### EV charger over OCPP (local, no cloud)

Chargers that speak OCPP 1.6J, including the Zaptec Go and Go 2 in "OCPP Native" mode, can talk directly to Home
Assistant instead of the maker's cloud:

1. In **Settings → Marketplace**, install the **OCPP** integration, then add it in **Settings → Devices & services**. It runs an OCPP
   server inside Home Assistant (by default on port 9000). The **charge point identity** you enter becomes the start
   of every entity name, for example `zaptec` gives `sensor.zaptec_power_active_import`.
2. Point the charger at `ws://<Home Assistant IP>:9000`. On a Zaptec, OCPP Native is switched on once in the Zaptec
   Portal, usually by the installer. After that the charger no longer shows in the Zaptec app.
3. In eManager the charger appears under **Found in your home** as **OCPP – local**. One tap adds power, status,
   session energy, the **charging current limit** and the **start / pause** switch. The last two are only read in
   advisor mode. They are what control mode will use later.

Two things to set up while you are at it: keep the charger on your home Wi-Fi or Ethernet (not only the built-in
mobile data), so it can reach Home Assistant; and ask the installer to set the charger's own fallback schedule
or limit, so it behaves sensibly if Home Assistant is ever offline.

Every entity field has a **search box**. Type a few words, for example `eddi power`.

---

## 5. Power signs: charging, discharging, import, export

Integrations disagree about signs. Some report battery charging as **+**, others as **−**. The same goes for grid
import and export. **You don't need to know which one yours uses.** eManager works it out itself:

1. **With both battery and grid power:** it picks the signs that make the energy balance add up best.
   The rule is *solar + grid import = house + battery charging*. The readings aren't taken at exactly the same
   moment, so a gap of a few hundred watts is normal – for example at 01:00, when the battery starts charging.
   After three clear readings at higher power it remembers your sensors' convention and uses it from then on; at
   low power (night trickle) the direction of the battery % decides. The *Readings don't add up* warning appears
   only if the gap lasts about 30 seconds.
2. **With only one of them:** it uses whether the battery % is rising or falling.
3. **With neither:** the diagram shows an **approximate** flow, marked **≈**, based on the battery % trend.

Internally, and on the diagram, eManager always shows:

| Value | Meaning |
|---|---|
| Battery "charging / ładowanie" | energy going **into** the battery |
| Battery "discharging / rozładowanie" | energy coming **out of** the battery |
| Grid "importing / pobór" | buying from the grid |
| Grid "exporting / oddawanie" | selling to the grid |

**How to check:** under the diagram, eManager shows

- ✓ **Readings add up / Odczyty się zgadzają (difference X W)**. The small difference is inverter losses
  (usually 50–200 W).
- ⚠ **Readings don't add up / Odczyty się nie zgadzają**. One of the sensors is wrong, for example a daily-energy
  sensor (kWh) picked instead of power (W).

*Worked example (night, cheap rate):* solar 0 W, house 320 W, battery −1,087 W, grid −1,527 W.
eManager reads this as **charging 1,087 W** and **importing 1,527 W**: 0 + 1,527 ≈ 320 + 1,087, plus 120 W
of losses. ✓

---

## 5a. How eManager knows what the battery is doing, and the battery watchdog

eManager looks at the battery in two independent ways:

| What | Where it comes from | Shown as |
|---|---|---|
| **What the inverter is set to do** | the inverter's settings (TOU window, charge current, modes), read every 30 min | the hero chip on **Now**, e.g. *Inverter: grid charging – as planned* or *Inverter: normal – plan: grid charging* (orange) |
| **What the battery is actually doing** | live **battery power** (or, without that sensor, whether the battery % is rising or falling) | the **Energy now** diagram; the **Inverter status** chip (raw text from your integration, e.g. *Normalna Praca (Generating)*), if you connect it in the Inverter card |

**Battery watchdog.** Every minute, even when nobody has the app open, eManager compares what the battery is
actually doing with the plan for the current half-hour. If it doesn't match for **3 minutes in a row**, you get:

- a red banner at the top of the app, e.g. *The battery is discharging although the plan says charge from the
  grid – since 03:52 (battery 1.2 kW).*
- an entry in the log;
- `sensor.emanager_alarm` = `problem`. Use it for a phone notification in a Home Assistant automation.

What counts as a problem:

| Plan for now | Problem when |
|---|---|
| charge from grid | the battery is **discharging** (more than 200 W), unless it is already about full (≥ 97 %) |
| hold | the battery is **discharging** |
| normal / hold | the battery is **charging from the grid** (more than the solar can explain) |

The alarm clears by itself when things return to normal. With battery and grid power sensors connected, the
check is exact. Without them it relies on the battery % trend, which is slower but still catches a battery
draining when it should be charging.

---

## 6. Solar forecast: with an API key or without

eManager recognises each source by its **data**, not its name, so it works with Polish or English entity names.

| Source | API key | What eManager uses |
|---|---|---|
| **Solcast PV Forecast** (Marketplace) | yes, free for homes | half-hourly forecast + **P10–P90 range** (a worse and a better day) |
| **Open-Meteo Solar Forecast** (Marketplace) | no | hourly / 15-minute forecast |
| **Forecast.Solar** (built into HA) | no | hourly figures via a read-only action; on older HA versions only the daily total |
| your own template / any daily-total sensor | – | the figures, or the daily total spread over the day with eManager's sun model |
| **none added** | no | cloud cover from the weather entity (Met Éireann, Met.no…), only until you add a forecast |

eManager uses **only the solar forecasts added in Devices**. Cloud cover is never mixed in with them. If a forecast stops
giving data, eManager uses the earlier forecast it saved from it; after that it plans those hours without sun and shows a warning.

Each source is recorded separately and compared with what your panels actually produced. Once every source has **7 sunny
days** to compare, eManager blends them if you added more than one, or uses a single one if the blend was not more accurate.
Results are on **Learning → Technical details**.

**What eManager learns, and when it may change the plan.** Nothing it learns counts until two things are true: there are
enough days to compare, and on past days the correction really made the error smaller. Each day is checked with what the
*other* days taught, never with itself. After that, the more days, the stronger the correction.

| What | Needs | Until then |
|---|---|---|
| **Sun** | 7 sunny days with a saved forecast (full effect from 14). Cloudy days are learned separately, also from 7 | the forecast as it is, with the range from its source |
| **House use, hour by hour** | 7 days, best from 28 | the plain average of your days |
| **Charging power and slowing down near full** | 5 nights out of the last 3 weeks | the values from settings |
| **The inverter's own use** | 5 evenings out of the last 3 weeks when only the battery powers the house | not counted |
| **Battery efficiency** | 4 charges and 4 discharges of at least 25 % points | a typical 95 % each way |

- A day is *sunny* when the forecast promised at least 40 % of what your panels give on the best days at that time of year.
  Only days from the last 60 days, or from around the same date a year ago, are compared: June says nothing about December.
- eManager lowers a forecast that promises too much. It **never raises** one: if the extra sun didn't come, the battery
  would run short in the expensive hours.
- Days with the panels off, gaps in the meter readings, a different panel size or a different forecast entity teach nothing.
- Forecasts and measurements are kept for 400 days in one small file, saved once a day and included in the backup. If the file is damaged,
  eManager sends you a failure notification, plans without corrections and starts again from the days Home Assistant still has.

---

## 7. Tariff / *Taryfa prądu*

- **In use now:** the top of the form, and the Tariff card in Devices, show the tariff eManager is using (for example
  *Tariff G13 (three zones)*, with *rates changed* if you edited them). A plan you picked but haven't saved yet is
  shown separately until you press **Save**.
- **Prices from Home Assistant first.** The form looks for tariff integrations in Home Assistant by integration (not
  by entity names) and offers **Connect**:
  - **Octopus Energy** (BottlecapDave): real half-hourly import prices for today and tomorrow, ideal for **Agile**;
    the export rates too, when you have them. These entities are often disabled by default in the Octopus
    integration – enable them under the integration's entities if you don't see them.
  - **Prices for today and tomorrow:** RCE (PSE), Nord Pool, ENTSO-e, EPEX Spot, Energi Data Service and Energy Hub
    Poland (dynamic). Market prices exclude network charges – add them as a **Surcharge**. Other integrations with
    future prices are found by the shape of their data and listed last. (Nord Pool built into Home Assistant gives
    prices only through an action, so it isn't listed.)
  - **Tariff zones from Energy Hub Poland** (G11, G12, G12w, G13): zone hours from the integration's settings, zone
    prices from its entity, refreshed every hour – nothing to type.
  Beyond the dates the integration covers, the plan uses your rate rows as a fallback.
- **Nothing found:** the form says so, copies the hours of the inverter's TOU plan into the rate rows (Deye/Sunsynk
  programs, or the charge window) and leaves the prices for you to enter from your bill. **Times from the inverter**
  does the same on demand.
- **Hours templates:** UK (Economy 7/10, Power NI, Octopus Go / Intelligent Go / Cosy / Flux) and Poland (G11, G12,
  G12w, G13) fill only the zone hours, cheap window and currency – **no prices**; enter yours from your bill.
  Bands with the same hours (and days) as before keep your prices. Zone
  hours can differ between network operators. The plans for your country are listed first.
- **When / Kiedy:** each rate can apply every day, on working days only, or at weekends and public holidays only,
  and all year, in summer (Apr–Sep) or in winter (Oct–Mar) – as G12w and G13 need. Turn it on with *Different
  prices at weekends or by season*. Public holidays follow your country (UK and Poland).
- A rate without a price can't be saved, and every half-hour of every kind of day must have a price.
- **Rates:** add one row per price period. A period may cross midnight (e.g. `08:00–01:00`). The rows must
  cover the whole day.
- **Cheap window / Tanie okno:** filled in **automatically** from the cheapest working-day rate of the current season.
  Neighbouring rows with the same price are joined; the longest run wins.
- **Export / Eksport:** pence per kWh for exported energy.
- **Currency:** choose **£ (GBP) / € (EUR) / zł (PLN) / $ (USD)**. Every amount in the app, the change log and the
  published sensors uses it. You still enter prices in the **minor unit** (pence / cents / grosze).
- **Standing charge / Opłata stała:** pence per day, from your bill. It is only added to the day's cost and does
  not affect the plan.

### Prices that aren't published yet

For half-hourly tariffs such as Agile, the tariff form has the switch **Forecast prices that aren't published yet** (off by default). Tomorrow's prices
usually appear in the afternoon. Until then eManager works them out from **your own tariff's past prices**, which it records itself; nothing is
downloaded. It needs 14 days of prices. Forecast prices are marked on the Plan, a real price always replaces them, and the forecast is used only while it
has been closer than a plain average. The **Learning** tab shows how far off it was.

### Comparing tariffs / *Inna taryfa na Twoich dniach*

**Reports → Another tariff on your days.** Add up to 6 tariffs with their hours and prices, from a template or from your current one. eManager replays up to 28 of
your home's last full days with each of them: same battery, sun, car and hot water, and the same planner that runs live. You see the monthly
amount, how certain the difference is, and every day when you tap a tariff. Your current tariff is calculated in the same way, so it can differ
slightly from your bill. It is only a comparison and changes nothing. At least 3 full days are needed; from 14 the result is steadier.

### Whole year: what if / *Cały rok*

**Reports → Whole year: what if.** Check a bigger battery, more panels, a car, a heat pump or another tariff before paying for it. An empty field means no change.
Months with your real readings are used as they are; the rest follow from your location and a typical year, and the card says how many months are
real. With the price entered it also gives the payback time. It is an estimate at today's prices, not a quote.

---

## 8. What the numbers mean

| Where | Number | How it is worked out |
|---|---|---|
| Now → **Electricity cost today** | **£ so far** | from midnight to the last half-hour: grid import × the price at that time − export × export price, rebuilt from inverter readings (solar, house use, battery %) |
| | **Whole day (forecast)** | cost so far + eManager's plan for the rest of today + the standing charge |
| | **Now: paying about X an hour** | live, every 5 s: power from the grid × today's price at this moment (or earnings when exporting) |
| | **Tomorrow (forecast)** | eManager's plan for the whole of tomorrow + the standing charge |
| | Imported / exported | kWh from midnight, from the same calculation |
| Now → **Saving / Oszczędność** | £ over 48 h | expected cost with your current inverter settings − expected cost with eManager's plan |
| **Tonight / Dziś w nocy** | Charging to X % | how full the cheap-rate charge should be, given tomorrow's forecast |
| | **Battery tomorrow with sun** | the highest battery level the plan reaches tomorrow before the next grid charge; the same figure as in the *Next 24 hours* chart |
| Details → **Tonight** | **Tomorrow the sun alone will add X %** | solar left over after the house's own use, half-hour by half-hour, as a % of the battery (range = worse / better day) |
| Plan → **Electricity cost** | £ over 48 h | grid import × price − export × export price for the plan shown, with the most likely weather, without the standing charge |
| Details → ways compared | **Average** and **Bad day** | the 48 h cost averaged over many likely versions of the weather and use, and over the 20% most expensive ones; that is why it differs from the amount in Plan |
| | **Battery by morning** | battery % when the cheap window ends, with the most likely weather |
| **Oil lasts / Olej wystarczy na** | days | from 3 days of data: average daily use; from 10 days: a model using the temperature forecast |

The cost is an **estimate from inverter readings**. A smart meter can differ by a few percent, because of
inverter losses and meter rounding.

---

### Day review / *Ocena dnia*

Every morning eManager grades the day that has just ended, on the **Learning** tab. It replays the day with the weather and use that
really happened and compares the real cost with a perfect plan that knew them in advance. The card says how many pence more the day cost
and names the biggest reason: less or more sun than forecast, different house use, the right total at the wrong hours, or a battery that
worked differently from the plan. Tap a day to see an earlier one. The grade compares the loss with what the day's power would have cost
without solar and battery: under 3% very good, under 8% good, under 15% fair.

## 8a. The risk attitudes compared, and choosing one yourself

**Details** shows the three risk attitudes from Settings side by side for the same night, plus your current inverter settings:

| Attitude | Battery in the morning |
|---|---|
| Bold | the level that works out cheapest on average, with no extra reserve |
| Balanced | the same, plus a third of what is missing for a dull day |
| Cautious | enough for the battery to last until the next cheap power on a dull, busy day |

For each one you see the level in the morning, the average cost over many possible kinds of weather, and the cost if the day turns out
dull. Cautious is never below Balanced, and Balanced never below Bold. All three can also come out the same: when the cheapest plan
already covers a dull day, when the battery is full, or when cheap and dear power cost nearly the same, so a reserve would only lose money.

To find the cheapest level eManager compares several ways of running the battery: a plan for the expected, the dull and the sunny day, no
grid charging, charging only to part of the battery, and ending the charge window early. Each is costed for three named days and for 24
more realistic futures drawn from the forecasts' typical errors, with the wear of every inverter write and of the battery as a small cost.

On tariffs with several cheap periods a day there is no single morning level. There the attitude decides how much the dearest 20% of
futures count when eManager picks the charging hours.

**Leave room for the sun.** eManager prices levels between 50% and 95% in many possible kinds of weather and usage. It takes the highest
one that costs practically the same as the cheapest, so the battery keeps as much reserve as it can for free. It pays when surplus sun is
worth less in the grid or in the hot water than the cheap power you would not need to buy the next night.

**Sun for the hot water.** With a temperature sensor on the cylinder eManager works out how much more sun the water can take today. It learns
how many kWh one degree needs and at what temperature your heater stops by itself, from normal heating. Sun beyond that is valued at the export
price, and the Now tab warns you when much of it is likely to be left over.

**Use the battery earlier.** Inside its charge window the inverter does not take energy out of the battery, so
with a full battery at 06:00 the house still draws from the grid until 08:00. eManager costs ending the window
early as its own option. In winter it almost never wins: battery energy is worth the day rate later, more than
the night rate it would replace. On a sunny spring or summer day, a battery that is full before the sun comes up
would push solar out to the grid at the export price; using it first leaves room for that solar, and then the
option can win. eManager then suggests the shorter window (for example *01:00–08:00 → 01:00–06:00*), and puts
the full window back on a night when it needs it again.

**Choosing one yourself:** pick it in **Settings → Mode**, or open **How to set this** under it. It shows which inverter settings would need changing (for example *TOU charge current
50 → 0*). eManager never changes the inverter itself, so you, your inverter app or your automation stay in
control.

### Risk attitude / *Nastawienie do ryzyka*

**Settings → Mode → Inverter and battery → Risk attitude** sets how much reserve the battery keeps for a worse day:

| Setting | What it does |
|---|---|
| **Automatic** (recommended) | every night eManager replays your recent days with each of the three attitudes and uses the one that would have cost least |
| **Cautious** | charges enough at night for the battery to last until the next cheap power on a dull, busy day too |
| **Balanced** | charges what works out cheapest on average and adds a third of that reserve |
| **Bold** | charges only what works out cheapest on average; on a dull day it buys dear power more often |

A reserve costs money on average, because on most days part of it is not needed. Details shows how much. A change takes effect at the
next calculation, which starts right away; the inverter itself changes once two calculations in a row agree.

### Inverter memory: Automatic or Protect / *Pamięć falownika*

Some inverters keep their charge hours in memory that wears out with every write. The choice is there for every inverter eManager controls. Solis owners report limits from 10,000 to 100,000 writes, and SolaX
confirms that the charge times wear the memory. Moving those hours several times a day saves money only on a tariff with several cheap periods (Cosy,
Agile), so on such a tariff the battery card in **Settings → Mode** lets you choose:

- **Automatic** (the default). eManager always picks the cheapest setting, whatever the number of writes. The battery charges in every worthwhile period and the
  inverter gets new hours several times a day. Loop protection watches over it (section on Control mode): when settings change too often or keep going back and
  forth, the usual cheap hours go back in for 24 hours and your phones are told.
- **Protect.** You choose how many values a day eManager may write: *as few as possible*, 8, 12 or 20. When the limit is used up, eManager puts the usual cheap hours
  back and leaves them alone until midnight. With *as few as possible* the battery charges from the grid only in the main cheap period.

In simulation *Automatic* wrote about 9 to 18 values a day on Cosy and 20 to 32 on Agile. With a memory that takes 10,000 to 100,000 writes, 30 values a day
mean roughly 1 to 9 years, and 13 a day roughly 2 to 21 years.

After three full days the card shows what moving the hours would have saved on your own days, how many writes it would need and how long the memory would last
at that rate. If it saves nothing, the card says so. If the maker gives no limit, eManager treats the memory as limited. GivEnergy, Deye and Sunsynk are reported to
take about a million writes, so *Automatic* is usually fine there; for single-phase Deye and Sunsynk the maker's service gave conflicting answers, so *Protect* is there too.
Inverters with their own controls (every brand except Solis and SolaX) can go a few writes over the limit, because the start and end of charging must reach them on time.

**How the plan is made when writes need no saving** (*Automatic*). Every charging hour is tested against
25 versions of the weather and your usage at once, and eManager picks what is cheapest on average. On the Details tab this is *Plan for every weather*. With
*Protect*, with a wish for the battery level, a storm reserve or battery selling, the plan is made the earlier way, from a typical, a dull and a sunny day. GivEnergy and the Deye and
Sunsynk time programs also let the battery wait at its target until the charge hours end, so it is still full when dear hours start; the plan uses that only there.

Some changes are never blocked by this choice: a full battery at a time you asked for, the storm reserve, holding the battery while the car charges, and
selling. The extra Intelligent Go hours are used with either choice; with *Protect* within the daily limit (8 for *as few as possible*). During the 24 hours after a loop
the usual cheap hours stay whatever you asked for.

## 8b. Your intentions / *Twoje zamiary*

On the **Plan** tab. No forecast can guess these, so you say them:

- **Away from home:** the plan expects low use and doesn't heat water from the grid. The days away don't spoil the usage forecast.
- **Battery charged by a time:** once or every day, to the percentage you choose. eManager finds the cheapest hours that make it in time and
  shows the extra cost, or says how full it will really be. Outside the cheap rate only *Control* carries it out.
- **Dishwasher, washing machine, tumble dryer:** for every possible start eManager replays the whole plan and shows what that run really adds to
  the bill. It never switches the machine on; it sends a message at the planned time, if notifications are on.

---

## 9. Why the numbers can differ from other apps

Different apps answer slightly different questions. Before comparing, check three things:

| Check | eManager |
|---|---|
| **Which period?** | "so far" = midnight to the last full half-hour; "whole day" = so far + the plan for the rest of today |
| **Standing charge included?** | only in "whole day" and "tomorrow", and only if you enter it in the tariff |
| **Measured or forecast?** | "so far" is measured (inverter readings × your tariff); "whole day" and "tomorrow" are forecasts |

Small differences also come from **when** each value was last updated (eManager recalculates every 30
minutes, the diagram every 5 seconds) and from different usage forecasts.

---

## 10. Sensors for your dashboards and automations

Every sensor has the same English entity ID and attribute names for everyone, whatever the app language. The
display name follows the **Language** option in the add-on's configuration.

| Sensor | State | Useful attributes |
|---|---|---|
| `sensor.emanager_decision` | the chosen strategy (a stable key) | `label`, `reasons`, `expected_cost_p`, `plan_24h`, `pending_changes`, `solar_forecast_24h_kwh`, `use_forecast_24h_kwh`, `warnings` |
| `sensor.emanager_battery_now` | what the battery should do now | `label`, `target_pct`, `until`, `inverter_now`, `battery_pct` |
| `sensor.emanager_night_charge` | **tonight's charge target %** | `type` (full / partial / none), `start`, `end`, `from_grid_kwh`, `solar_tomorrow_kwh`, `solar_top_up_pct` |
| `sensor.emanager_savings_48h` | saving in pence (48 h) | – |
| `sensor.emanager_alarm` | `ok` or `problem` (battery watchdog) | `description`, `since`, `battery_w`, `plan` |
| `sensor.emanager_decision_history` | number of runs kept | `runs`: every run from the last 2 h (newest first) – battery %, inverter window and TOU current, chosen plan, cost of each option, planned changes and what was actually written |
| `sensor.emanager_last_inverter_change` | time of the last write | `changes`, `result`, `writes_today`, `details` |
| `sensor.emanager_inverter_writes_today` | writes to the inverter today (back to 0 at midnight) | `avg_7_days`, `avg_30_days`, `outside_emanager_today` |
| `sensor.emanager_inverter_writes_total` | all writes to the inverter since counting began | `counting_since`, `outside_emanager_total` |

The write counters count only the inverter, not the charger or the immersion heater. The change log on the Changes tab
keeps the last 500 entries; older entries are kept in `zapisy_archiwum.jsonl` in the add-on data folder, and the
counters keep every day, so nothing is lost.

**Older sensor names.** Until 0.38 eManager also publishes the earlier sensors with Polish IDs
(`sensor.emanager_decyzja`, `_teraz`, `_noc`, `_oszczednosc`, `_historia`, `_ostatnia_zmiana_falownika`). Move your
dashboards and automations to the names above; the old ones will then be removed.

eManager does not switch anything itself. If you want to act on its advice, for example by limiting the night
charge, build an automation on `sensor.emanager_night_charge` yourself, so the final decision stays with you.

---

## 10a. Phone notifications

**Devices → Phone notifications**: choose your phone (the `notify.mobile_app_…` service of the Home Assistant
app), tick what you want, and press **Send test**.

| Notification | When |
|---|---|
| Battery alarm | the watchdog sees the battery doing something other than the plan (once per alarm) |
| Evening plan | every evening at your chosen time: tonight's charge in the title, then the battery level at the start and end of the cheap hours, energy from the grid, tomorrow's sun and use, and the cost of today and tomorrow |
| Morning check | once a morning after the cheap window: whether the night went to plan, energy charged, any forced charging in the last 24 h, and today's sun, use and cost. ⚠ appears when the battery is more than 5 points below the plan, charged slower than usual or charged outside the cheap window |
| Oil below threshold | once a day (after 9:00) while the tank is below your threshold |
| Spare sun | sun is going, or will go, to the grid with the battery full: when to run the dishwasher or washing machine; once a day at most |
| Circuits | the fridge stopped, something always-on uses clearly more, or the oven was left on; once per event (needs *Home circuits*) |
| Weekly summary | Mondays at 8:00: cost of the last 7 full days, the cheapest and dearest day, sun, use, energy from and to the grid, and self-sufficiency |
| Calculation error | at most once a day |
| Changes eManager makes by itself | depends on **How often about automatic changes**: *every change straight away* (default), *grouped, at most hourly*, *daily summary* (at the evening time) or *only the important ones* (changes made outside eManager, many writes) |

**Failures are separate and always on.** When a meter, the panels or a charger stops giving readings, a device doesn't
accept commands, Control is paused by a safeguard, or export is cut short by a failure, the message goes out straight
away, whatever you switch off or group above. On Android it uses its own channel, *eManager alarm*, so you can give it
its own sound. If no phone is ticked, or none can be reached, the failure goes to Home Assistant's own notifications
(the bell). Only two alarms have their own switches: *the battery does something other than the plan* and *eManager
can't work out the plan*.

Notifications are the only thing eManager sends to Home Assistant apart from its own sensors. It can only call
`notify.*` services, never anything that controls a device.

## 11. Troubleshooting

| Message | What to do |
|---|---|
| **Welcome / Witaj w eManager** with steps left | connect the remaining steps (section 2) |
| "eManager is collecting usage history: X of 10 days" | wait; eManager keeps its own history, so nothing needs setting up |
| "Solar forecast entity … not found" | pick the right one in **Weather and solar forecast** (eManager no longer looks for one by itself) |
| Diagram shows **≈** | add Battery power and Grid power (section 4) |
| "Readings don't add up" | check you picked **power (W)** sensors, not daily energy (kWh) |
| An old error stays in History | **History → Clear errors and check again** |
| **The battery stays high / "eManager isn't doing anything"** | on a simple two-rate tariff in winter the best plan is close to a plain timer, and a high battery is stored cheap/solar energy, not waste — see **What to expect** at the top |

When asking for help, the **History → Log** with **Copy** is the most useful thing to send.

---

## 12. Safety and privacy

- **No writes by itself:** the HA client refuses every write except eManager's own `sensor.emanager_*`, logbook
  entries and notifications. The only exception is the **Apply** button: after you press it *and* confirm, it sets
  `number.*` / `input_number.*` values for the TOU window, TOU charge current and max discharge current – nothing
  else – and each write is traced (see *Tracing changes*). The other HA actions it calls only return data.
- **Everything stays on your Home Assistant:** history, forecasts and settings are in the add-on's private
  `/data` folder.
- The interface is only reachable through Home Assistant's own sign-in (sidebar / ingress).
