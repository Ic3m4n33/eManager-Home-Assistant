# Changelog

## 0.39.10
**The right time on the "A change is already planned" card**

- After a night stopped at 0 A, the card now says when your usual charge current really comes back: one minute after the cheap hours end, for example 08:01. It still showed the old time, 14 hours before the next charge.

## 0.39.9
**No false alarm when charging ends, and the usual charge current back right after the cheap hours**

- **The alarm "The battery is charging from the grid outside the plan" now waits for the same confirmation as the stop.** It could arrive a few minutes before eManager itself ended the charge. It still comes at once when the inverter refuses the change, and after 20 minutes at most when the charge doesn't end.
- **Charging ends within a few minutes however rarely the plan is recalculated.** Before, with a long interval it could run on until the next calculation.
- **After a night stopped at 0 A, your usual charge current returns one minute after the cheap hours end.** Before, it returned 14 hours before the next charge. Now a lost connection later in the day doesn't cost you the next night's charge.
- If the inverter can't be reached then, eManager keeps trying and tells you after 15 minutes. A 0 A that you set yourself stays.

## 0.39.8
**More detail in the evening, morning and Monday notifications**

- **The title now says the main thing,** such as "Tonight: charge to 80%", so you can read it without opening the notification. The details are on separate lines underneath.
- **Evening:** battery level at the start and end of the cheap hours, energy from the grid, the range of tomorrow's sun, and the cost of today and tomorrow.
- **Morning:** how the night compares with the plan, energy charged, and today's sun, use and cost.
- **Monday:** the cheapest and dearest day, sun, use, and energy from and to the grid.
- **No more false warnings in the morning.** The warning sign appeared whenever the battery wasn't full, even if the plan was to charge only part of it. Now it appears when the battery is below the plan, charged slowly or charged outside the cheap window.
- **The Monday message covers 7 full days.** Before, it added up only 6, so the cost was too low.
- When a reading or forecast is missing, or the plan is old, the message says so.

## 0.39.7
**Notifications in the language of the app**

- **Notifications could stay in Polish with the app in English.** They had their own saved language, which wasn't shown anywhere. Now they come in the language you last chose in the app. That covers failures and the test too.
- **It corrects itself after the update.** The first screen you open sets the language you see on it.
- **Send the evening message again:** a new button in Settings → Notifications. It uses tonight's current plan and your language, and doesn't replace the usual evening message.
- If the notification language can't be saved, you are told. Before, nothing appeared.

## 0.39.6
**Every risk attitude now plans the day its own way**

- **Cautious, Balanced and Bold gave the same plan.** They only weighed the bad day a little more or less, and that rarely changed the result. Now each has its own battery level for the morning:
  - **Cautious** charges enough to last until the next cheap power on a dull, busy day too.
  - **Balanced** charges what works out cheapest on average and adds a third of that reserve.
  - **Bold** charges only what works out cheapest on average.
- **A change takes effect at the next calculation.** Before, the old plan kept its priority after you changed the attitude.
- **Control really charges the reserve.** Before, it skipped every change that didn't save at least 10 p, and a reserve costs a little on average.
- **Details shows the three attitudes under the same names as in Settings,** with the morning level, the average cost and the cost of a dull day. When they come out the same, it says so.
- If the choice can't be saved, you are told. Before, nothing appeared.
- On tariffs with several cheap periods, Balanced now counts the dearest futures a little and Cautious more than before.

## 0.39.5
**No empty cards at night**

- **Surplus sun** leaves the Now tab after sunset and comes back in the morning when the panels start. At night, the list of where the sun went during the day is at the end of Details.
- **Hot water** stays on Now at night only while the water is heating or something isn't working.
- **New messages on the Hot water card:** no connection to the Eddi for 5 minutes (before, the card kept the last state), the Eddi isn't accepting commands, and the heater is on although eManager didn't start it.

**Details instead of Why**

- The *Why* tab and the button on Now are called *Details*. What is on the tab has not changed.

## 0.39.4
**Learning waits for enough data and has to prove itself**

- **The sun:** a forecast is corrected only after 7 sunny days to compare (before: 5 days of any kind). Cloudy and sunny days are learned separately, so a dark week no longer changes a sunny tomorrow. The forecast is still never raised.
- **House use:** the hourly correction starts after 7 days instead of 3 and looks at 28 days instead of 7.
- **The battery:** charging power and the slowdown near full need 5 nights instead of 3, efficiency 4 charges and 4 discharges instead of 2, and the inverter's own use 5 evenings instead of 3.
- **A correction counts only if it made the error smaller** on past days it did not learn from. Otherwise the plan uses the plain forecast, however many days there are.
- **Forecasts and measurements are kept for 400 days** (before: 3 weeks), so this winter's sunny days will help next winter. They are part of the backup.
- **Learning** says how many days there are, how many are needed and whether the correction is used.
- A damaged learning file no longer stops other saved data from loading. You get a failure notification, and learning starts again from the days Home Assistant still has.

**Tonight says why**

- **The battery card on Now** gives the reason in one sentence, then the charging hours, the battery level before charging, the energy from the grid, tomorrow's sun and the level the battery should reach with it. Every value stands right after its label.
- **Plan** compares the plan with your current settings in one line, with the level at the end of the charge. Before, it could say "70% instead of 73%", which was only the level after the first half-hour.
- **Why** has the rest: the saving, what a dull day would cost, the range of the sun forecast and the cheap hours.
- **Plan** no longer jumps when a new row appears under the exceptional hours.

## 0.39.3
**Failures always reach you**

- **Switching off or grouping messages about automatic changes no longer silences failures.** A lost meter, panels or charger, a device that refuses commands, Control paused by a safeguard and an export cut short by a failure are sent straight away. If you had *Automatic inverter changes* switched off, you will start getting failures after this update.
- **Without a phone, or when sending fails,** the failure goes to Home Assistant's own notifications (the bell).
- **Settings, Notifications** has a separate *Failures* block. Two alarms keep their own switches: the battery does something other than the plan, and eManager can't work out the plan. Your saved choices stay.
- On Android, failures use their own channel, *eManager alarm*, so they can have their own sound.

**The plan counts what the inverter uses itself**

- **A working inverter needs power of its own,** on top of the percentage losses. In one home this was about 140 W all evening, 1.5 to 2 kWh a day that the plan didn't see: the cost came out too low and the battery ran down sooner than planned. The plan now adds it whenever the inverter is working, and not when the battery rests at night.
- **It is measured in each home,** from evenings when only the battery powers the house, so it fits any inverter. It takes a battery power sensor and at least 3 evenings. Until then the plan counts as before, and *Settings, Inverter now* says so. If a sensor fails or the readings don't agree, the last good measurement stays.
- After the first measurement the expected cost goes up once, because it is closer to what you really pay.

**Fixed along the way**

- Failures of selling from the battery could wait for the summary or not be sent at all.
- A second, different failure of the same kind on the same day was skipped.
- When the inverter or Eddi refused a command, the message could say that the change was made.
- You are now told when the inverter doesn't accept the end of grid charging, or doesn't release the battery after the car has charged.
- Checked in simulation, not yet with a real phone.

## 0.39.2
**The plan weighs charging on both nights**

- **Both nights in the plan can charge to part of the battery.** Before, the plan compared "charge to 50 to 95% tonight" only together with a full charge the night after. That made it look dear, so with a sunny forecast the plan could show no grid charging for 48 hours, although charging both nights to about 60% was cheaper. The night after now gets its own level, and every option for tonight is compared with the same next night.
- **A cloudy day counts more.** When two plans cost about the same, the one that costs clearly less if the sun doesn't come wins, even if the other was already chosen. The *Bold* risk setting, which *Automatic* can choose, no longer ignores the bad day completely.
- Tariffs with several cheap periods, where eManager moves the charging hours, plan as before, except that *Bold* also counts the bad day a little.

**0 A only just before the cheap hours**

- **In Control, eManager now sets the grid charge current to 0 A about 20 minutes before the cheap hours**, on the newest forecast, and only when the plan needs no charging or enough is already in the battery. Before, it could do so 14 hours ahead: on 31 December it wrote 0 A at 11:06 for the night after. If eManager stops or the forecast changes in the meantime, the battery now simply charges as usual. In Monitor the advice still comes about 14 hours before.
- **During the night the battery keeps to the planned level.** The plan is recalculated all night, and the level could creep up step by step, from 50 to 100%. It now changes only when a new forecast makes a clear difference.

**The solar forecast is never raised**

- **A forecast that promises too much is still lowered, but one that promised too little for a few days is no longer raised.** After a week of dark days eManager turned 9.5 kWh for tomorrow into 13 and dropped the night charge. Learning still shows how much more sun there was than forecast.
- **Tonight** no longer says that the sun fills the battery when it will only top it up part of the way.

**Next 24 hours is back on Now**

- The chart that 0.38.0 removed is back in its old place: the battery level for every hour, the cheap hours underneath, and totals for solar, house use, grid and cost. It uses the same plan as the Plan tab, and an hour is marked as charging or selling even when that takes only half of it.

**Time and date fields**

- **On iPad and iPhone** time and date fields no longer run over the field beside them: Plan, tariff rates, tariff comparison, car and notifications.
- **On narrow phones** the clock icon no longer covers the minutes in the tariff rates.

## 0.39.1
**Night charging is back in the plan**

- **0 A no longer cancels the next nights.** When eManager had set the grid charge current to 0 A, the plan took it for your own setting for the whole 48 hours: the chart stayed flat and no charging was shown. 0 A is now only a pause for that night, and the plan weighs the next nights as usual, including charging to 50, 60, 70, 80, 85, 90, 95 or 100%.
- **A full battery in the cheap hours is left alone.** It rests by itself, so eManager no longer writes 0 A then. 0 A still stops charging below full, because the Solis has no target level of its own.
- **When two plans cost practically the same** (within 2p over 48 hours), eManager picks the one that loses less on a bad day.
- **Why** now counts battery wear when it says that a cheaper plan isn't worth changing to. Before, it could say that 17p would be left, above the 10p limit, and still not change.

## 0.39.0
**Plan and inverter writes**

- **Inverter memory, Automatic or Protect:** for every inverter eManager controls, on a tariff with several cheap periods. **Automatic is the default**: eManager always picks the cheapest setting, with no limit on writes. *Protect* lets you choose how many writes a day are allowed: as few as possible, 8, 12 or 20. Automatic wears the inverter's memory faster, so the card shows how long it would last by the reported limits and what moving the hours brings on your own days. Tariffs with one cheap period are unchanged.
- **Loop protection keeps the battery safe:** on a tariff with several cheap periods, when settings keep going back and forth or change 15 times within 6 hours, eManager puts the usual cheap hours back for 24 hours and tells your phones. The car, hot water and the fuse limit keep working. Before, Control switched off and the inverter was left with the last hours written. That still happens if the loop goes on.
- **Deye, Sunsynk, GivEnergy and other inverters with their own controls, on a tariff with several cheap periods:** the plan no longer assumes that the battery stands still for a whole cheap period or waits between periods, because these inverters don't do that. It now charges in every cheap period that pays off. In simulation this was 2 to 4p a day cheaper; not yet checked on a real inverter.
- **Plan for every weather, on tariffs with several cheap periods:** eManager now tests every charging hour against 25 versions of the weather and your usage at once and picks what is cheapest on average, instead of fitting the plan to one forecast. On GivEnergy, Deye and Sunsynk the battery can also wait full for the dear hours. It works with *Automatic* (the default). When you have set a wish for the battery, a storm reserve or selling, the earlier way of planning is used. The Why tab says when it was chosen.
- **Steadier usage forecast:** it now learns from up to 28 days, with recent days counting more and weekends kept apart.
- **Octopus Power Down:** eManager can join every session for you. The switch is off until you turn it on, and if joining fails you are told.
- **Two inverters:** a second Deye, Sunsynk or other inverter through Solarman is now set together with the main one. Before, it was only counted in the plan.

**More inverters**

- **Control and readings:** LuxPower / EG4, Growatt (local), Victron ESS, Fronius GEN24, Tesla Powerwall over the internet, Enphase IQ Battery, AlphaESS (local), Anker SOLIX X1, Canadian Solar EP Cube and Hanchu. Selling from the battery works on all of them except Tesla and Enphase, which offer no such command.
- **Readings only:** Growatt cloud, AlphaESS cloud, Fox ESS cloud and Kostal Plenticore. The card says why eManager doesn't control them.
- **Recognised by the integration,** whatever the entities are called and in any language. A home with only a Tesla car isn't taken for a home with a Powerwall.
- **Your settings come back:** on inverters that charge on command eManager restores the earlier settings after the charge, when the plan changes, when you leave Control and when the add-on stops. Until the cheap hours end a charged battery doesn't feed the car.
- Checked in simulation, not on real inverters.

**Paid grid events: Axle Energy (Great Britain)**

- Axle pays for what your battery exports in announced hours. After you add it in Devices, eManager shows the events and does nothing else until you choose who exports: **eManager** (Self-Dispatch) or **Axle** (Events Only).
- **eManager exports:** the plan charges the battery beforehand, the export stops at the battery level you set, and the inverter gets its earlier settings back.
- **Axle exports:** eManager doesn't touch the inverter from 10 minutes before the event to 30 minutes after it.
- The car, immersion and heat pump don't start by themselves during an event. If Axle, the grid meter or the battery reading fails, eManager doesn't start, or stops, and tells you.
- On inverters that can't sell to the grid you get the reason, and nothing is written to them.
- Checked in simulation, not with a real Axle event.

**Zaptec**

- **Zaptec Go / Go 2 through the Zaptec cloud** can now be controlled, not only read: pause, resume and current, in Comfort and Smart mode. The current goes up at most every 15 minutes, as Zaptec recommends, and down at once when the main fuse needs it.
- **The same Zaptec over OCPP and the cloud:** eManager recognises it, and only OCPP controls and counts it.
- **When a car charger stops answering**, over the cloud or OCPP, the home battery doesn't feed the car, battery charging makes room on the main fuse, and you get a notification.
- **OCPP:** when the charger refuses a current change, you are told, and eManager retries every 5 minutes instead of every minute.
- After the update a Zaptec that was only read isn't controlled until you switch on the EV charger in Settings, Mode.
- Checked in simulation, not on a real Zaptec.

**Charging the car from surplus sun, all chargers controlled by current**

- **Three-phase cars take only what the panels give.** Before, they were counted as one phase, so they could take up to three times more, from the battery or the grid. eManager recognises the phases from the charging power. Until it knows, the car gets the lowest current for a few minutes. Three phases need at least 4.1 kW of surplus.
- **Chargers controlled over the internet:** the power reading comes late, so after each change eManager waits for its effect before it raises the current again.

## 0.38.2
**A removed device is gone everywhere, at once**

- **Reports, Where the electricity goes:** a circuit you untick disappears from every day, past days included. Electricity that no other circuit covers goes back to *Rest of the house*, so each day still adds up. Days saved by 0.38.0 and 0.38.1 are corrected by the update itself. Tick the circuit again and its history is back.
- **Power and daily counter of one circuit:** only the power sensor is suggested now. Tick one and the other is unticked, keeping its name. If both were ticked before, they are counted once and Devices says so.
- **Any device added, renamed or removed:** the plan, warnings and notifications are recalculated straight away instead of at the next half hour.
- **Removed or replaced car charger (Zappi, Ohme, Wallbox, Hypervolt):** it gets back the settings it had before eManager. "Charge now" doesn't stay behind.
- **Removed immersion diverter:** its last state and the learnt tank size are forgotten.
- **Removed circuits:** measured dishwasher and washing machine runs are no longer used in the cheapest-hour hint.

**Texts about the sun are true at night too**

- **Surplus sun and Hot water on Now:** when the panels give no power, the cards say so. Before, they said that the house was using everything the panels give, or that there wasn't enough sun above the house load.
- **No reading from the panels:** by day it is no longer shown as 0 W or as a lack of sun. Now shows a dash and says that the reading is missing and what to check. Nothing starts on surplus sun until it is back, as before. At night, when many inverters sleep, no warning is shown.
- **Phone message when the panels stop being read by day:** after 15 minutes, once a day at most, with what to check, and a short note when the reading is back. The other tabs show it at the top of the screen.
- **Messages about the immersion** give the same true reason when it stops.

## 0.38.1
**Information that 0.38.0 removed is back**

- **Energy picture on Now:** the amounts are shown again, in the sentence above the house, on the house itself and in the battery tile: how much the battery gets and how much goes where.
- **Tonight is on Now again:** when the inverter charges the battery, the battery level before charging and how much sun is expected tomorrow, with the energy going into the battery and when it will be full.
- **Also back on Now:** live power in Hot water, the last inverter change, and power imported and exported today.
- **Why:** what the plan gains and what a bad day would cost.
- **Learning:** today's use in kWh next to a typical day, solar and use on today's chart, and the approach picked by auto-tuning.
- **Reports and Settings:** the cost of today, and the current reading next to each entity.


## 0.38.0
**One decision about surplus sun, safer car charging**

- **Work modes for the car and hot water:** *Comfort*, *Smart* and *Manual*. Settings says for each one what it does, where the power comes from and what it will never do. Neither automatic mode uses the home battery, starts during a battery sale or exceeds the main fuse.
- **The car is in the plan:** say how much it needs and by what time, and eManager picks the cheapest half-hours. The Plan tab shows the hours, energy and cost, and warns when there isn't enough time. You can set a minimum level that is always charged from the grid; above it the car charges only from the sun or from unusually cheap power.
- **Hot water in Comfort:** when the water is too cool, an Eddi with a temperature sensor heats it in the cheap hours.
- **Battery or car:** choose the battery level from which surplus sun goes to the car first, or leave it to eManager.
- **A card for each device:** in Settings → Mode the battery, car charger, hot water, heat pump, surplus sun and selling each have their own card, with their own settings on it.
- **Each fact in one place:** the same information no longer appears on several tabs.
- **Eddi on a day with passing clouds:** after a cloud the immersion comes back in about 5 minutes instead of 15, so less sun goes to the grid. When it stops, the notification says why in numbers: how much the sun was giving, what the home was using and which circuit used most.
- **Smart car mode on a one-price tariff:** when power costs the same all day there are no cheap hours to wait for, so the car now charges at any hour instead of never starting.
- **Comfort car mode takes spare sun:** when the home battery can't be held outside the cheap window, the car waits for cheap hours as before, but now uses the sun that would go to the grid in the meantime.
- **An empty home battery no longer holds the car up:** a battery at its reserve can't feed the car, so the car may charge then without any change to the inverter, also in homes where eManager can't hold the battery.
- **Same price, better hour:** when several hours cost the same, the car takes those in which the home battery is empty anyway, so in the evening the battery still runs the home. If you press *Charge now* and your inverter can't hold the battery, the Now tab says that some power may come from it.
- **Main fuse with a stuck meter:** when the grid reading stops while the car charges, eManager notices that the car takes more than is coming in and keeps counting the rest of the house. If the readings stand still when the battery is due to charge, the car leaves room for the battery too.
- **Main fuse when readings stop or go missing:** the car drops to the smallest current (6 A) at once, and waits if even that would not fit next to your home's highest usual use and a charging battery. On a meter that normally refreshes every minute, a stuck reading is noticed after about 3 minutes instead of 6.
- **Main current sensor (CT) lost: everything steps back, not just the car.** The car goes to 6 A or waits, grid heating of water stops after 2 minutes, the heat pump gives up its extra heating, and after 5 to 10 minutes the battery's charge current is lowered if full power might not fit on the main fuse. Charge hours stored in the inverter stay as they are. Everything returns once readings have been steady for 5 minutes. A short dropout changes no inverter settings.
- **You are told when the main CT stops reading:** one warning on screen and one phone message saying since when, what is limited and what to check, and a short note when readings return.
- **Electricity prices stop arriving:** the plan keeps the prices already published, then uses the rates you typed in, or the average of recent days if you typed none. It says so on Now and sends one message a day. Before, the plan stopped with an error.
- **Your home's own peak:** the room kept for the house on the main fuse comes from its history, not a fixed 2.5 kW.
- **Battery wear in every plan:** if you left the battery price empty, the plan now counts an estimate of 1p for every kWh in or out, so the battery isn't cycled or sold from for less than that. It also counts when surplus sun is shared out. Enter your own price and cycles, or 0 to switch it off. The figure in use is under Devices, in *Inverter now*.
- **Battery charging power:** if you left it empty, eManager now measures it from recent nights instead of assuming 3.2 kW.
- **Car plan:** if the car gets no grid power because the inverter can't hold the house battery, the Plan tab says so and what you can do.
- **Loop protection** no longer mistakes holding the battery for the car for a loop. If Control ever switches itself off, the car charger is left at a current that is safe for the main fuse.
- **The car never charges from the home battery in cheap hours, on every inverter:** Huawei, Sigenergy and SolarEdge used to go back to normal work once the battery reached its target, so it could then feed the car while power was still cheap. Now the battery stands still until the cheap hours end, and your own settings come back afterwards. On GivEnergy, Deye and Sunsynk the charge window covers all the cheap hours when eManager controls a car or hot water. If the battery gives power anyway, the car waits.
- **Switching Control off** on Huawei, Sigenergy and SolarEdge while the battery is charging now hands the inverter back at once.
- **Holding the battery for the car** no longer runs out of its daily limit on tariffs where the charge window is moved several times a day.
- **Faster planning:** the 48-hour plan is worked out in about 40% less time, with the same result.
- **First setup asks for your tariff:** the example prices are no longer taken for yours.
- **Surplus sun:** every minute eManager works out where each watt comes from and goes to, then compares in pence where surplus sun is worth most: the battery, the car, hot water or the grid. It explains the choice in a full sentence on Now. It starts in Trial, where it only shows what it would choose; switch it to Decides in Settings → Mode to let the car and the Eddi follow it. You can also put the car or the water first.
- **Heat pump control: Panasonic through HeishaMon:** choose Comfort in Settings → Mode (the pump does its own thing), Smart (the pump's work moves to cheaper hours) or Manual (you set it yourself). You choose the lowest house and hot water temperatures; eManager never switches the pump off and always puts your settings back. It finds the control entities itself, also after you rename them. Until you choose a mode it stays in Comfort.
- **More heat pumps:** Mitsubishi Ecodan, Vaillant, Daikin Altherma, Samsung, Viessmann, Grant, Bosch / Worcester / Buderus, LG, NIBE, Midea, Hitachi, Stiebel Eltron and Alpha Innotec / Novelan are recognised by their Home Assistant integration, with their readings filled in. They get the same three work modes as Panasonic, wherever the integration lets the temperature be changed safely. Where it doesn't, the pump's card says which part is only read and why. The full list is in the documentation.
- **The heat pump is in the plan:** for every half hour eManager works out what one more kWh really costs your home: bought from the grid, taken from the battery or not sold. In Smart mode the pump uses less when power is dear and stores a little heat when it is much cheaper than right after. When the battery lasts until the cheap hours, moving heat saves nothing, so the pump is left alone. The hours are on the Plan tab.
- **Zappi, Ohme, Wallbox and Hypervolt can now be controlled** through their own Home Assistant integrations: cheap hours, sun, main fuse and *Charge now*. Switching control off puts the charger's earlier settings back. Two chargers of the same make are now both found. Checked in simulation, not on real chargers.
- **Your intentions, on the Plan tab:** say when you are away, by what time the battery must be charged, or that you want to run the dishwasher, washing machine or dryer. eManager arranges the battery around it and shows what each choice really adds to the bill.
- **Another tariff on your days, in Reports:** your home's last days are replayed with other tariffs, with the same battery, sun, car and hot water, and the card says how certain the difference is.
- **Whole year: what if, in Reports:** the yearly cost with a bigger battery, more panels, a car, a heat pump or another tariff, and the payback time.
- **Slower charging near full is in the plan:** eManager learns from your battery's history how much it slows down at the top, so the planned finish time matches what really happens.
- **Several cars:** each charger has its own target, ready-by time, *Charge now* and card on the Plan. They share one main fuse and one surplus, and none of them is fed by the house battery.
- **Second inverter:** the plan sees one home with both batteries and all the panels. A second Solis or SolaX of the same brand as the main one is also kept set like it in Control; other brands are counted in the plan only. With two battery inverters eManager doesn't sell from the battery.
- **Octopus extras** (off until you add *Energy supplier* in Devices): cheap whole-home hours while Octopus charges the car on Intelligent Go, and Power Down / Power Up sessions you joined. eManager only reads them, never signs you up, leaves the charger to Octopus and stops the home battery from feeding the car.
- **Battery reserve before a storm** (off until you add *Weather warnings* in Devices): on a MeteoAlarm warning for wind, snow or thunderstorms the plan keeps the level you choose until the warning ends.
- **Price forecast for half-hourly tariffs** (off by default, switch in the tariff form): until tomorrow's prices are published, eManager works them out from your tariff's own past prices, marks them on the Plan and shows on Learning how far off it has been.
- **Half-hourly prices from integrations are now really recorded,** so tariff comparison works for Agile-type tariffs too.
- **Devices are recognised in any language and with any names,** and when something can't be recognised, the form says what is missing and takes you to the list.
- **Past car charging and water heating are no longer taken for normal house use.** One daytime charge used to raise the usage forecast and the night charge of the battery for days. eManager checks in the data whether your usage sensor includes the charger and subtracts it only then.
- **Hot water in the plan:** its cost is counted only in homes with a solar immersion heater, and the plan no longer assumes water heating from the grid, which eManager never switches on. Costs shown for the 48 hours can therefore be lower than before.
- **Car charging:** a departure time no longer blocks *Charge now*, solar charging or a cheap window that starts before midnight; it only ends the cheap window it falls in. Power sent to the grid no longer uses up the car's share of the main fuse. When the grid reading is missing, the car's limit is worked out cautiously instead of allowing full power.
- **Home circuits (optional):** eManager recognises circuit meters and metering plugs by their Home Assistant integration: Emporia (cloud), Emporia on ESPHome, Shelly, Sonoff, Tapo/Kasa, Zigbee, Z-Wave, Sense, SPAN, IoTaWatt and others. You tick the circuits and say what each one is; a meter it doesn't know can be picked from a searchable list. In return, Reports shows what each circuit costs (with that hour's price, the sun and the battery), one exceptional cooking or laundry day no longer changes the plan for the following days, and you get a warning when the fridge stops, something always-on uses clearly more, or the oven stays on. It only reads: circuits never switch anything, and the car, hot water and heat pump are counted once.
- **Several charge windows a day on Solis and SolaX:** with half-hourly prices (Agile), Cosy or a cheap weekend, eManager in Control now carries out every charge in the plan. It writes the next charge's hours into the inverter's one window and moves it on when that charge is done. A plain two-rate tariff works as before. If you switch Control off, set your usual hours on the inverter again.
- **Leave room for the sun:** eManager now also compares charging to 50–95%, not only the plans for a typical, dull and sunny day. When the sun is likely to fill the rest, the battery is no longer charged to 100% at night.
- **Sun that would go to the grid:** when the battery will be full and the water hot, the Now tab says how much sun is likely to be left over and when, so you can run the dishwasher or washing machine then. It also speaks up when the sun really is going to the grid, even if the forecast missed it. One notification a day at most.
- **A hot cylinder has no more room:** the plan now knows how much more sun the hot water can take today, from its temperature and from what it measured in earlier heating.
- **Day review on the Learning tab:** each morning eManager grades the past day against a perfect plan, says how many pence it lost and names the main reason.
- **No more cost jumps at night:** the 48-hour cost no longer jumps at midnight or when eManager reaches 28 days of history. What it learns now takes effect gradually over the day.
- **New connection in Devices: *Solis – SolisCloud (cloud)*,** for homes where the inverter is only in the maker's cloud and has no RS485 cable. Readings come from the *Solis Inverter* integration (HACS). With *Solis Cloud Control* (HACS) eManager also sets the hours of charge slot 1 and, on newer inverters, the target SOC and the slot's switch; your other slots are not touched. A write is confirmed only once the inverter has really been read again, and nothing is written when the cloud has old data.

## 0.37.11
**Saving devices works again**

- **Adding and editing devices, detecting sensors and changing the battery current** failed in 0.37.10: nothing was saved and the page got no answer. Fixed. If you are on an older version, skip 0.37.10 and install this one.
- **Car charging and an overloaded main fuse:** when the house alone already used more than the fuse allows, eManager asked the charger for a current below zero, which a charger can refuse and keep charging. It now asks for 0 A, so the car waits.

## 0.37.10
**Tidier Tonight card, savings always shown, selling from the battery (test feature)**

- **Selling from the battery to the grid (test feature, off by default):** Settings → Mode has a new switch with Off, Trial and Sells, and a battery level it never sells below. When the export price makes it worth at least 10p over 48 hours, eManager sets a discharge period on the inverter and puts your previous settings back afterwards. Start with Trial: it only logs what it would do. Works with Solis, SolaX GEN4–GEN6, GivEnergy, Deye, Sunsynk, Sofar G3, Kstar, Huawei, Fox ESS (models with *Force Discharge*), Sigenergy and SolarEdge. For most brands it has been checked only on simulated inverters, so please send your log. The next selling hours are shown in Tonight, and while the battery sells eManager doesn't switch on anything else by itself; only *Charge now* for the car ends a sale.
- **Surplus solar now means power from the panels only.** Energy leaving the battery, for example while selling to the grid, no longer counts as surplus, so it can't start the Eddi or solar charging of the car. The Eddi also no longer switches on from a good forecast alone: the panels must already give more than the house uses. In Control, the Eddi is stopped before battery selling starts and stays off until it ends.
- **The plan counts on selling only when eManager will really do it.** Before, the plan could show selling to the grid although nothing carried it out.
- **Changing export prices:** the live cost on Now and the average import price in Reports use the export price of that half hour, not the flat one from settings.
- **SolarEdge:** grid charging in Control could wait forever, because the battery command only becomes available after *Remote Control* is on; fixed.
- **Tonight:** the charging hours are no longer shown twice. The cheap-rate hours appear separately only when the inverter is set differently.
- **Savings:** when your current inverter settings already do the same as the best plan, eManager now says so and shows a saving of 0. Before, the saving could be missing, mostly on a flat tariff, and its Home Assistant sensor had no value.

## 0.37.9
**Faster installs and updates**

- **Home Assistant now downloads a ready-made eManager image** from GitHub instead of building it on your device. Your settings and history stay as they are, and nothing else changes.

## 0.37.8
**Clean stop**

- **eManager now stops cleanly** when Home Assistant updates or restarts it. It finishes the step in progress, such as writing the charge hours, instead of being killed after 10 seconds.

## 0.37.7
**A steady 48-hour cost**

- **The expected cost no longer jumps every half hour.** eManager checks each plan against 24 possible futures (weather and usage). It used to draw a completely new set every half hour, so the cost and the bad-day cost could move by almost £1 while the forecast and the plan stayed the same. Each day now keeps its own futures. The amount still moves slowly: up as the battery empties during the day, down as it charges at night.
- **At 00:30** hot water was counted for three days instead of two, which added a one-off jump; fixed.
- **At 08:00** the cost could jump by about £0.70 on days with a little winter sun: the energy left at the end of the 48 hours was valued as if that sun would refill the whole battery; fixed.
- **The plan no longer switches back and forth** between two nearly equal options, taking the saving and tomorrow's cost with it. A new option now has to be at least 10p better over 48 hours, the same limit Control uses before it writes anything.
- **Impossible readings are ignored:** a battery level outside 0 to 100%, hours above 24, or a sensor that reports "not a number" gave an absurd plan or an error. Without a battery level eManager now says so.
- **No blind writes:** when the inverter's integration has no current value (a short loss of connection), eManager waits instead of writing. This applies to every supported inverter.
- **Below its reserve** the battery is no longer planned as charging by itself, and it never gives more than the inverter can pass on.
- **Narrow tablet:** the text under the inverter tiles on Now moved by one line when a tile's description wrapped; fixed.
- **Repository address:** corrected a typo in the account name.

## 0.37.6
**Heat pump: Panasonic Aquarea through HeishaMon (readings only)**

- **New template in Devices:** eManager finds a Panasonic pump connected with the HeishaMon integration and fills in its power, water and flow temperature, mode and what it is heating now. It uses only the integration's own entities and also recognises them after you rename them.
- **Pump view:** tap the pump's tile on Now for 24-hour charts of electricity, heat output and temperatures, what the pump was doing, the COP and all its readings. Tap the legend to show or hide a line, hover or touch for values, and use ‹ › to go back up to 9 days.
- **3D house:** the heat pump and the garage side door have swapped places, so the pump stands nearer the front and is easier to see.
- **Heating or hot water:** in a combined mode such as *Heat+DHW* the tile now says what the pump is really doing. It used to say *heating water* all the time.
- **Indoor temperature (optional):** pick a room sensor or thermostat yourself in the pump's settings.
- **Tablet held sideways:** one more case where Now moved by a few lines when the numbers refreshed; fixed.
- **Tariff from an integration:** reading the prices from the tariff form failed with an error; fixed.

## 0.37.5
**The screen stays where you are reading**

- **No more jumping when the numbers refresh.** Live readings could change the height of something higher on the page and push the rest up or down, most visibly on Now on an iPad. The page now holds your place on every tab, in Settings and on phones and tablets.
- **While you scroll,** a refresh waits until you finish (5 seconds at most).
- **The 3D house** keeps its space when the tablet restarts its graphics.
- **Adding and editing devices:** each step starts at the top, the window no longer slides in twice, and opening another list keeps the field you tapped in place.
- **Activity log:** a refresh no longer scrolls the log back to the end while you read it.

## 0.37.4
**Two small display fixes**

- **Why:** the difference between plans now matches the amounts next to it (it could be 1 p off because of rounding).
- **Diagnostics:** the battery charging check shows the charge current set on the inverter (for example 62.5 A), the same number as Devices. It used to work it out from a fixed 3.2 kW, and Devices rounded it.

## 0.37.3
**The same numbers on every screen, all night long**

- **A nearly full battery no longer slows down the night plan.** Above 80% the battery always lowers its charge current. eManager took that as the limit for the whole night, so in the evening the plan showed a full battery up to two hours too late.
- **Home Assistant entities:** the 24-hour plan now shows the expected battery level hour by hour, not the charging target from the first half hour.
- **Why** explains that the compared cost subtracts the value of the energy left in the battery.
- **Savings no longer grow during the night.** Energy left at the end of the 48 hours was undervalued whenever that end fell inside the cheap hours, so between 22:00 and 07:00 the shown saving could rise by almost £1 with nothing to gain.
- **The time of a full battery** on Now could still be half an hour earlier than on Plan when the last half hour only added a fraction of a percent. Both now use the same moment. Home Assistant entities show the same battery state as Plan.
- **The plan no longer flips** every half hour between two options that cost almost the same.
- **Heating:** a room that is switched off shows *off* instead of a target of -20°, and long room names are shown in full.
- **Reports on a phone:** day names under the week chart no longer overlap.
- **Diagnostics** in Polish uses a decimal comma.

## 0.37.2
**Screens no longer contradict each other**

- **Savings are no longer overstated.** The 48-hour comparison ends in the middle of the expensive evening, and the energy left in the battery was valued at the cheap night price. It now counts at the price it will really replace. The plan for the second night therefore charges more.
- **Now and Why agree:** when nothing needs changing yet but the plan differs later, Now says what will differ, when, and what it saves.
- **One time for a full battery** on Now and Plan. The plan also no longer skips charging in the first half hour when the battery starts fuller than the cautious plan assumed.
- **Tonight:** the charging tile is now called *Into the battery*, because it doesn't include house use and losses.
- **Reports, chart:** grid import and export come from the inverter's meters when they are connected, so false export spikes are gone. Without meters, the estimate no longer uses the battery change of the previous half hour.
- **Reports, self-sufficiency** is now the share of your power that came from your own solar. It used to show 0% whenever the battery was charged from the grid at night. Earlier days are recalculated.
- **Reports** explains the gap between bought energy and house use (inverter and battery losses), and no longer suggests adding meters that are already connected.
- **Learning:** the solar note no longer says *accurate* when single days are well off; it says there is no steady error to correct.

## 0.37.1
**Weather and solar forecast only from Devices**

- **The solar forecast comes only from what you added in Devices**, for example Solcast. Cloud cover is no longer mixed in with it and no longer replaces it.
- **eManager doesn't look for a solar forecast in Home Assistant by itself any more.** If your plan was using a Solcast that eManager had found on its own, this update writes it into Devices → Weather and solar forecast once, so you don't lose it.
- **If your forecast stops giving data**, eManager uses the earlier forecast it saved from the same source. After that it plans without sun and shows a warning.
- **No solar forecast added?** eManager still works it out from the clouds of the weather entity set in Devices, and suggests adding a free forecast such as Open-Meteo.
- **Steadier correction of the forecast:** a few dark days no longer raise the forecast for a sunny day, days with the panels switched off don't count, and the correction no longer jumps in the middle of the night.
- **Other readings also come only from Devices:** new inverter readings, battery and grid power on the live view, and battery capacity are no longer picked up by themselves. Everything already connected stays.
- **Wiser: pick the hot water and rooms yourself.** Devices → Heating and hot water (Wiser) has a field for hot water and up to 12 rooms. eManager used to find them by itself, so choose them once to see them again.

## 0.37.0
**Clearer tabs, faster correction of wrong inverter settings, English sensor names**

*New on the screens*
- **Plan** now starts with four totals for 48 hours, then short steps grouped by day with the battery level, kWh and cost of each step, and one chart with a price strip. The cost now also counts what you earn from export.
- **Why** gives three short answers (tonight, what it gives you, if the forecast is wrong) and one table comparing the ways, with the battery level by morning, the average cost and a bad day.
- **Learning** starts with how much eManager saves, then solar and use, forecast against measured, then your usage. Charts that repeated the same numbers are gone.
- **Tonight card:** the hours set in the inverter (*Inverter charges*) and the cheap rate hours (*Cheap rate*) are shown separately. A change made on the inverter appears within about a minute. A partial charge no longer says that the sun fills the rest when it won't, and shows *Ready by about* instead of *Full by about*.
- **Temperature of both batteries** is on a smaller Battery tile on Now, instead of a separate tile below. If you have two batteries, pick the other one in Devices → Inverter and battery → *Second battery temperature*; eManager connects it by itself when the two sensors are clearly a pair.
- **Inverter load shows the direction:** *supplies 2.10 kW* or *takes from the grid 90 W*, with the backup output when something is running on it.
- **Reports, Year:** the cost of the whole month is written above each bar, and the bars show the month's total instead of a daily average.
- **The 3D house comes back by itself:** if the browser takes the graphics away, for example after you switch windows, or the 3D view fails to start, eManager rebuilds it. The flat diagram stays only where 3D doesn't work at all.

*Inverter and Control*
- **Settings changed outside eManager are noticed within about 2 minutes**, for every inverter setting eManager uses, not only the charge window. If the plan wants something else, Control goes back to the plan by itself after 10 minutes, once two calculations in a row give the same result, instead of only 14 hours before the change matters. The Now tab and your phone say so first. Monitor and Trial only tell you. *Keep mine* leaves your setting until the end of the next cheap window.
- Settings eManager doesn't correct itself, such as the working mode or the minimum battery level, get a notice. A changed battery current can be restored with one button.
- If something keeps changing the same setting back, eManager stops correcting it after 3 times in 24 hours and tells you.
- **A planned change is shown:** when a change is planned but not due yet, the Now tab says what will change and when, instead of *Nothing needs changing*.

*Fixed*
- Two failed writes to the car charger or the Eddi no longer pause inverter control until the next day.
- The Eddi switching with the sun no longer counts as a loop that switches Control off.
- After a loop, Control stays on when you switch it back on.
- Holding the battery while the car charges no longer starts when the current setting can't be read, so there is always a value to go back to.
- Switching from Control to Trial while the battery is held for the car now releases it straight away.

*Sensors and history*
- **Sensors have English IDs and attributes**, the same for everyone, for example `sensor.emanager_decision` and `sensor.emanager_night_charge`. The old Polish ones keep working until 0.38, so move your dashboards and automations before then. The full list is in the documentation, section 10.
- **Inverter write counters:** `sensor.emanager_inverter_writes_today` and `sensor.emanager_inverter_writes_total`, with changes made outside eManager counted separately.
- **Full write history:** log entries beyond the last 500 now go to an archive instead of being deleted, and the count for every day is kept and included in the backup.

## 0.36.20
**Control does it all, and tidier Devices**
- **Control has no extra switches:** choosing Control now always covers the charge window, including ending it early when that works out cheaper, and the TOU charge current. The plan, with your risk attitude, decides when to use them. **If you had switched one of the two off, it is on again after this update.** If you don't want eManager to change the inverter, choose Monitor or Trial.
- **What eManager controls:** the list in Settings → Mode now says plainly when a device is switched off and left alone, and a heat pump is listed as readings only, because eManager doesn't control heat pumps yet.
- **Settings → Devices, The basics:** four equal cards, two by two. They now also show battery capacity, solar size, cheap window, daily charge, main fuse and oil price, so the separate *Home and tariff* card, which repeated the tariff, is gone.
- **Other devices** always fill the whole row, and there is one **Add device** button, at the top.
- **How fast the battery charges and discharges** is now at the bottom of the page. The two inverter power fields are only there, no longer also in the inverter's settings.

## 0.36.19
**A tidier Now tab and Reports, and no more jumping**
- **No more jumping or shaking:** a refresh now replaces only the cards that changed, so the page stays still while you read. The inverter readings under the 3D house are now one row of equal tiles, together with the load on your connection; before, that box could move sideways with new readings.
- **Next 24 hours:** the hours card now covers 24 hours instead of 12, as one row of bars showing the battery level, with totals for solar, house use, grid import and electricity cost.
- **Play the plan** under the 3D house is gone. The house shows only what is happening now.
- **Each number in one place:** Now shows the present, today and the next 24 hours; Reports shows the history. "Last 7 days" is in Reports → History → Week, and "This month" is part of History → Month, with the forecast for the whole month. The four small tiles on Now and the second "Tonight" box are gone, and battery health is in Reports → Battery.
- **Solar panels:** the chart is interactive. Point at a day to see its solar and house use, or tap it and open that day in History.
- **Notes:** Now shows a note only when you can fix something, at the top and with a **Fix** button that opens the right field. All other notes are in Settings → Diagnostics.
- **Heat pump:** its tile now also shows the temperature and what the pump is doing. A heat pump without a power sensor is shown too, with its temperature and mode.

## 0.36.18
**3D house: heat pump**
- **Heat pump:** if you have added one, it now appears as an outdoor unit on the side wall of the garage. Its fan turns while the pump is drawing power, faster at higher power.
- **Garage:** it now has a side door and stands slightly further forward, so the side wall is visible.
- **Other devices:** two of the places for other devices have moved to the driveway, so they no longer overlap the car or hide behind the garage.

## 0.36.17
**Fix**
- **Reports:** an empty box no longer shows in the top-left corner of the chart. The values box now appears only while you hover over or touch the chart.

## 0.36.16
**Reports: the same chart in every view, with values under your finger**
- **Every view shows the same lines:** solar, house use, grid import, grid export, battery and cost. In Day and Week, import and export are worked out half-hour by half-hour from house use, solar and the change in battery %, so they also show for the last 62 days. In Week, the cost of each day is a wide bar behind the lines.
- **Values on hover or touch:** move the mouse over the chart, or touch it and slide sideways, to see every visible value at that point. Sliding up and down still scrolls the page.
- **Month:** today, which isn't over yet, no longer makes a dip at the end of the lines; its point appears after midnight. **Year** shows the average per day in each month, so the current month doesn't look lower just because it isn't over.
- **Fix:** the card no longer changes height when you move between weeks.

## 0.36.15
**Reports: one chart for everything**
- **History:** Day, Week, Month and Year now share one chart: solar, house use, battery level and, in Month and Year, grid import, grid export and cost. Use ‹ › to go back day by day, week by week, month by month or year by year. Week shows seven days half-hour by half-hour. Tap a day for its details, or a month in Year to open it.
- **Filter:** the legend under the chart switches each line on and off, and the scale adjusts. Your choice is remembered on this device.
- **Solar panels:** the card now has its own ‹ › history, month by month, and takes the full width when it has no card beside it.

## 0.36.14
**Weather and a garden in the 3D model**
- **Energy now:** the model follows your weather entity in Home Assistant. Clouds drift over the house and dim the sun, rain and snow fall, the ground gets wet or white, fog hides the garden, and a storm flashes now and then. If the entity reports cloud cover in %, eManager uses that number. With reduced motion switched on in your system, the weather is shown but doesn't move.
- **A garden:** shrub beds with bark in front of the house, a gravel driveway with a boundary hedge, and a lawn with trees at the back. Nothing covers the cables, the charger or the places for other devices.

**Fixes**
- **Plan → Engineering detail:** the half-hour table no longer jumps back to the top when the page refreshes every 20 seconds. The same applies to every other scrolling box in the app.

## 0.36.13
**Look**
- **Settings → App → Currency:** the four currencies now sit in an even 2×2 grid instead of a row that needed a scroll bar.

## 0.36.12
**What your inverter can do**
- The card has two new fields: how much the inverter **delivers to the house** and how much it **charges the battery from the grid**. They are often different (for example 3300 W out and 3050 W in). The plan and the *What you will really get* section use both. Saving them changes nothing on the inverter.

**Fixes**
- **How fast the battery charges and discharges:** after saving a new inverter power, the card kept showing the old one until you left the page and came back. It now updates straight away, and picks up changes made on the inverter or in Home Assistant by itself (every 20 seconds).
- The card explains why **Set on the inverter** is greyed out: the inverter already has the values shown.
- **Changes tab:** new changes and the write counter now appear by themselves too.

## 0.36.11
**New: set how fast the battery charges and discharges, for every inverter eManager controls**
- **Settings → Devices → How fast the battery charges and discharges:** set how hard the inverter charges and discharges the battery. Solis, SolaX, Deye, Sunsynk and Fox ESS in amps, Huawei, GivEnergy and SolarEdge in watts, Sigenergy in kilowatts. Nothing is written until you confirm, every change is read back and listed on the Changes tab as *set by hand*. Tesla Powerwall can't be changed locally.
- **Range:** Solis, SolaX, Huawei and GivEnergy use the range of your own inverter. The other integrations share one range between many models, so there is no *Fastest* button and eManager asks you to check your battery's data sheet before you raise a value.
- **What you will really get:** the card compares the set value, what the battery accepts now (BMS) and the inverter's AC power, and says which one limits. For example, 62.5 A on a 3 kW inverter gives about 56 A.
- **The plan follows these settings.** A lower limit makes the plan charge or discharge more slowly. The grid limit doesn't slow solar charging. For Huawei and GivEnergy the plan takes the power from the inverter when *Max battery charge / discharge power* is empty, instead of 3200 W. If you entered the *Inverter AC output limit*, the plan never charges from the grid faster than that.
- Entity names, units and ranges were checked in each integration's source code. Only Solis runs on real hardware here, so please report how it works on yours.

**Solis / SolaX: charge current**
- **Your setting or the inverter's maximum.** A TOU charge current that is already set is left alone. After 0 A, eManager puts back the current you had set, or the maximum the inverter accepts if it doesn't know it. Before, it worked the current out from the charge power (for example 61 A instead of 62.5 A).
- **Inverters that accept less than 62.5 A** no longer get a value they refuse, which could pause Control until the next day.
- The same applies to the max discharge current after a hold.

## 0.36.10
**Fewer inverter writes in Control**
- **GivEnergy:** every change is now read back, and after two changes in a day that the inverter didn't take, control pauses until tomorrow. Before, a change the inverter refused was sent again every minute.
- **GivEnergy, Deye / Sunsynk, Fox ESS and other inverters on Solarman:** the start of a charge window that is already running is no longer rewritten after every calculation.
- **The same brands:** the end of tomorrow's window is no longer cut short in the morning and then extended hour by hour, and a night window more than 18 hours away no longer switches grid charging off for the day.
- **All brands except Solis / SolaX:** small target changes (under 3%) are skipped, and changes that aren't urgent wait for two runs in a row and an hour since the last change. Charging that is about to start is still set straight away.
- **Huawei:** a running forcible charge is no longer sent again when only the target moved by 1–2%, or when the target can't be read.
- **Solis / SolaX:** Control now writes only the changes that passed its checks. Before, a window changed less than an hour earlier could be written again together with the TOU current. The "two runs in a row" rule now always applies, as documented.
- **Write counter:** the Changes tab shows today's inverter writes and the daily average, and you get one notification on a day with unusually many. The charger and the immersion heater are not counted.
- Documentation: the GivEnergy section no longer mentions a daily write limit, which was removed in 0.34.3.

## 0.36.9
**Now tab**
- **Inverter and battery, live:** under the connection load – inverter load (AC power against your inverter limit), inverter and battery temperature, battery voltage, current and health. Only connected readings are shown; tiles are equal width on every screen.
- New optional readings in **Inverter and battery**: *Inverter temperature* and *Inverter AC output power*.

**Solis over SolaX Modbus (e.g. an RS485-to-Ethernet adapter)**
- **Charge times now reach the inverter.** This integration keeps the TOU times locally until its *Update Charge/Discharge Times* button is pressed. eManager now presses it after changing the times and checks the result on the sensor that reads the inverter, so a write is no longer shown as confirmed when the inverter didn't get it.
- Working modes and max discharge current are found automatically; GivEnergy-only fields are no longer shown for other inverters.

**Fixes**
- **Immersion (Eddi) in Control:** when the integration is briefly unavailable, eManager now writes nothing. Before, "unavailable" looked like "stopped" and a change was sent and logged.

## 0.36.8
**Fixes**
- **Plan chart no longer jumps** when you move along it. The details box above the chart now reserves room for its longest text (for example *the day after tomorrow 04:00–04:30* with *cheap*), and is measured again when the chart's width changes.
- The *Different prices at weekends or by season* tick box showed as a large grey square.
- **Hours templates keep your prices:** picking a template keeps the price of every band with the same hours (and days), and says which bands still need a price.
- Changing the template right after typing a price could carry the previous template's days and seasons into the new rows.

## 0.36.7
**Tariff prices from Home Assistant**
- Tariff integrations are found by integration, not by entity names, and offered with **Connect**: Octopus Energy, RCE (PSE), Nord Pool, ENTSO-e, EPEX Spot, Energi Data Service and Energy Hub Poland. Other integrations with prices for the hours ahead are found by the shape of their data. A **Surcharge** adds network charges to market prices.
- **Energy Hub Poland zones (G11, G12, G12w, G13):** zone hours from the integration's settings and zone prices from its entity, refreshed every hour.
- **Octopus Energy** is now found through its integration, and tomorrow's rates through the same tariff, so renamed entities keep working.
- **Nothing found:** the form says so, copies the hours of the inverter's TOU plan and leaves the prices for you to enter.

**Weekends, holidays and seasons**
- Each rate can apply every day, on working days, or at weekends and public holidays, all year or in summer (Apr–Sep) / winter (Oct–Mar). G12w and G13 now work as billed: weekends and holidays at the cheap rate, G13 hours by season.
- Polish public holidays (Christmas Eve from 2025) are recognised alongside UK bank holidays.
- The cheap window comes from the current season's working-day rates; the longest cheap run wins.

**Hours templates instead of price presets**
- Tariff presets now fill only the hours, cheap window and currency – no prices built in. Enter your prices from your bill, or connect an integration.

## 0.36.6
**Fixes**
- **Deye in Control mode:** programs outside the cheap window now get *Battery Low SOC*. In 0.36.5 they kept their old SOC, so a program at 100% would have held the battery full all afternoon while the house used the grid. Monitor and Trial never wrote anything.
- Diagnostics no longer says "changes only after Apply" for inverters that don't use the Apply button.

**Tariff**
- The tariff **in use now** is shown at the top of the form and on the Tariff card (for example *Tariff G13 (three zones)*), and the preset list opens on it. A plan picked but not saved yet is marked as such.
- Plans for your country (from Home Assistant) are listed first.
- **Octopus Energy** appears as a price source only when its integration is in Home Assistant.
- **Times from the inverter:** fills the tariff bands from the inverter's program times or charge window; prices you already typed are kept where they fit.
- A band without a price is refused with a clear message instead of being saved as 0.

**Devices**
- **Remove inverter:** disconnects the inverter's readings (battery and panel settings stay). The plan waits for a new inverter, and its card opens straight to *How do you connect to the inverter?*.

## 0.36.5
**Control for every detected inverter**
- You choose the mode (Monitor, Trial or Control) for any inverter. In **Control** eManager now sets: **Deye** (Solarman and the Sunsynk add-on) – the *Time of Use* programs; **other inverters on Solarman** (Kstar, Afore, Sofar, Solis) – the grid charge window; **Huawei** – a forcible charge to the planned %; **Fox ESS** – the grid charge periods; **Sigenergy** – Remote EMS grid charging; **SolarEdge** – *Remote Control* grid charging. Solis, SolaX and GivEnergy work as before. The local Tesla Powerwall integration can't change charging, so Powerwall stays read and advise.
- Same safeguards for every brand: only the chosen inverter, only values that differ, every write read back, a pause until tomorrow after two unconfirmed writes, and a charge eManager didn't start is never stopped. If something is missing (for example the Sigenergy *Remote EMS* entities), the Mode page says what. These are checked against each integration's entities, not on every real inverter yet: run **Trial** first.

**Adding the inverter, step by step**
- *How do you connect to the inverter?* → *Which inverter?* → *What to call it* → readings. The same in the first-run wizard.
- Don't know the integration? Type the inverter's name as Home Assistant shows it. When several match, all are listed and you pick.
- Readings come only from the chosen inverter. When eManager isn't sure, the field stays empty with suggestions. If the integration isn't in Home Assistant, it says so and fills nothing in.
- **Change connection or inverter** clears the old readings first.

**Mode page**
- No separate Apply switch: the mode decides. Risk attitude as four equal cards; the automatic-change switches are under *More options*; the Trial log is in *Diagnostics → Change log*.

**Fixes**
- With several power sensors on one device (for example Huawei), 0.36.4 could pick the wrong solar, battery or grid sensor. Fixed: the stable integration key decides, whatever the order of entities.
- The plan chart no longer jumps when you touch it.
- The light/dark button is gone from the header; the theme is in *Settings → App*.

## 0.36.4
**Detection by how Home Assistant classifies devices**
- The core readings are now matched by Home Assistant's own classification — each entity's device class (battery, power, energy) and which **device** it belongs to — not by the words in its name. When an inverter is split into separate devices (for example Huawei: inverter, batteries, power meter), the battery %, battery power, solar and grid readings are told apart by their device, so it works whatever language Home Assistant is in, even without stable keys.
- The **brand** is now recognised from the integration actually present in Home Assistant (for example `huawei_solar`, `solarman`), not from entity names. Sensors from other integrations (templates, MQTT) no longer pull the guess to the wrong brand. If the inverter's integration isn't recognised (for example Solis over ESPHome), it still falls back to names as before.
- Inverters on a single device keep working through their stable keys, as in 0.36.3.

## 0.36.3
**Inverters are detected by their integration**
- When you pick an inverter brand, eManager now takes the core readings (battery %, solar, battery power, grid, status) **only from that inverter's own integration**. Sensors from other integrations — a different inverter's template sensors, a thermostat's battery, a backup-manager status — are no longer picked by mistake. They stay available if you want to choose one by hand.
- Works whatever language Home Assistant uses: detection matches the integration and the entities' stable keys, not the names shown on screen.
- Inverters that don't report house consumption (for example Huawei) leave that field empty instead of borrowing an unrelated sensor; add a Template helper as the guide describes.

**Fixes**
- The "Add device" dialog now lists the inverter, weather and tariff as well. Choosing one opens the existing device to edit it, instead of adding a duplicate.

**New**
- **Currency** can be chosen in *App* settings (GBP, EUR, PLN, USD). All amounts and the price symbol follow it.

## 0.36.2
**Settings, reorganised**
- Five tabs with one topic each: **Mode**, **Devices**, **Notifications**, **Diagnostics** (status, change log, history) and **App**. The long "General" page is gone. Old links still work.
- **Risk attitude** is now part of Mode, right under the choice of Monitor, Trial or Control.
- **Notifications** have their own tab. Choices are saved at once; before, the page refresh could undo a choice you hadn't saved yet.
- **Language** moved from the header to *App*, next to the theme. It now changes notifications too. On a new install you can pick it on the welcome screen.
- A dot on Diagnostics shows when something needs attention.

## 0.36.1
**Screens that say what is really happening**
- Device cards now say *eManager controls it*, *Can control – switched off*, *Trial*, *In the plan* or *View only*, instead of "planning coming soon" on everything.
- Inverters eManager can only read (for example Deye and Huawei) no longer claim that the charge window is set automatically. The mode, switches and permissions now say it only advises.
- One price all day: no more "cheap window 00:00–00:00", and Control never tries to write such a window.
- Homes without oil no longer see oil prices, oil alerts or the oil comparison.
- Defaults are shown as defaults, not as one particular inverter or weather service. Amounts use your currency everywhere.

**New**
- Heating (Wiser) readings are live: refreshed about every 20 seconds while the page is open, instead of with each plan. Rooms are found even if you renamed them.
- The setup guide asks for the inverter's power (optional), so larger inverters aren't planned as 3 kW.
- People show as *Home*, *Away* or *No location*, with a hint when a phone doesn't share its location.
- A warning when a phone chosen for notifications was renamed or removed in Home Assistant.

## 0.36.0
**Setup without technical knowledge**
- New setup guide: eManager finds your inverter, battery, solar, weather and other devices in Home Assistant and asks only what it can't read (battery size, panel size, prices). It opens on a new install; on an existing one, use *Devices → Run the setup guide*. It never changes the inverter.
- **It checks its own choices.** Solar and grid are compared with home and battery over several readings. If they don't add up, eManager looks for the sensor that does fit and tells you what it changed (with Undo). A sensor showing 0 W is never counted as proven.
- Kettle test: switch on a kettle and eManager confirms it shows up in the home reading.
- After you add or change any device, eManager checks it straight away. Device cards now show *Checked*, *Reading works* or *Needs attention*, and checking continues in the background.

**Inverter clock**
- If the inverter gives its time, eManager checks it. A fast clock used to cause a "charging outside the plan" alarm every night; now you get one clear message with what to do. Without a clock sensor, eManager works it out after three nights of early charging. Real unplanned charging is still reported. eManager never sets the clock itself.

**Fixes**
- **Hot water (Eddi) control never switched on.** The *Hot water (Eddi)* switch was turned off again every time settings were saved, so the control added in 0.35.6 did nothing. After updating, tick the switch once more in *How eManager works*.
- The Devices tab didn't open with a currency other than pounds.
- Any temperature sensor could be suggested as the battery temperature. Now the name has to mention the battery.

## 0.35.6
- **Eddi (hot water) control watches your home live.** Every minute eManager looks at the house load (without the heater), grid import and export, the battery and the solar power, using the median of the last few minutes – a kettle or a passing cloud changes nothing. It switches the Eddi to *Normal* (takes only surplus) when the battery is 95 %+ and you've been exporting 400 W+ for 5 minutes, and to *Stopped* when it draws more than 300 W from the grid for 3 minutes, heats from the battery, the battery drops below 90 % or the sun stays below the house load for 10 minutes. No flapping: at least 20 minutes on, 10 minutes off, at most 4 switches an hour. Works in Control and Trial mode only.
- **Eddi on the Now tab:** its power, the water temperature and its state (heating / paused / water hot / boost) sit in the tile next to the 3D model, instead of a tank in the picture. The hot-water card also shows the house load, solar above the house, grid and heater power.
- **Water temperature: the right sensor.** eManager never picks a sensor with no probe (Eddi reports 127 °C) or with no reading, and prefers tank 1. If you already picked tank 2, choose tank 1 or tap *Detect again*.
- **Device forms show only what the integration has.** For example Zaptec no longer asks for "Car connected" or "Mode"; the car's battery (which comes from the car's own integration) is added with *Add the car's battery*, and "Charge car to %" appears with it.

## 0.35.5
- **Devices are recognised the same way in every language.** eManager now reads Home Assistant's entity and device registry (read only) and matches devices by their integration, stable entity keys, device, manufacturer and model – not by entity names. It works in any Home Assistant language and after you rename entities. This applies to everything eManager can add: inverters, EV chargers, hot water, heat pumps and meters. Readings from one device stay together (for example Eddi and Harvi from the same myenergi integration don't get mixed up). If the registry is not available, eManager falls back to the integration and then to names.
- **Zaptec Go / Go 2 (cloud integration)** is now found automatically and offered under "Found in your home", with power, status, session energy, current limit and start/pause – also when Home Assistant is set to Polish or another language.
- **New inverter: Sigenergy** (SigenStor, Sigen Hybrid) via the Sigenergy ESS integration (local Modbus) or the Sigenergy cloud – read and advise.

## 0.35.4
- **Dialogs are no longer see-through.** Windows such as "What would you like to add?", brand choice and device settings now have a solid background, and the page behind them is dimmed and blurred – the cards underneath no longer show through.
- The sticky table header and the bottom tab bar on phones are no longer see-through either, so content scrolling under them stays out of the way.
- The 3D model no longer shows a "grab" cursor (it does not turn any more).
- The version number is now the same everywhere (add-on, app and settings page).

## 0.35.3
- **Nicer car charging in the 3D model.** The wallbox on the garage is smaller, with a white rounded front, a socket and a ring that glows while the car charges; a conduit runs from it down to the ground.
- **New car model:** a low hatchback with glossy paint, a tinted glass cabin, a front light bar and red tail lights, and a charging port on the rear wing that glows with the wallbox.
- **Charging cable with a plug** runs from the wallbox across the drive into the car. Power now goes from the house along the ground to the garage, up to the wallbox and along the cable into the car, instead of arcing through the air.

## 0.35.2
- **3D model matches the real layout.** The battery (two modules) and the inverter now sit on the left wall of the house, halfway along it. The box on the front of the garage, next to the door, is now the **car charger (wallbox)**.
- **View turned slightly to the left**, so the left wall with the battery and inverter is visible. Power to and from the battery now runs down the left wall.
- **The car charges from the wallbox.** With a car charger set up as a device, the car parks on the drive in front of the garage and its wire runs from the house to the wallbox, whose light glows while charging.

## 0.35.1
- **New, cleaner look for the 3D model.** Power now runs along thin glowing wires with "comets" (bright head, fading tail) moving in the direction of the flow – more of them when more power flows. Calm, minimal surroundings (concrete plot, no plants), a neutral background, and warm light from the windows and porch at night.
- **New labels on the model:** an icon, the value and a short note – e.g. "3.30 kW importing", "35% +2.90 kW". On phones the note is hidden so the house stays visible.
- **Sharper image:** the soft blur at the top and bottom is gone and the glow is gentler.
- **Solar panels sit flat on the roof**, centred, and no longer overhang the edge.
- **Fixed front view.** The model no longer moves or turns – it stays in place, seen from the front, with the whole plot in view. Swiping over it scrolls the page as normal.
- **Smooth animation.** The model is no longer rebuilt every time the page refreshes its data (every 20 s), so the animation no longer disappears or restarts.
- **Phones:** the labels on the model are hidden (the same values are in the tiles right below it), so nothing overlaps; the model is a little lower so there is no empty space.
- **Easier on wall tablets.** While nothing flows the model stops redrawing; while power flows it runs at about 30 frames a second. A glitch in one frame can no longer freeze the model.
- README: screenshot, animation and an "Add repository to my Home Assistant" button.

## 0.35.0
- **New look for the 3D model.** A detailed example house: brick walls with stone corners, white sash windows, arched ground-floor windows, a central door with a porch and balcony, two chimneys, a two-row solar array, and a detached garage with a white roller door and a gravel drive. The battery and inverter sit by the garage and the car parks on the drive.
- Richer lighting: soft glow on the flows, sky reflections, gentle depth-of-field and a slow idle sway. Windows and the garden lamp light up at night.
- **Wide panel on tablets and desktops:** the model sits next to the numbers, with a one-line summary of what is happening now, a battery gauge and tonight's plan beside it.
- Everything (Three.js and its add-ons) is still bundled with the add-on – no internet needed.

## 0.34.5
- **Easier to read 3D model.** Power flows are thick, glowing lines with a dark outline and moving dashes, so they stay visible in daylight on a light background too.
- **Power next to each part.** A small tag shows the power at the sun, grid, battery, house and your devices (Eddi, car…) – only where something is flowing – in the same colour as its flow and its dot in the strip below. Tags never overlap and always stay inside the view.
- Bigger model on phones, with less empty space.

## 0.34.4
- **No false alarms in Diagnostics.**
  - *Battery power sensor*: voltage × current is compared with the power sensor only when the readings come from the same moment (within 30 s), and a warning appears only if they disagree on 3 checks in a row. The sensors refresh at different times, so under a changing load a single check could look 70% off while everything was fine.
  - *Last night's charging*: a battery that isn't full at the end of the cheap window is no longer a warning. The plan often charges only part-way or ends the window early on purpose. The check now shows the night's highest level and warns only when charging was slower than usual. The morning notification uses the same neutral wording.
- **Tonight (Now tab):** the facts – charge window, from the grid, sun tomorrow, full by – are now four equal fields (a 2 × 2 grid on phones) instead of pills of different lengths. The saving amount no longer wraps on phones.

## 0.34.3
- **No write limits on any inverter.** The hidden daily cap for GivEnergy (60 a day) is gone too, the same as for Solis / SolaX in 0.34.2.
- **Choose how often you hear about automatic changes** (Devices → Phone notifications): every change straight away, grouped at most hourly, a daily summary at the evening time, or problems only. Problems (a loop, an unconfirmed write, Control paused) always come straight away.
- **Loop protection instead.** If eManager flips the same setting back and forth (A → B → A → B → A within 6 hours), it switches Control off (Advisor mode), leaves the inverter on its last settings and sends a notification. Many changes in one direction are not a loop and are never stopped. Switch Control back on in Settings.

## 0.34.2
- **No more write limits in Control.** The "one TOU current change a night", "end the window early at most once a night" and the hidden daily write cap are gone. eManager can now change the inverter as often as the plan really needs, for example shorten the window and lengthen it again if the forecast changes.
- **Protection against flip-flopping instead.** A change is written only when the plan saves at least 10 p, the same change is wanted on two runs in a row, and eManager hasn't changed that setting in the last hour. Going back from 0 A to charging always happens straight away, so the battery can always charge.
- A window you shorten yourself is still not undone until the cheap window is over; eManager's own early end can be undone when the plan changes.
- If the inverter twice doesn't confirm a change, Control still pauses until the next day (that's a fault, not a limit).

## 0.34.1
- **The 3D model now shows for everyone.** In 0.34.0 it only appeared when no extra devices were set up; with an Eddi, car charger or smart plug you still saw the 2D diagram. Now your devices stand next to the house: a hot-water cylinder (Eddi), a car at its charger, or a small box for anything else, each with its own wire and live power in the strip under the model.
- **Easier to see where power comes from.** Power into the house now runs visibly down the front wall to the door instead of disappearing inside. Each flow keeps the colour of its source (sun, grid, battery; export in teal), and hot water uses a warm colour so it isn't confused with export.

## 0.34.0
- **New look.** Glass cards over a soft background glow that follows what your home is doing: amber in sun, green on battery, blue while charging cheaply, red when importing. Lighter, calmer headings and numbers. Follows your device's light/dark setting; the glow movement stops when "reduce motion" is on.
- **Energy now is a live 3D model of your home.** A small house on a tile: solar panels light up as they produce, windows glow with your use, the battery shows its level, and energy flows along the wires in its real direction (faster with more power). The sun and moon move across the sky by the time of day. Drag to turn the house. The numbers sit in a clear strip under the model.
- **Play the plan.** Under the model, **Play the plan** (or the slider) runs through the next 24 hours of eManager's plan: the sun, battery level and flows change hour by hour, with the plan's running cost.
- Works offline: the 3D library (three.js, MIT) is bundled with the add-on. Devices without 3D support keep the 2D diagram. Nothing changes in how eManager controls the inverter.

## 0.33.2
- **"Also end the window early on sunny days" is now on by default.** eManager still only ends the window early when it works out cheaper, write cost included, at most once a night. Installs updated from 0.33.0–0.33.1 (where it was off by default) get it switched on once; if you switch it off afterwards, it stays off.
- **The inverter card says when eManager will make a change itself.** In Control, changes it carries out on its own (back to the cheap window, an earlier end, the TOU current) no longer say "press Apply".
- **Layout fixes:** the risk attitude choice no longer hides "bold" off-screen on phones (2 × 2 on narrow screens); automatic-change and device switches have equal widths and even 12 px spacing; long entity names wrap instead of pushing the page wider than the phone; "today" and "tomorrow" no longer overlap on the plan chart; weather and battery values no longer break mid-word; the backup card has its icons and its buttons aren't underlined.
- **Texts brought up to date:** the mode, "Writes to devices" and "What eManager may do" now match Control (window and TOU current, with safeguards) instead of the old "only puts the window back / at most 4 writes a day / blocked".

## 0.33.1
- **A charge window you shorten yourself is no longer put back during the same night.** Control used to restore 01:00–08:00 as soon as the plan briefly preferred a top-up, undoing a manual early end within a minute. Now any early end tonight (yours or eManager's) blocks the return to the cheap window until the cheap window is over; the window is restored before the next night if the plan needs it. Manual early ends don't use up eManager's own "once a night" early end.
- **New sensor `sensor.emanager_historia`**: every run from the last 2 hours (newest first) – battery %, inverter window and TOU current, the chosen plan, the cost of each option, planned changes and what was actually written. The other sensors only show the latest run, so a past decision couldn't be checked afterwards. Kept small enough for the Home Assistant database.

## 0.33.0
- **New (Control, off by default): "Also end the window early on sunny days".** eManager compares, every run, stopping grid charging (0 A) with ending the TOU charge window early, write cost included, and picks the cheaper one. Ending the window early lets the charged battery power the house before the cheap rate ends and makes room for the sun - typically a summer morning with a full battery before a sunny day. In winter it usually keeps 0 A, because battery energy used early would have to be bought back the next night. At most one early end a night; the window goes back to the cheap window only after the cheap window is over, never during the same night.
- **Fix: TOU charge current no longer flips between 0 A and full current.** When the plan paused charging and finished it later in the same cheap window, Control wrote 0 A and full current alternately on every run (many EEPROM writes in an hour). Now a pause inside the cheap window is skipped (the price is the same, so it gains nothing), and a real safeguard enforces what the settings promise: at most one TOU-current write a night, plus one return from 0 A to full current so the battery can always charge.

## 0.32.3
- **A brief Home Assistant outage is no longer reported as an error.** When Home Assistant or its Supervisor restarts for a moment (for example the automatic Supervisor update, ~20 s), eManager now retries the request after 5, 10 and 20 s instead of failing straight away. Writes to the inverter are retried only when the connection never opened, so nothing can be applied twice.
- If a whole run still can't reach Home Assistant, the first time it only logs a calm note, keeps the last plan and tries again in 2 minutes. The red error and the error notification appear only if it fails a second time in a row.

## 0.32.2
- **Fix: the `tryb` (mode) attribute on the `sensor.emanager_*` sensors now shows your real mode** (Monitor / Trial / Control). It was hard-coded to "advisor (no writes)", so in Control mode the sensors wrongly said eManager wasn't changing anything. Display only - control itself was unaffected.

## 0.32.1
- **Full TOU charge current (62.5 A) on Solis RHI-3K.** When grid charging is planned at full power, eManager now recommends / sets the TOU charge current to the inverter's full 62.5 A (previously it worked out 61 A from 3124 W / 51.2 V and rounded to whole amps). Currents are now rounded to the register's 0.5 A step.
- **Default Solis RHI-3K power limit raised from 3124 W to 3200 W** (charge, discharge, grid charge and export defaults when those settings are left empty). Values you entered yourself in Settings are not changed.

## 0.32.0
- **Clearer documentation.** A new "What to expect — will it save you money?" section (docs and README) explains honestly how much eManager can save and why that depends on your tariff, season and inverter rather than the app — so a two-rate tariff in winter comes out close to a plain timer, while surplus solar, a multi-price tariff or an EV is where it earns its keep. Added a plain-language guide to the **Risk attitude** setting (automatic / cautious / balanced / bold) and a troubleshooting note on why a battery can sit high without that being waste. No behaviour change.

## 0.31.0
- **"Charging slower than usual" alert fixed.** It now compares against your inverter's real charge ceiling - the one eManager already works out (the "the inverter is the limit" line in diagnostics) - instead of an over-read history estimate that picked up solar-boosted and older nights. So a normal night at the inverter's max no longer shows as slow. Automatic, nothing to set.

## 0.30.0
- **"Typical charge power" now comes from your inverter settings, not a guess from history.** The "charging slower than usual" alert used to compare against the fastest half-hours it had ever seen (which over-read: solar charging the battery on DC, plus older data), so a normal night at the inverter's real ceiling looked slow. Now it uses the inverter's charge / AC limit, and grid charging in the plan is capped by the inverter's AC rating too - so the plan's charge timing is accurate and the false alert stops. Set "charge power" / "inverter limit" in Settings - inverter for it to match your hardware.
- **Risk attitude: instant selection and a full-width card.** Picking an option now highlights immediately (the save and replan run in the background) instead of waiting ~30s, and the card spans the row so it no longer looks lopsided.

## 0.29.0
- **Risk attitude is now self-tuning by default.** eManager already works out each night which approach (cautious / balanced / bold) would have been cheapest on your real days - now it applies that automatically, so it adapts on its own instead of sitting on a fixed setting. A new "Risk attitude" control in Settings lets you override when you want: "bold" charges less from the grid and leans more on the battery, while "automatic" (the default) keeps picking the cheapest for you.

## 0.28.0
- **Heating moved to its own tab.** The Wiser heating overview is no longer on the Now tab — it now has a dedicated "Heating" tab that appears only when a heating device is set up. Room-by-room temperatures, what's calling for heat, and hot water, all in one place (and room for more heating features later).

## 0.27.0
- **Home heating overview (Wiser).** The Now tab shows a read-only heating card: every Wiser room with its temperature and whether it's calling for heat, plus hot water and overall demand. Rooms are detected automatically — just add a "Home heating" device (Wiser), nothing else to configure. eManager doesn't control heating (with an oil boiler it saves no electricity).

## 0.26.0
- **Learning screen: forecast vs actual charts.** The Learning tab now shows two day-by-day charts up front — solar (forecast vs measured) and use (actual, predicted and learned). "Learned" is the raw forecast after the learning correction, so you can watch it sit closer to reality than the plain prediction. The comparison window is extended to 14 days.

## 0.25.0
- **Setup status card** in Settings: an at-a-glance checklist of what's connected and what's left — required for the plan (inverter, weather, tariff) and optional extras (fuse, notifications, EV, hot water) — each with a quick edit/add button. Turns a bare "missing device" error into a friendly checklist.

## 0.24.0
- **Tariff presets (UK + Poland).** In the tariff settings, pick your plan from a dropdown and eManager fills the
  time bands, cheap window and currency for you — no more typing hours by hand. UK: Flat, Economy 7/10, Power NI,
  Octopus Go / Intelligent Go / Cosy / Flux. Poland: G11, G12, G12w, G13. The rates are typical starting values;
  adjust the pence/grosze to match your bill.
## 0.23.0
- **EV charge optimiser.** The car charger now plans, not just pauses. In Control/Trial mode eManager charges the
  car in the cheap window up to a **target %** (reading the car's battery from Home Assistant) and stops there. New
  per-charger options under Devices: **Charge car to (%)**, **Use surplus solar** (charge from free daytime export,
  house battery first), and **Ready by (departure)** (don't start after that time). Still fuse-aware, still "Charge
  now", still OCPP-only control. Set the car's battery-SOC entity on the charger to use the target.
## 0.22.0
- The daily write-limit knob is gone from the screen. The limit is now a silent, inverter-aware safety cap: lower for inverters whose settings wear EEPROM (Solis, SolaX), looser for others (GivEnergy). In normal use it is never reached; it only guards against a runaway loop.

## 0.21.0
- Add "Debug log" download (Settings → Backup): version, mode, devices with entities, last error and recent log entries – for troubleshooting. Never contains the HA token or URL.

## 0.20.1
- Fix: the "Restore from file" button in Settings → Backup did nothing when clicked (the Settings view skipped its wiring). Restore now works.

## 0.20.0
- **Backup & restore** (Settings → Backup): download all your history, learned data, change log, reports and
  settings as one file, and restore it on another install — for example when moving from a manually-installed
  add-on to the GitHub version. No terminal, nothing lost. The file never contains the Home Assistant token or URL.
- Docs: the Contents list is now plain text (Home Assistant's doc viewer doesn't follow in-page links).
- The add-on's "Visit … page for more details" now links to the GitHub repository.
## 0.19.0
- **GivEnergy control (GivTCP)**: eManager can now set GivEnergy itself, not just advise. In Control (or Trial)
  mode it executes the same plan it would for any inverter, written the GivTCP way: it sets charge time-slot 1
  (start/end), the charge **target SOC**, and turns grid charging on in the cheap window / off outside it
  (self-use). It writes only what changed, respects the daily write limit, logs every change and can notify.
  Map the GivTCP entities under Devices → inverter: charge start/end slot (`time`/`select`), target SOC
  (`number`) and the AC-charge switch (or mode `select`). Monitor mode still writes nothing.
## 0.18.0
- **Octopus Energy tariffs, including Agile**: in the tariff settings pick **Octopus Energy** as the price source
  and choose your `event.octopus_energy_electricity_…_current_day_rates` entity. eManager then reads the real
  half-hourly prices for today and tomorrow straight from the Octopus Energy integration and plans against the
  actual price curve – no need to type rate rows. Agile Export / Flux export prices work too (pick the
  `…_export_current_day_rates` entity). Beyond tomorrow the plan falls back to the average (or your typed rates).
  Prices are read only; nothing is written anywhere.

## 0.17.0
- **Smart hot-water control (myenergi Eddi)**: in Control or Trial mode eManager now decides when to let the Eddi
  take surplus solar for hot water. The battery comes first – water can be heated cheaply at night or by oil – so the
  Eddi is only allowed to divert when the forecast is **optimistic**: the plan (the same 24-member forecast ensemble
  as the rest of eManager) expects the battery to reach almost full **and** leave spare solar that would otherwise be
  exported at ~10 p. It switches the Eddi's operating mode between *Normal* and *Stopped*, at most once or twice a day.
  The **Hot water (Eddi)** switch unlocks once an Eddi with an operating-mode entity is in Devices.
- **Currencies**: pick **£ / € / zł / $** in the tariff settings. Every amount in the app, the change log and the
  published sensors uses it. Prices are still entered in the minor unit (pence / cents / grosze).
- **English add-on description** in the store.
- **Source-available licence** (`LICENSE`) and a documentation contents list on GitHub.

## 0.16.0
- **EV chargers popular in the UK, ready to connect**: templates for **myenergi Zappi, Ohme, Wallbox, Easee,
  Hypervolt, Pod Point, Tesla Wall Connector** and **Zaptec (cloud)**. eManager recognises the integration from the
  entity names and fills in power, status, car connected, mode and session energy by itself; most chargers now show
  up under **Found in your home**. They are read-and-advise: the plan counts the car, but eManager writes nothing to
  them.
- **Control stays OCPP-only**: eManager pauses the car by setting the current limit to 0 A, which cloud integrations
  refuse or don't offer. A charger whose current limit comes from OCPP (`…_maximum_current`) is still controlled even
  if its brand was picked as, for example, Zaptec Go 2. The Documentation has a table of chargers and integrations.

## 0.15.4
- **Settings, tidied up**: four plain groups – **Status**, **How eManager works**, **Your home**, **App and data** –
  half the length it was. When everything works, the diagnostics show one green line with *Show details*; a problem
  opens them by itself. Rarely used options (detailed log, how often to recalculate) sit under *More options*. The
  technical view (inverter now with entity names, every device's entities) is folded at the bottom.
- Notifications show phones by name (*Pixel 8*, *iPad*) and the kinds as small labels instead of one long sentence.

## 0.15.3
- **Fewer tabs**: the tab bar now has five – Now, Plan, Reports, Why, Learning. **Devices, Change log and History**
  moved into **Settings** (gear icon): a switch at the top moves between General · Devices · Change log · History
  (two by two on a phone). Old links such as `#urzadzenia`, `#zmiany` and `#historia` still open the right page.
- Solar forecast sources: a source that needs no key now says **"no API required" / "nie potrzeba klucza API"**.

## 0.15.2
- **"eManager vs reality" no longer shows nonsense percentages** such as "-1803 %". The percentage of the possible
  saving is shown only after 3 days of comparison, when there was at least 20 p a day to save between fixed TOU
  and the perfect plan, and only between -100 % and 100 %. Otherwise the card shows the difference in pounds a day against fixed TOU – for
  example after a single day with a power cut or a battery swap.

## 0.15.1
- **New option: "Use the battery earlier"**. Inside its charge window the inverter keeps the battery for later,
  so a battery that is full at 06:00 still leaves the house on the grid until 08:00. eManager now costs ending
  the window as soon as charging is done, across the same 24 possible futures as every other option, and
  suggests it (e.g. *01:00–08:00 → 01:00–06:00*) only when it is cheaper – typically a full battery before a
  sunny day, whose energy would otherwise push solar out to the grid at the export price. In winter the battery's
  energy is worth more in the day, so the normal window stays. When the full window is needed again, eManager
  puts it back.

## 0.15.0
- **Deye and Huawei inverters, ready to connect**: two new drivers in **Devices → Inverter and battery → Brand**.
  *Deye / Sunsynk – Solarman* (Solarman integration, profiles `deye_p3` / `deye_hybrid`, e.g. SUN-8K-SG04LP3) and
  *Huawei SUN2000 – Huawei Solar* (Huawei Solar integration). eManager recognises the integration from the entity
  names and fills in battery level, solar, house load, battery and grid power, daily import/export, battery
  current, voltage, temperature and health, minimum level, BMS limits and PV strings by itself.
- **Deye and Huawei are read-and-advise**: eManager plans and tells you what to set; Apply and Control don't write
  to these inverters (their schedules work differently from Solis). Fields the integration doesn't have stay empty
  instead of being guessed.
- **The most popular UK inverters too** (read and advise): *GivEnergy – GivTCP*, *Fox ESS – foxess_modbus*,
  *Sunsynk / Deye – Sunsynk add-on (kellerza)*, *SolarEdge – SolarEdge Modbus Multi* and *Tesla Powerwall*. Each is
  recognised from its entity names and filled in automatically; SolarEdge gets two Template helpers in the
  Documentation. When two drivers match equally, eManager picks the one that never writes.
- **Huawei house load**: a step-by-step Template helper in the Documentation (no files to edit).
- **Better detection for everyone**: a phone or vacuum battery can't be taken for the home battery any more, a daily
  energy sensor (kWh) is never taken for a power reading (W), and when two drivers match equally the one that
  recognises more of your entities wins.

## 0.14.4
- **Installs on older x86 computers and virtual machines too**: NumPy is held below 2.4, whose ready-made x86
  packages need an x86-64-v2 processor and stopped the add-on with "NumPy was built with baseline optimizations
  (X86_V2) but your machine doesn't support". No change on HA Yellow / Raspberry Pi.

## 0.14.3 – first public release
- **Plan for the next 48 hours** for a home battery with solar and a time-of-use tariff: when to charge from the
  grid, how far, and when the sun will do it instead – with plain-language reasons and the money involved.
- **Brain**: exact optimiser over battery levels in 30-minute slots (inverter AC limit and clipping, efficiency,
  optional battery wear cost), tested against 27 realistic futures; risk measured as a "bad day" (CVaR).
- **Learns your home**: usage model (time of day, weekends and UK bank holidays, temperature), solar forecast
  correction, measured battery capacity and efficiency.
- **Three modes**: Monitor (advice only), Trial (dry run of automatic control) and Control (sets the charge window
  itself, only when needed, within a daily write limit to protect the inverter's EEPROM). Every change is logged.
- **Devices**: connect your inverter, battery, solar forecast (Solcast), weather, tariff, hot water (myenergi
  Eddi), heating oil and an OCPP EV charger from the app – with automatic entity detection for Solis
  (ESPHome, Solax Modbus, Solis Modbus).
- **Screens**: Now, Plan, Reports, Devices, Why, Learning, History, Changes; Polish and English; light and dark.
