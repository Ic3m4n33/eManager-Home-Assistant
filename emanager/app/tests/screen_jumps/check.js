// Czy ekran przeskakuje przy odświeżaniu? Telefon i tablet, wszystkie zakładki, arkusze urządzeń i kreator.
// Użycie: node check.js http://127.0.0.1:PORT [rozmiar] [zakładka]     Wynik: lista skoków; kod 1, gdy jakiś jest.
// Kotwica przewijania przeglądarki jest wyłączona, bo Safari na iPadzie jej nie ma.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const SIZES = {telefon_maly: [360, 700], telefon: [412, 820], telefon_duzy: [448, 900], tablet_waski: [564, 1000], tablet: [820, 1100], tablet_duzy: [1024, 1290], tablet_poziomo: [1180, 740]};
const TABS = ["teraz", "plan", "raporty", "dlaczego", "nauka", "ogrzewanie", "ustawienia", "urzadzenia", "powiadomienia", "diagnostyka", "zmiany", "historia", "aplikacja"];
const LIMIT = 2;                                     // tyle punktów wolno się przesunąć
const FLOW = [[0, 400, 3700, 3000, 66], [1200, 2345, 1145, 0, 42], [0, 350, 0, -380, 0], [1500, 2700, 0, -1200, 0], [3000, 500, -2500, 0, -25], [0, 20, 10, 0, 0]];
const EDDI = [{stan: "bateria", nadwyzka: 0, dom_w: 90, teraz_w: 0, siec_w: 5, grzalka_w: 0}, {stan: "pobor", nadwyzka: 0, dom_w: 2345, teraz_w: 1234, siec_w: -1534, grzalka_w: 2750},
  {stan: "slonce", nadwyzka: 3.4, dom_w: 350, teraz_w: 80, siec_w: 20, grzalka_w: 0},
  {stan: "czeka", bez_slonca: "zero", nadwyzka: 0, dom_w: 271, teraz_w: -275, siec_w: 290, grzalka_w: 0}, {stan: "slonce", bez_slonca: "brak_pv", nadwyzka: 0, dom_w: 1350, teraz_w: null, siec_w: 1290, grzalka_w: 0}];
const [, , URL_, ONLY, TAB] = process.argv, bad = [];

async function open(b, size, lang, step) {
  const p = await b.newPage({viewport: {width: size[0], height: size[1]}, locale: "pl-PL"});
  await p.addInitScript((l) => { localStorage.setItem("emanager-jezyk", l);
    document.addEventListener("DOMContentLoaded", () => { const e = document.createElement("style"); e.textContent = "*{overflow-anchor:none!important}"; document.head.append(e); }); }, lang);
  // lekka makieta zamiast 3D: ten sam rozmiar, prawdziwa utrata WebGL
  await p.route("**/em3d.js*", (r) => r.fulfill({contentType: "text/javascript", body: `export function mount(host,onLost){const c=document.createElement("canvas");c.className="h3d-canvas";host.append(c);
    const gl=c.getContext("webgl2"),l=()=>onLost();c.addEventListener("webglcontextlost",l);return{set(){},get lost(){return gl.isContextLost()},destroy(){c.removeEventListener("webglcontextlost",l);c.remove()}}}`}));
  await p.route("**/api/przeplyw", async (r) => { const i = step.i, [pv, dom, siec, bateria, k] = FLOW[i % 6], x = await (await r.fetch()).json();
    r.fulfill({json: Object.assign(x, {pv, pv_znane: i % 5 !== 4, dom, siec, bateria, koszt_teraz_ph: k, soc: 48, siec_znana: true, bateria_znana: true, brakuje: [], bilans: {ok: i % 4 < 3, roznica_w: 120 + i % 6 * 400, straty: true},
      przylacze: {proc: i % 6 * 17, a: i % 6 * 14, max: 80}, falownik: {w: 90 + i % 6 * 700, kierunek: bateria > 0 ? "pobiera" : "oddaje", backup: i % 3 ? 35 : 0, max: 5000, proc: i % 6 * 14, szac: true},
      temp_falownika_c: 41.2, napiecie_baterii_v: 52.8, prad_baterii_a: bateria / 52, temp_baterii: [{nr: 1, c: 18.2}, {nr: 2, c: 19}],
      urzadzenia: [{id: "eddi", kategoria: "ciepla_woda", marka: "eddi", nazwa: "Eddi", w: i % 3 ? 0 : 2750, stan: i % 3 ? "Paused" : "Diverting", temp: i % 2 ? 51 : null},
        {id: "auto", kategoria: "ev", marka: "zaptec", nazwa: "Zaptec", w: i % 2 * 7000},
        {id: "pompa", kategoria: "pompa_ciepla", marka: "panasonic_heishamon", nazwa: "Panasonic", w: i % 4 * 700, temp: 28 + i % 5 * 6, temp_co: "zasilanie", robi: ["czeka", "dom", "woda", "odszrania"][i % 4], ...(i % 4 === 1 ? {cop: 4.2} : {})}]})}); });
  await p.route("**/api/stan", async (r) => { const i = step.i, x = await (await r.fetch()).json();
    Object.assign(x.status, {trwa: i % 3 === 1, nastepny: new Date(Date.now() + 9e5).toISOString(), panele: i % 4 === 2 ? {od: "11:20"} : null, eddi: {...EDDI[i % 5], noc: i % 7 === 6}, ev: i % 4 > 1 ? {stan: "teraz", teraz_do: "2026-12-27T08:00", prad: 16} : {stan: "czeka", cel: 80, soc: 40},
      nadwyzka: {noc: i % 7 === 6, tryb: "sterowanie", kolejnosc: "oplacalnosc", steruje: i % 2 > 0, auto: true, woda: true, czas: "2026-12-27T12:00", zdanie: {pl: ["Nie ma teraz nadwyżki słońca.", "Słońce (3,1 kW) najlepiej dać teraz autu: ładowanie go w najtańszych godzinach kosztowałoby 15 p za kWh, a sieć płaci teraz 5 p.", "Bateria sprzedaje teraz prąd do sieci, więc auto i grzałka nie dostają nadwyżki.", "Nie ma odczytu mocy paneli, więc nie wiadomo, czy jest nadwyżka słońca. Dopóki odczyt nie wróci, auto i grzałka jej nie dostają. Sprawdź falownik i jego połączenie z Home Assistant."][i % 4], en: ["There is no surplus sun.", "The sun (3.1 kW) is best used in the car now: charging it at the cheapest rate would cost 15p per kWh, and the grid pays 5p.", "The battery is selling to the grid, so the car and the immersion get no surplus.", "There is no reading of the panels' power, so eManager can't tell whether there is surplus sun. Until it is back, the car and the immersion get none. Check the inverter and its connection to Home Assistant."][i % 4]},
        kolej: i % 3 === 1 ? [["bateria", 27], ["auto", 15], ["woda", 14], ["sieć", 5]].map(([n, p]) => ({co: n, nazwa: {pl: n, en: n}, p, powod: {pl: "tyle kosztuje najtańszy prąd", en: "the cheapest rate costs this much"}})) : undefined, historia: Array.from({length: i % 6}, (_, k) => ({czas: "2026-12-27T1" + k + ":00", stan: "auto", pula_w: 3100}))},
      sterowanie: {tryb: "sterowanie", przycisk: true}}, i % 5 === 4 ? {alarm: {klucz: "alarm_noc", od: "20:00", bateria_w: -900}} : {});
    x.wynik.czas = new Date(Date.now() - [0, 1, 12, 59][i % 4] * 6e4).toISOString().slice(0, 19);
    x.wynik.ogrzewanie = {pokoje: Array.from({length: 11}, (_, k) => ({nazwa: "Pokój " + k, grzeje: (k + i) % 2 === 0, temp: 19 + k / 3, cel: 20})), pokoi: 11, grzeje: 5};
    if (i % 4 === 2 && x.wynik.noc) Object.assign(x.wynik.noc, {zdazy: false, koniec_proc: 88, moc_kw: 2.1});
    const day = String(x.wynik.czas).slice(0, 10);                         // sprzedaż z baterii: kafelek w „Dziś w nocy” pojawia się i znika
    x.wynik.sprzedaz = {tryb: "sterowanie", aktywna: true, min_soc: 50, zysk_p: 60, bloki: i % 3 ? [{od: day + "T16:00", do: day + "T19:00", z: 90, cel: 50, kwh: 5}] : []};
    // plan auta: raz bez auta, raz z jedną, raz z kilkoma godzinami i brakiem
    x.wynik.pompa_plan = i % 5 ? {wykonuje: i % 2 > 0, sprzedaz_oplaca: null, godziny: Array.from({length: i % 3}, (_, k) => ({od: day + "T1" + k + ":00", do: day + "T1" + k + ":30", zamiar: ["oszczedzaj", "magazynuj"][k], zysk_p_kwh: 9.5}))} : null;
    x.wynik.okna_toczone = i % 2 > 0;
    // słońce idzie do sieci: zapowiedź, potem na żywo, potem nic
    x.wynik.nadmiar = i % 3 === 1 ? {od: day + "T00:00", do: day + "T23:59", kwh: 3.4, jutro: false} : null; x.status.nadmiar = i % 3 === 2 ? {w: 2300} : null;
    // zamiary: zapisane życzenia te same, za to wyliczenia zmieniają się i raz ich nie ma
    x.status.zamiary = {wyjazd: null, pelna: {o: "17:00", proc: 100, codziennie: true}, sprzety: {}, zlecenia: [{rodzaj: "pralka", start: day + "T13:00"}]};
    x.wynik.zamiary = {pelna: i % 3 ? {o: "17:00", proc: 100, bedzie_proc: [100, 71][i % 2], koszt_p: 40 + i} : null,
      sprzety: ["zmywarka", "pralka", "suszarka"].map((r) => ({rodzaj: r, kwh: 1, h: 2, skad: "domyslne", noc: false, start: day + "T13:00", koszt_p: i, teraz_p: i % 2 ? 30 : i, godziny: [[day + "T13:00", i], [day + "T14:00", 9]]}))};
    // obwody: ostrzeżenie pojawia się na Teraz i znika
    x.wynik.obwody = {podwojne: i % 3 ? null : {obwody_kwh: 90, dom_kwh: 70, co: "Oven", w_czym: "Kitchen"}, ostrzezenia: Array.from({length: i % 3}, (_, k) => ({encja: "sensor.x" + k, co: "stoi", tekst: {pl: "Lodówka nie pobiera prądu od 05:17. Sprawdź, czy działa i czy jest podłączona.", en: "Fridge has used no electricity since 05:17."}}))};
    // ocena dnia: te same dni (nowy dochodzi raz na dobę), za to inne powody i długość tekstu
    x.wynik.powtorka = {dni: [0, 1, 2].map((k) => [["nic", "slonce_mniej", "bateria"][(k + i) % 3], k]).map(([powod, k]) => ({data: `2026-12-1${k + 1}`, rzeczywistosc_p: 300, stale_p: 400, sufit_p: 200, zapisy_rzeczywiste: 1, emanager: {balanced: {koszt_p: 250, zapisy: 2}},
      ocena: {slowo: ["bardzo_dobra", "slaba", "dobra"][k], strata_p: 40, powod, powod_p: 30, prognoza_kwh: 8.3, bylo_kwh: 3.9}}))};
    x.wynik.auto_plan = i % 4 ? {wykonuje: i % 2 > 0, do: day + "T23:30", potrzeba_kwh: 20, koszt_p: 312, zabraknie_kwh: i % 4 === 3 ? 6.5 : 0, godziny: Array.from({length: i % 4}, (_, k) => ({od: day + "T1" + k + ":00", do: day + "T1" + k + ":30", kwh: 3.6, koszt_p: 54, skad: ["siec", "slonce", "okazja"][k]}))} : null;
    // drugie auto, godziny Octopusa, ostrzeżenie pogodowe i prognoza cen: pojawiają się i znikają
    x.status.ev.auta = {b: {stan: ["czeka", "teraz", "plan"][i % 3], teraz_do: day + "T23:00", prad: 16}};
    x.wynik.auto_plany = i % 3 ? {b: {nazwa: "Drugie", wykonuje: true, do: day + "T23:30", potrzeba_kwh: 9, koszt_p: 99, zabraknie_kwh: 0, godziny: Array.from({length: i % 3}, (_, k) => ({od: day + "T1" + k + ":00", do: day + "T1" + k + ":30", kwh: 3.6, koszt_p: 60, skad: "siec"}))}} : {};
    x.wynik.octopus = {tanie: Array.from({length: i % 3}, (_, k) => ({od: day + "T1" + k + ":00", do: day + "T1" + k + ":30", p: 7})), sesje: i % 2 ? [{od: day + "T17:00", do: day + "T18:00", rodzaj: "dol", moja: true, p: 225}] : [], za_maly_bezpiecznik: false};
    x.wynik.burza = i % 4 > 1 ? {od: day + "T20:00", do: day + "T23:00", rodzaj: "wiatr", poziom: 3, zapas: 80} : null;
    x.wynik.ceny_prognoza = {stan: i % 2 ? "prognoza" : "znane", od: day + "T16:00", dni: 20, blad_p: 1.4 + i % 3, srednia_p: 3};
    r.fulfill({json: x}); });
  // porównanie taryf: raz liczy, raz ma wynik
  await p.route("**/api/taryfy", (r) => { const i = step.i, t = (id, nazwa, k) => ({id, nazwa, dom: 100 * k, auto: 40, woda: 0, eksport: 5, stala: 60, razem: 195 * k, taniej_p: 20, niepewnosc_p: 5 + i, dni: Array.from({length: 20}, (_, d) => 150 + d * k)});
    r.fulfill({json: {lista: [{id: "a", nazwa: "Go", stawki: [{od: "00:30", do: "05:30", pensy: 8.5}, {od: "05:30", do: "00:30", pensy: 29}], eksport: 8, stala: 60}], trwa: i % 3 ? null : {co: "taryfy", proc: 10 * i}, obecna: {stawki: [], eksport: 5, stala: 60, pv_kwp: 5, bateria_kwh: 10},
      wynik: {od: "2026-12-01", do: "2026-12-20", ile: 20, malo: false, auto: true, daty: Array.from({length: 20}, (_, d) => `2026-12-${String(d + 1).padStart(2, "0")}`), taryfy: [t("obecna", null, 1), t("a", "Go", .8 + i % 2 / 10)]}}}); });
  const inv = (n, i) => ({id: n + i, marka: "solis", nazwa: `${n} ${i}`, pelna: `${n} ${i}`, model: "S5", producent: n, integracja: n.toLowerCase(), integracja_nazwa: n, dziala: true});
  const con = ["Solis", "GivEnergy", "Fox"].map((n, k) => ({integracja: n.toLowerCase(), nazwa: n, pewne: k < 2, falowniki: [1, 2, 3, 4, 5, 6].map((i) => inv(n, i))}));
  await p.route("**/api/falowniki", (r) => r.fulfill({json: {rejestr: true, polaczenia: con, urzadzenia: con.flatMap((c) => c.falowniki)}}));
  return p;
}

// zdarzenie odświeżenia: o ile (najwięcej, w każdej klatce) przesunęło się to, na co patrzy użytkownik
const measure = (p, ev, pos) => p.evaluate(async ([ev, pos]) => {
  const wait = (t) => new Promise((r) => setTimeout(r, t)), v = document.querySelector("#view"), max = () => document.documentElement.scrollHeight - innerHeight;
  scrollTo(0, max() * pos); await wait(300);
  let e = null;
  for (let y = .3; y < .9 && !e; y += .07) { const q = document.elementFromPoint(innerWidth * .45, innerHeight * y);
    if (q && v.contains(q) && q !== v && !q.classList.contains("grid") && q.tagName !== "CANVAS" && !q.closest("svg")) e = q; }
  if (!e) return null;
  const what = (e.closest(".card")?.querySelector("h2,b")?.textContent || "").slice(0, 30) + " / " + e.textContent.trim().slice(0, 30), P = [];
  // karty szukamy po nazwie, a nie po kolejności: gdy obok pojawi się nowa, patrzymy dalej na tę samą. Karta, która znikła, nie ma dokąd skoczyć.
  const nm = (x) => x.dataset?.rf ? x.dataset.rf : x.tagName === "SECTION" ? x.id || x.dataset.rf || (x.querySelector("h2") || {}).textContent || "" : "";
  for (let x = e; x !== v; x = x.parentElement) { const k = [...x.parentElement.children], n = nm(x); P.unshift(n && k.filter((c) => nm(c) === n).length === 1 ? n : k.indexOf(x)); }
  const get = () => { let e = v; for (const q of P) e = e && (typeof q === "string" ? [...e.children].find((c) => nm(c) === q) : e.children[q]); return e ? e.getBoundingClientRect().top : null; };
  const t0 = get(); let mx = 0, on = true;
  const f = () => { const g = get(); if (g !== null && Math.abs(g - t0) > Math.abs(mx)) mx = g - t0; if (on) requestAnimationFrame(f); }; requestAnimationFrame(f);
  if (ev === "utrata 3D") { if (H3D) H3D.host.querySelector("canvas").getContext("webgl2").getExtension("WEBGL_lose_context").loseContext(); }
  else await {odczyt: pollFlow, stan: loadState, naglowek: () => keepPlace(renderHeader)}[ev]();
  await wait(ev === "utrata 3D" ? 1000 : 120); on = false;
  return {mx: Math.round(mx), edge: scrollY <= 1 || scrollY >= max() - 2, what};
}, [ev, pos]);

async function tabs(b, name, lang) {
  const step = {i: 0}, p = await open(b, SIZES[name], lang, step), edge = [];
  p.on("pageerror", (e) => bad.push(`${name} ${lang}: błąd strony: ${e.message}`));
  await p.goto(URL_); await p.waitForTimeout(2000);
  for (const t of TABS) {
    if (TAB && t !== TAB) { step.i += t === "teraz" ? 18 : 9; continue; }        // te same dane co w pełnym sprawdzeniu
    await p.evaluate((t) => { location.hash = t; }, t); await p.waitForTimeout(800);
    const y = await p.evaluate(() => scrollY); if (y) bad.push(`${name} ${t}: nowa zakładka nie zaczyna się od góry (${y})`);
    for (const pos of [.45, .75, 1]) for (let k = 0; k < (t === "teraz" ? 6 : 3); k++) { step.i++;
      for (const ev of t === "teraz" ? ["odczyt", "stan", "naglowek"].concat(k === 1 ? ["utrata 3D"] : []) : ["stan"]) {
        const r = await measure(p, ev, pos); if (!r || Math.abs(r.mx) <= LIMIT) continue;
        // na samej górze i samym dole strony nie ma dokąd przewinąć – tylko to wolno pominąć
        (r.edge ? edge : bad).push(`${name} ${lang} ${t} ${pos} ${ev}: ${r.mx} pkt [${r.what}]`); } } }
  console.log(`${name} ${lang}: zakładki sprawdzone, na krawędzi strony: ${edge.length}`);
  if (process.env.EDGE) console.log(edge.join("\n"));
  await p.close();
}

async function sheets(b, name) {
  const p = await open(b, SIZES[name], "pl", {i: 0}), no = (w, x) => bad.push(`${name} arkusz ${w}: ${x}`);
  p.on("pageerror", (e) => no("", "błąd strony: " + e.message));
  await p.addInitScript(() => { window.AN = 0; document.addEventListener("animationstart", (e) => { if (e.animationName === "rise") AN++; }, true); });
  await p.goto(URL_ + "/#urzadzenia"); await p.waitForTimeout(2000);
  const top = () => p.evaluate(() => { const b = document.querySelector("#sheet .body"); return b ? b.scrollTop : 0; });
  for (const k of await p.evaluate(() => Object.keys(S.dev.katalog.kategorie))) {
    await p.evaluate(() => { AN = 0; openSheet(null); }); await p.waitForTimeout(250);
    const press = (q) => p.evaluate((q) => { const x = document.querySelector(q); if (!x) return false; document.querySelector("#sheet .body").scrollTop = 9999; x.click(); return true; }, q);
    if (!await press(`#sheet [data-cat="${k}"]`)) continue;
    await p.waitForTimeout(400); if (await top()) no(k, "krok 2 nie zaczyna się od góry");
    if (await press("#sheet [data-brand]")) { await p.waitForTimeout(500); if (await top()) no(k, "krok 3 nie zaczyna się od góry"); }
    const r = await p.evaluate(async () => { const wait = (t) => new Promise((r) => setTimeout(r, t)), b = document.querySelector("#sheet .body"), out = {};
      b.scrollTop = (b.scrollHeight - b.clientHeight) * .6;
      const q = () => [...document.querySelectorAll("#sheet .body label,#sheet .body b")], i = q().findIndex((e) => e.getBoundingClientRect().top > innerHeight * .4), y = (i) => i < 0 || !q()[i] ? 0 : q()[i].getBoundingClientRect().top;
      const t = y(i); renderSheet(); out.draw = Math.round(y(i) - t);
      const o = [...document.querySelectorAll("#sheet [data-cbopen]")];
      if (o.length > 3) { o[0].click(); await wait(400); o[3].scrollIntoView({block: "center"}); await wait(300); const n = document.querySelector("#sheet .body"), t = o[3].getBoundingClientRect().top; o[3].click();
        out.list = Math.round(o[3].getBoundingClientRect().top - t); out.edge = n.scrollTop <= 1 || n.scrollTop >= n.scrollHeight - n.clientHeight - 2; }
      out.an = AN; closeSheet(); return out; });
    if (Math.abs(r.draw) > LIMIT) no(k, `przerysowanie ${r.draw} pkt`);
    if (Math.abs(r.list || 0) > LIMIT && !r.edge) no(k, `druga lista ${r.list} pkt`);
    if (r.an > 1) no(k, `okno wjeżdża ${r.an} razy`);
  }
  const tick = (w, start, run) => p.evaluate(start).then(() => p.waitForTimeout(700)).then(() => p.evaluate(async (run) => { const b = document.querySelector("#sheet .body"); b.scrollTop = 80; const y = b.scrollTop;
    await new Promise((r) => setTimeout(r, 300)); await eval(run); return document.querySelector("#sheet .body").scrollTop - y; }, run)).then((d) => { if (Math.abs(d) > LIMIT) no(w, `odświeżenie ${d} pkt`); });
  await tick("sprawdzanie", "openCheck('falownik')", "checkTick()"); await p.evaluate(() => { clearTimeout(S.sheet.t); closeSheet(); });
  // obwody: zaznaczanie, rodzaj i „część innego” przerysowują długą listę – to, co pod palcem, zostaje na miejscu
  await p.evaluate(() => openCircuits(null)); await p.waitForTimeout(700);
  for (const q of ["[data-obk]", "[data-obp]", "[data-obon]"]) { const d = await p.evaluate(async (q) => { const e = [...document.querySelectorAll("#sheet " + q)].at(-1); if (!e) return null; e.scrollIntoView({block: "center"});
      await new Promise((r) => setTimeout(r, 200)); const t = e.getBoundingClientRect().top, b = document.querySelector("#sheet .body"), key = e.getAttribute(q.slice(1, -1));
      if (e.type === "checkbox") e.click(); else { e.selectedIndex = e.options.length - 1; e.dispatchEvent(new Event("change")); }
      const n = document.querySelector(`#sheet [${q.slice(1, -1)}="${key}"]`), y = document.querySelector("#sheet .body"); return n ? {d: Math.round(n.getBoundingClientRect().top - t), edge: y.scrollTop >= y.scrollHeight - y.clientHeight - 2} : {d: 0}; }, q);
    if (!d) no("obwody", "brak pola " + q); else if (Math.abs(d.d) > LIMIT && !d.edge) no("obwody", `${q} ${d.d} pkt`); }
  await p.evaluate(() => closeSheet());
  await p.evaluate(() => { openWizard(); }); await p.waitForTimeout(1200);
  for (let k = 1; k <= 5; k++) await tick("kreator " + k, k > 1 ? `document.querySelector('#sheet .body').scrollTop=999;wzGo(${k})` : "0", k === 2 ? "wzTick()" : "renderWizard()");
  console.log(`${name}: dodawanie i edycja urządzeń sprawdzone`); await p.close();
}

(async () => {
  const b = await chromium.launch({args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-proxy-server"]});
  const names = Object.keys(SIZES).filter((n) => !ONLY || n === ONLY), jobs = names.flatMap((n, i) => [() => tabs(b, n, i % 2 ? "en" : "pl"), ...(TAB ? [] : [() => sheets(b, n)])]);
  await Promise.all([1, 2, 3, 4].map(async () => { while (jobs.length) await jobs.shift()(); }));
  await b.close(); console.log(bad.length ? "SKOKI:\n" + bad.join("\n") : "Bez skoków."); process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
