// „Najbliższe 24 godziny” na Teraz: te same liczby co tabela półgodzin na zakładce Plan, także gdy plan jest krótki, pusty albo stary.
// Użycie: PLAYWRIGHT=… node next24.js http://127.0.0.1:PORT
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_] = process.argv, bad = [];
const SIZES = {telefon: [390, 844], tablet: [1180, 820]};
const n = (x) => parseFloat(String(x).replace(/[^0-9.\-−]/g, "").replace("−", "-"));
const polowa = (w) => w.plan.findIndex((p, i) => i > 18 && p.t.slice(14, 16) === "30");      // druga połowa godziny
// co zmienić w planie, zanim zobaczy go strona
const CASES = {
  zwykly: () => {},
  // ładowanie tylko w drugiej połowie godziny: stary wykres brał co drugą półgodzinę i by je zgubił
  pol_godziny: (w) => { w.plan.forEach((p) => { p.stan = "normal"; }); w.plan[polowa(w)].stan = "charge"; w.plan[polowa(w)].import = 1.6; w.plan[polowa(w) + 4].stan = "export"; w.plan[polowa(w) + 4].eksport = 1.1; w.plan[polowa(w) + 4].cena_eks = 15; },
  auto: (w) => { const od = w.plan[6].t, poza = w.plan[60].t; w.auto_plan = {wykonuje: true, do: poza, potrzeba_kwh: 9, koszt_p: 400, zabraknie_kwh: 0, godziny: [{od, do: w.plan[8].t, kwh: 6, koszt_p: 300, skad: "siec"}, {od: poza, do: w.plan[62].t, kwh: 3, koszt_p: 100, skad: "siec"}]}; },
  auto_bez_sterowania: (w) => { w.auto_plan = {wykonuje: false, do: w.plan[9].t, potrzeba_kwh: 9, koszt_p: 300, zabraknie_kwh: 0, godziny: [{od: w.plan[6].t, do: w.plan[8].t, kwh: 6, koszt_p: 300, skad: "siec"}]}; },
  krotki: (w) => { w.plan = w.plan.slice(0, 11); },
  bateria_wylaczona: (w) => { w.plan.forEach((p) => { p.stan = "off"; }); },
  bez_ceny_sprzedazy: (w) => { w.plan.forEach((p) => { delete p.cena_eks; }); },
  od_wpol: (w) => { w.plan = w.plan.slice(parseInt(w.plan[0].t.slice(14, 16)) === 30 ? 0 : 1); },
  od_pelnej: (w) => { w.plan = w.plan.slice(parseInt(w.plan[0].t.slice(14, 16)) === 30 ? 1 : 0); },
  pusty: (w) => { w.plan = []; },
  stary: (w, x) => { x.status.blad = {czas: w.czas, tekst: {pl: "brak odczytu", en: "no reading"}}; },
};

async function one(b, size, name) {
  const p = await b.newPage({viewport: {width: SIZES[size][0], height: SIZES[size][1]}, locale: "en-GB"}), say = (m) => bad.push(`${size} ${name}: ${m}`);
  p.on("pageerror", (e) => say(`błąd strony: ${e.message}`));
  await p.addInitScript(() => localStorage.setItem("emanager-jezyk", "en")); await p.route("**/em3d.js*", (r) => r.abort());
  let stan; await p.route("**/api/stan", async (r) => { const x = await (await r.fetch()).json(); CASES[name](x.wynik, x); stan = x.wynik; r.fulfill({json: x}); });
  await p.goto(URL_ + "/#teraz"); await p.waitForSelector("#flowCard", {timeout: 20000}); await p.waitForTimeout(500);
  const now = await p.evaluate(() => { const c = document.querySelector("#h24card"); if (!c) return null;
    return {txt: c.innerText, za: c.scrollWidth - c.clientWidth, sumy: [...c.querySelectorAll(".h24sum .big")].map((e) => e.innerText), next: c.nextElementSibling && c.nextElementSibling.querySelector("h2").innerText,
      legenda: c.querySelector(".legend").innerText, slupki: [...c.querySelectorAll(".h24 .c")].map((e) => ({proc: e.querySelector(".p").textContent, t: e.querySelector(".t").textContent, tani: e.classList.contains("cheap"), stan: e.title.split(" · ")[2]}))}; });
  const all = await p.evaluate(() => document.querySelector("#view").innerText); if (/NaN|undefined|null|\blg_|\bst_/.test(all)) say("na ekranie jest NaN / undefined / surowy klucz");
  if (name === "pusty") { if (now) say("pusta karta zamiast braku karty"); return p.close(); }
  if (!now) { say("nie ma wykresu"); return p.close(); }
  if (now.za > 1) say(`karta szersza od ekranu o ${now.za}`);
  if (now.next !== "Electricity cost today") say(`pod wykresem ma być koszt dnia, jest ${now.next}`);
  if (name === "stary" && !/Showing the previous plan/.test(await p.evaluate(() => document.body.innerText))) say("brak ostrzeżenia o wcześniejszym planie");
  // zakładka Plan: tabela półgodzin
  await p.evaluate(() => { location.hash = "plan"; }); await p.waitForSelector("#chart", {timeout: 15000});
  const rows = await p.evaluate(() => { const t = document.querySelector("#chart").closest("section").querySelector("table"), h = [...t.tHead.rows[0].cells].map((c) => c.textContent);
    return [...t.tBodies[0].rows].slice(0, 48).map((r) => Object.fromEntries([...r.cells].map((c, i) => [h[i], c.textContent.trim()]))); });
  const k = Object.keys(rows[0]), col = (q) => k.find((x) => q.test(x)), T = col(/^Time/), S = col(/^Battery/), PV = col(/^PV/), U = col(/^(House use|Use|Usage).*kWh/i), G = col(/^(From|Grid)/), E = col(/^(To|Export|Sold)/), C = col(/kWh$/) && k[k.length - 1];
  if (![T, S, PV, U, G, E, C].every(Boolean)) { say(`nieznane kolumny: ${k}`); return p.close(); }
  // półgodziny z tabeli zebrane w pełne godziny: „tomorrow 01:00” i „tomorrow 01:30” to jeden słupek
  const hours = [...rows.reduce((m2, r) => { const h = r[T].slice(0, -3); m2.set(h, [...(m2.get(h) || []), r]); return m2; }, new Map()).values()];
  if (now.slupki.length !== hours.length) say(`słupków ${now.slupki.length}, godzin ${hours.length}`);
  now.slupki.forEach((s, i) => { const a = hours[i][0], st = hours[i].map((r) => r[S].replace("● ", ""));
    if (hours[i].some((r) => n(r[C]) < 20) !== s.tani) say(`${s.t}: kreska taniego prądu ${s.tani}, a cena w Planie ${hours[i].map((r) => r[C])}`);
    const want = st.includes("Grid charging") ? "Grid charging" : st.includes("Export") ? "Export" : st[0];
    if (!a[T].endsWith(s.t) || a["%"] !== s.proc || want !== s.stan) say(`${s.t}: ${s.proc} ${s.stan}, a Plan: ${a[T]} ${a["%"]} ${want}`); });
  const sum = (q) => rows.reduce((x, r) => x + n(r[q]), 0), near = (co, a, b2, d) => { if (!(Math.abs(a - b2) <= d)) say(`${co}: na Teraz ${a}, w Planie ${b2.toFixed(2)}`); };
  near("słońce", n(now.sumy[0]), sum(PV), .3); near("zużycie", n(now.sumy[1]), sum(U), .3); near("z sieci", n(now.sumy[2]), sum(G), .3);
  const eks = (i) => stan.plan[i].cena_eks || 0, auto = name === "auto" ? 300 : 0;
  const koszt = rows.reduce((x, r, i) => x + n(r[G]) * n(r[C]) - n(r[E]) * eks(i), 0) + auto, m = now.sumy[3], pence = (/£/.test(m) ? 100 : 1) * n(m);
  near("koszt", pence, koszt, 8);
  if (name === "pol_godziny" && (!/grid charging/i.test(now.legenda) || !/export/i.test(now.legenda))) say(`legenda: ${now.legenda}`);
  await p.close();
}
(async () => { const b = await chromium.launch({args: ["--no-proxy-server"]});
  for (const s of Object.keys(SIZES)) await Promise.all(Object.keys(CASES).map((c) => one(b, s, c)));
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0); })().catch((e) => { console.error(bad.join("\n"), e); process.exit(2); });
