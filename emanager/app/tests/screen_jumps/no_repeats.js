// Jedna informacja = jedno okno. Każda wartość dostaje niepowtarzalną liczbę i musi być widoczna na dokładnie jednej zakładce
// (rozwinięte są też wszystkie „Szczegóły”). Użycie: node no_repeats.js http://127.0.0.1:PORT      Kod 1, gdy coś się powtarza albo zniknęło.
// Nowa informacja na ekranie? Dopisz ją do WHERE razem z zakładką, na której ma być.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_] = process.argv, bad = [];
const TABS = ["teraz", "plan", "raporty", "dlaczego", "nauka", "ogrzewanie", "ustawienia", "urzadzenia", "powiadomienia", "diagnostyka", "zmiany", "historia", "aplikacja"];
const SIZES = {telefon: [412, 820], tablet: [820, 1100], komputer: [1280, 900]};
const FLOW = {pv: 0, dom: 1370, siec: 4730, bateria: 3310, koszt_teraz_ph: 87, cena_teraz: 18.4, eksport_cena: 15, soc: 47, soh: 96, siec_znana: true, bateria_znana: true, brakuje: [],
  bilans: {ok: true, roznica_w: 137, straty: true}, przylacze: {proc: 23, a: 19, max: 83}, falownik: {w: 3470, kierunek: "pobiera", backup: 0, max: 5000, proc: 71, szac: true},
  temp_falownika_c: 41.7, napiecie_baterii_v: 52.9, prad_baterii_a: 63.4, temp_baterii: [{nr: 1, c: 17.3}, {nr: 2, c: 19.6}],
  urzadzenia: [{id: "eddi", kategoria: "ciepla_woda", marka: "eddi", nazwa: "Eddi", w: 2760, stan: "Diverting", temp: 53}, {id: "auto", kategoria: "ev", marka: "zaptec", nazwa: "Zaptec", w: 7130}]};
// co → [tekst na ekranie, zakładka]. Dwie zakładki po przecinku tylko tam, gdzie Paweł chce tę samą liczbę na Teraz (2026-12-30: „Dziś w nocy” wraca na Teraz)
const WHERE = {"ocena dnia": ["cost £1.43 more", "nauka"], "powód oceny": ["£1.21, came from the sun: 8.3 kWh expected, 3.9 kWh made", "nauka"], "wykres 24 h": ["Next 24 hours", "teraz"], "moc domu": ["1.37 kW", "teraz"], "moc sieci": ["4.73 kW", "teraz"], "moc baterii": ["3.31 kW", "teraz"], "poziom baterii": ["Battery 47%", "teraz"], "temperatura falownika": ["41.7 °C", "teraz"],
  "napięcie baterii": ["52.9 V", "teraz"], "prąd baterii": ["63.4 A", "teraz"], "moc grzałki": ["2.76 kW", "teraz"], "moc ładowarki": ["7.13 kW", "teraz"], "koszt do teraz": ["So far £2.67", "teraz"],
  "koszt całego dnia": ["Whole day (forecast) £3.79", "teraz"], "koszt jutra": ["Tomorrow (forecast) £4.13", "teraz"], "godziny ładowania w falowniku": ["01:07–07:53", "teraz"], "słońce jutro": ["7.37 kWh", null], "procent przed ładowaniem": ["Battery before charging 34%", "teraz"], "słońce jutro na Teraz": ["Sun tomorrow 7.4 kWh", "teraz"], "słońce jutro (powód)": ["about 7.4 kWh", "dlaczego"],
  "zużycie jutro": ["about 18.7 kWh", "teraz,dlaczego"], "pojemność zmierzona": ["Capacity 19.3 kWh", "raporty"], "kondycja baterii": ["Condition 93%", "raporty"], "zdrowie wg falownika": ["SoH 96%", "raporty"], "sprawność": ["Efficiency 91%", "raporty"],
  "pobór dziś": ["13.9 kWh", "teraz"], "średnia temperatura pokoi": ["18.9°", "ogrzewanie"], "opłata stała": ["13.80 p", "urzadzenia"], "ostatni zapis": ["09:41", "teraz"], "prąd dla auta": ["17.9 kWh", "plan"], "koszt auta": ["£876.54", "plan"], "koszt baterii na godzinę": ["£765.43", "plan"], "koszt zmywarki": ["£87.65", "plan"], "koszt innej taryfy": ["£34.98", "raporty"], "oszczędność na rok": ["£512", "raporty"], "zysk pompy": ["about 37 p", "plan"], "godziny pompy": ["16:00–18:30", "plan"],
  "prąd dla drugiego auta": ["8.7 kWh", "plan"], "tanie godziny Octopusa": ["6.7 p", "plan"], "sesja Octopusa": ["£987.65", "plan"], "zapas przed burzą": ["83%", "plan"], "wezwanie Axle": ["£126.50", "plan"], "poziom wezwania": ["down to 62% battery", "plan"], "ostatnie wezwanie Axle": ["£143.21", "plan"],
  "koszt obwodu": ["£7.77", "raporty"], "udział obwodu": ["31% of the total", "raporty"], "ostrzeżenie obwodu": ["Fridge has used no electricity since 05:17", "teraz"], "podpisane obwody": ["Labelled circuits 4", "urzadzenia"], "słońce do sieci": ["6.3 kWh of sun may go", "teraz"]};

async function run(b, size) {
  const p = await b.newPage({viewport: {width: SIZES[size][0], height: SIZES[size][1]}, locale: "en-GB"});
  p.on("pageerror", (e) => bad.push(`${size}: błąd strony: ${e.message}`));
  await p.addInitScript(() => localStorage.setItem("emanager-jezyk", "en"));
  await p.route("**/em3d.js*", (r) => r.fulfill({contentType: "text/javascript", body: `export function mount(host){const c=document.createElement("canvas"),t=document.createElement("div");host.append(c,t);
    return{set(s){t.innerHTML=Object.values(s.tags||{}).map((x)=>x.h).join(" ")},lost:false,destroy(){c.remove()}}}`}));
  await p.route("**/api/przeplyw", async (r) => { const x = await (await r.fetch()).json(); r.fulfill({json: Object.assign(x, FLOW)}); });
  await p.route("**/api/wykres", async (r) => { const x = await (await r.fetch()).json();       // jeden dzień: kuchnia 777 p z 2506 p
    x.obwody.dni = {[x.dzis]: {"sensor.vue_kuchnia": [31, 777], "@reszta": [69, 1729]}}; r.fulfill({json: x}); });
  await p.route("**/api/stan", async (r) => { const x = await (await r.fetch()).json(), w = x.wynik, day = w.czas.slice(0, 10);
    Object.assign(x.status, {eddi: {stan: "pobor", nadwyzka: 0, dom_w: 1370, teraz_w: 0, siec_w: 4730, grzalka_w: 2760}, ev: {stan: "czeka", cel: 80, soc: 40}, sterowanie: {tryb: "sterowanie", przycisk: true},
      ostatni_zapis: {czas: day + "T09:41:00", zrodlo: "auto", wynik: "ok", opis: {pl: "Okno", en: "Window"}, zmiany: []}});
    Object.assign(w.noc, {rodzaj: "full", start_proc: 34, pv_zakres: null, pv_jutro_kwh: 7.37, zuzycie_jutro_kwh: 18.7, falownik_okno: ["01:07", "07:53"], falownik_laduje: true});
    Object.assign(w.koszt_dzis, {do_teraz_p: 267, koniec_dnia_p: 379, jutro_p: 413, import_kwh: 13.9});
    x.status.zamiary = {wyjazd: null, pelna: {o: "17:00", proc: 95, codziennie: false}, sprzety: {}, zlecenia: []};
    w.zamiary = {pelna: {o: "17:00", proc: 95, bedzie_proc: 95, koszt_p: 76543}, sprzety: [{rodzaj: "zmywarka", kwh: 1, h: 2, skad: "domyslne", noc: false, start: day + "T13:00", koszt_p: 7.3, teraz_p: 8765, godziny: [[day + "T13:00", 7.3]]}]};
    w.pompa_plan = {wykonuje: true, sprzedaz_oplaca: null, godziny: [{od: day + "T16:00", do: day + "T18:30", zamiar: "oszczedzaj", zysk_p_kwh: 37.3}]};
    w.powtorka = {dni: [["bardzo_dobra", "nic", 3], ["slaba", "slonce_mniej", 143]].map(([s, powod, p], k) => ({data: `2026-12-1${k + 1}`, rzeczywistosc_p: 300, stale_p: 400, sufit_p: 200, zapisy_rzeczywiste: 1, emanager: {balanced: {koszt_p: 250, zapisy: 2}},
      ocena: {slowo: s, strata_p: p, powod, powod_p: 121, prognoza_kwh: 8.3, bylo_kwh: 3.9}}))};
    w.auto_plan = {wykonuje: true, do: day + "T23:45", potrzeba_kwh: 17.9, koszt_p: 87654, zabraknie_kwh: 0, godziny: [{od: day + "T22:00", do: day + "T23:30", kwh: 17.9, koszt_p: 87654, skad: "siec"}]};
    w.auto_plany = {b: {nazwa: "Second car", wykonuje: true, do: day + "T23:45", potrzeba_kwh: 8.7, koszt_p: 113, zabraknie_kwh: 0, godziny: [{od: day + "T22:00", do: day + "T23:30", kwh: 8.7, koszt_p: 113, skad: "siec"}]}};
    w.octopus = {tanie: [{od: day + "T14:30", do: day + "T15:00", p: 6.7}], sesje: [{od: day + "T17:00", do: day + "T18:00", rodzaj: "dol", moja: true, p: 98765}], za_maly_bezpiecznik: false};
    w.axle = {kto: "emanager", tryb: "sterowanie", moze: true, liczy: true, oplaca: true, stan: "ok", kier: "export", stawka_p: 1000, dno: 62, cel: 62, kwh: 12.65, od: day + "T18:30", do: day + "T19:30", historia: {od: "2026-12-10T17:00:00", do: "2026-12-10T18:00:00", kwh: 14.3, p: 14321, ile: 1, miesiac_p: 14321}};
    w.burza = {od: day + "T20:00", do: day + "T23:00", rodzaj: "wiatr", poziom: 3, zapas: 83};
    Object.assign(w.raporty.bateria, {pojemnosc_teraz: 19.3, zdrowie_proc: 93, sprawnosc: .91});
    w.nadmiar = {od: day + "T00:00", do: day + "T23:59", kwh: 6.3, jutro: false};
    w.obwody = {podwojne: null, ostrzezenia: [{encja: "sensor.vue_lodowka", co: "stoi", tekst: {pl: "Lodówka", en: "Fridge has used no electricity since 05:17."}}]};
    w.ogrzewanie = {pokoje: [{nazwa: "Room", grzeje: true, temp: 18.9, cel: 20}], pokoi: 1, grzeje: 1, srednia_temp: 18.9};
    r.fulfill({json: x}); });
  await p.route("**/api/taryfy", (r) => r.fulfill({json: {lista: [], obecna: {}, trwa: null, wynik: {od: "2026-12-01", do: "2026-12-02", ile: 2, daty: ["2026-12-01", "2026-12-02"], taryfy: [{id: "obecna", dom: 150, stala: 60, dni: [1, 2]}, {id: "a", nazwa: "Go", dom: 55, stala: 60, dni: [1, 2]}]},
    rok: {dzis: {rok_p: 90000, miesiace: Array(12).fill(7500)}, po: {rok_p: 38800, miesiace: Array(12).fill(3000)}, taniej_p: 51200, stare_p: 0, zmierzone: [1], zu_rok: 4000, pv_rok: 3000}}}));
  await p.goto(URL_); await p.waitForFunction(() => S.data && S.flow, null, {timeout: 20000});
  const seen = {};
  for (const t of TABS) {
    await p.evaluate(async (t) => { location.hash = t; }, t); await p.waitForTimeout(700); await p.waitForFunction(() => !document.querySelector("#view .spin") && (S.tab !== "raporty" || S.HR) && (S.tab !== "urzadzenia" || S.dev), null, {timeout: 15000});
    seen[t] = await p.evaluate(() => { document.querySelectorAll("#view details").forEach((d) => d.open = true); return document.querySelector("#view").innerText.replace(/[\s\u00a0]+/g, " "); });
    if (seen[t].length < 40) bad.push(`${size} ${t}: pusta zakładka`);
  }
  for (const [what, [text, tab]] of Object.entries(WHERE)) {
    const got = TABS.filter((t) => new RegExp("(^|[^0-9.])" + text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).test(seen[t]));
    if (got.join() !== (tab || "")) bad.push(`${size}: ${what} (${text}) jest na: ${got.join(", ") || "żadnej zakładce"}, a powinno być na: ${tab || "żadnej"}`);
  }
  // grafika energii ma mówić, ile dostaje bateria i ile gdzie idzie: w zdaniu nad makietą, na etykietach w makiecie i w polach obok (powtórzenie w tym jednym obrazie jest celowe)
  await p.evaluate(() => { location.hash = "teraz"; }); await p.waitForSelector("#h3say b");
  const pic = await p.evaluate(() => Object.fromEntries([["zdanie", "#h3say"], ["etykiety", "#h3d"], ["pola", "#flowBox .h3s"]].map(([k, q]) => [k, document.querySelector(q).innerText.replace(/[\s\u00a0]+/g, " ")])));
  for (const [k, want] of Object.entries({zdanie: ["3.31 kW", "1.37 kW"], etykiety: ["3.31 kW", "4.73 kW", "1.37 kW", "7.13 kW", "47%"], pola: ["3.31 kW", "4.73 kW", "1.37 kW"]}))
    want.filter((v) => !pic[k].includes(v)).forEach((v) => bad.push(`${size}: na grafice energii (${k}) brakuje ${v}: ${pic[k]}`));
  await p.close();
}
(async () => { const b = await chromium.launch({args: ["--no-proxy-server"]}); await Promise.all(Object.keys(SIZES).map((s) => run(b, s)));
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0); })().catch((e) => { console.error(e); process.exit(2); });
