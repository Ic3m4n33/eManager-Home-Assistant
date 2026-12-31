// Odznaczenie, zamiana i usunięcie obwodu przez ekran, a potem patrzymy, co zostało w Raportach (0.38.1: surowa nazwa czujnika i podwójne liczenie).
// Serwer: python serve.py PORT --dwa-liczniki    Użycie: PLAYWRIGHT=… node removed.js PORT [KATALOG_NA_ZDJĘCIA]
// Każdy rozmiar ekranu potrzebuje świeżego serwera, bo test naprawdę zapisuje: node removed.js PORT KATALOG telefon|tablet
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [port, dir, who = "telefon"] = process.argv.slice(2), bad = [];
const ok = (c, t) => { if (!c) bad.push(t); };
(async () => {
  const b = await chromium.launch({args: ["--no-proxy-server"]});
  const p = await b.newPage({viewport: who === "tablet" ? {width: 1024, height: 1100} : {width: 390, height: 844}, deviceScaleFactor: 2});
  p.on("pageerror", (e) => bad.push(e.message));
  await p.addInitScript(() => { try { localStorage.setItem("emanager-jezyk", "pl"); } catch (e) { /* pusta strona */ } });
  const shot = async (sel, n) => dir && (sel ? await (await p.$(sel)).screenshot({path: `${dir}/${who}-${n}.png`}) : await p.screenshot({path: `${dir}/${who}-${n}.png`}));
  const reports = async () => { await p.goto("about:blank"); await p.goto(`http://127.0.0.1:${port}/#raporty`); await p.waitForFunction(() => S.HR && document.querySelector("#obCard"), null, {timeout: 20000}); await p.waitForTimeout(300); return p.$eval("#obCard", (e) => e.innerText); };
  const sheet = async () => { await p.evaluate(() => location.hash = "urzadzenia"); await p.waitForSelector("[data-dev='obwody1']"); await p.click("[data-dev='obwody1']"); await p.waitForSelector("#obq"); };
  const flip = (e) => p.evaluate((x) => { const i = S.sheet.rows.findIndex((r) => r.encja === x); document.querySelector(`[data-obon='${i}']`).click(); }, e);
  const on = () => p.evaluate(() => S.sheet.rows.filter((r) => r.on).map((r) => r.encja).sort());
  const save = async () => { await p.click('#sheet [data-act="save"]'); await p.waitForFunction(() => !S.sheet, null, {timeout: 10000}); };
  const D = "sensor.vue_kuchnia_dzienne_zuzycie", D2 = "sensor.vue_lodowka_dzienne_zuzycie";
  const total = () => p.evaluate(() => Object.values(S.HR.obwody.dni).map((d) => Object.values(d).reduce((a, v) => a + v[0], 0)));
  await reports(); const t0 = await total(); await shot("#obCard", "1-oba-zaznaczone");
  await sheet(); ok(await p.evaluate(() => /zaznaczony też/.test(document.querySelector("#sheet").innerText)), "brak ostrzeżenia, że zaznaczono oba"); await shot(null, "1b-ostrzezenie"); await flip(D); await flip(D2); await save();
  const txt = await reports(); await shot("#obCard", "2-raport-po-odznaczeniu");
  ok(!/sensor\.|Dzienne/.test(txt), "po odznaczeniu w Raportach zostało: " + txt); ok(/Kitchen/.test(txt), "zniknął zostawiony obwód");
  (await total()).forEach((v, i) => ok(Math.abs(v - t0[i]) < 0.02, `suma dnia zmieniła się z ${t0[i]} na ${v}`));
  await sheet(); await p.fill("#obq", "dzienne"); await p.waitForTimeout(400);
  await p.click(`[data-obadd]`); await p.waitForTimeout(200);                                   // licznik dodany → moc tego samego obwodu sama się odznacza, podpis zostaje
  const s1 = await on(); ok(s1.filter((e) => /kuchnia|lodowka/.test(e)).length === 2, "zaznaczone naraz moc i licznik: " + s1);
  const row = await p.evaluate(() => S.sheet.rows.find((r) => r.on && /dzienne/.test(r.encja)));
  ok(row && ["Kitchen", "Fridge"].includes(row.nazwa), "podpis nie przeszedł: " + JSON.stringify(row));
  await p.evaluate(() => [...document.querySelectorAll("#sheet p")].find((e) => /ten sam obwód/.test(e.textContent))?.scrollIntoView({block: "center"})); await p.waitForTimeout(200); await shot(null, "3-wybor");
  ok(await p.evaluate(() => /ten sam obwód/.test(document.querySelector("#sheet").innerText)), "brak wyjaśnienia przy zamianie");
  await flip(row.zamiast); ok((await on()).includes(row.zamiast) && !(await on()).includes(row.encja), "powrót do mocy nie działa");
  await p.evaluate(() => { const r = S.sheet.rows.find((x) => x.encja === "sensor.vue_kuchnia"); r.nazwa = "Nowa kuchnia"; }); await save();
  const t2 = await reports(); ok(/Nowa kuchnia/.test(t2) && !/Kitchen/.test(t2), "stara nazwa została: " + t2);
  const r = await p.evaluate(() => getJSON("api/urzadzenia/usun", {method: "POST", body: JSON.stringify({id: "obwody1"})})); ok(r.ok, "nie usunięto");
  await p.goto("about:blank"); await p.goto(`http://127.0.0.1:${port}/#raporty`); await p.waitForFunction(() => S.HR); await p.waitForTimeout(500);
  ok(!(await p.evaluate(() => /sensor\.|kuchnia/i.test(document.querySelector("main, body").innerText))), "po usunięciu listy coś zostało w Raportach");
  console.log(bad.join("\n") || "ok"); await b.close(); process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(bad.join("\n"), e); process.exit(1); });
