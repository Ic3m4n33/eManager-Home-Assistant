// „Nadwyżka słońca” i „Ciepła woda”: w nocy znikają z Teraz (przebieg dnia jest w Dlaczego), rano wracają, a awarię widać zawsze.
// Użycie: node night_cards.js http://127.0.0.1:PORT [katalog na zrzuty]     Kod 1, gdy coś się nie zgadza.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_, OUT] = process.argv, bad = [];
const SIZES = {telefon: [390, 844], tablet: [820, 1180]};
const HIST = [["17:20", "nie_swieci"], ["15:30", "brak_slonca"], ["14:49", "siec", 320], ["13:10", "woda", 2400], ["11:40", "auto", 3100], ["10:20", "bateria"]];
const zd = (pl, en) => ({pl, en}), NIC = zd("Panele nie dają teraz prądu, więc nie ma nadwyżki słońca do podziału.", "The panels are giving no power now, so there is no surplus sun to share."), WODA = zd("Słońce (2,4 kW) najlepiej dać teraz na ciepłą wodę.", "The sun (2.4 kW) is best used for hot water now.");
const NOC = {stan: "czeka", bez_slonca: "zero", noc: true, blad: false, nadwyzka: 0, dom_w: 293, teraz_w: 0, siec_w: 5, grzalka_w: 0};
// [godzina, nadwyżka, eddi, karta słońca na Teraz?, karta wody na Teraz?, co musi być na karcie wody]
const CASES = {
  noc: ["22:47", {noc: true, stan: "nie_swieci", zdanie: NIC}, NOC, 0, 0],
  noc_grzeje: ["02:10", {noc: true, stan: "nie_swieci", zdanie: NIC}, {...NOC, stan: "tani_prad", grzalka_w: 2800}, 0, 1, /tanim prądem|cheap power/],
  noc_grzeje_sama: ["23:10", {noc: true, stan: "nie_swieci", zdanie: NIC}, {...NOC, grzalka_w: 2800}, 0, 1, /(nie włączył jej eManager|eManager didn't turn it on).*2[.,]80? kW/],
  noc_brak_eddi: ["22:47", {noc: true, stan: "nie_swieci", zdanie: NIC}, {...NOC, stan: "niedostepna", bez_slonca: null, dom_w: null, teraz_w: null, siec_w: null, grzalka_w: null}, 0, 1, /brak połączenia z Eddi|no connection to the Eddi/],
  noc_eddi_nie_slucha: ["22:47", {noc: true, stan: "nie_swieci", zdanie: NIC}, {...NOC, blad: true}, 0, 1, /nie przyjmuje|isn't accepting/],
  noc_brak_ct: ["22:47", {noc: true, stan: "brak_odczytu", zdanie: NIC}, {...NOC, stan: "odczyty"}, 0, 1, /CT/],
  rano: ["09:10", {noc: false, stan: "brak_slonca", zdanie: zd("Nie ma teraz nadwyżki słońca do podziału: wszystko, co dają panele, zużywa dom.", "There is no surplus sun to share right now: the house uses everything the panels give.")}, {...NOC, noc: false, bez_slonca: null, teraz_w: -120}, 1, 1],
  poludnie: ["12:30", {noc: false, stan: "woda", zdanie: WODA}, {...NOC, noc: false, stan: "slonce", bez_slonca: null, nadwyzka: 3, teraz_w: 2400, grzalka_w: 2400}, 1, 1],
  poludnie_panele_zero: ["12:30", {noc: false, stan: "nie_swieci", zdanie: NIC}, {...NOC, noc: false}, 1, 1],
  poludnie_brak_paneli: ["12:30", {noc: false, stan: "brak_pv", zdanie: zd("Nie ma odczytu mocy paneli.", "There is no reading of the panels' power.")}, {...NOC, noc: false, bez_slonca: "brak_pv"}, 1, 1],
  stary_stan: ["22:47", {stan: "nie_swieci", zdanie: NIC}, {...NOC, noc: undefined}, 1, 1]};      // zanim po aktualizacji minie pierwsza minuta

(async () => {
  const b = await chromium.launch({args: ["--no-proxy-server"]});
  const one = async (size, lang, name) => {
    const [hour, sun, eddi, wantSun, wantWater, text] = CASES[name], say = (m) => bad.push(`${size} ${lang} ${name}: ${m}`), T = lang === "pl" ? ["Nadwyżka słońca", "Ciepła woda", "Dokąd szło słońce"] : ["Surplus sun", "Hot water", "Where the sun went"];
    const p = await b.newPage({viewport: {width: SIZES[size][0], height: SIZES[size][1]}, locale: "en-GB", colorScheme: "dark"});
    p.on("pageerror", (e) => say(`błąd strony: ${e.message}`));
    await p.addInitScript((l) => localStorage.setItem("emanager-jezyk", l), lang); await p.route("**/em3d.js*", (r) => r.abort());
    await p.route("**/api/stan", async (r) => { const x = await (await r.fetch()).json(), day = x.wynik.czas.slice(0, 10);
      Object.assign(x.status, {sterowanie: {tryb: "sterowanie", przycisk: true}, eddi, nadwyzka: {tryb: "sterowanie", kolejnosc: "oplacalnosc", steruje: true, auto: true, woda: true, czas: `${day}T${hour}`,
        kolej: [{co: "siec", nazwa: zd("sieć", "grid"), p: 10, powod: zd("cena sprzedaży teraz", "export price now")}], historia: HIST.map(([t, stan, w]) => ({czas: `${day}T${t}`, stan, pula_w: w || 0})), ...sun}}); r.fulfill({json: x}); });
    await p.goto(URL_ + "/#teraz"); await p.waitForSelector("#flowCard", {timeout: 20000}); await p.waitForTimeout(300);
    const look = () => p.evaluate(() => { const v = document.querySelector("#view"); v.querySelectorAll("details").forEach((d) => { d.open = true; }); return {names: [...v.querySelectorAll("section")].map((s) => (s.querySelector("h2,b") || {}).textContent || ""), txt: v.innerText, wide: document.documentElement.scrollWidth - innerWidth}; });
    if (OUT && lang === "en") await p.screenshot({path: `${OUT}/${name}-${size}.png`, fullPage: true});
    const now = await look(), n = (l, t) => l.names.filter((x) => x.startsWith(t)).length;
    if (n(now, T[0]) !== wantSun) say(`karta „${T[0]}”: ${n(now, T[0])}, a powinno być ${wantSun}`);
    if (n(now, T[1]) !== wantWater) say(`karta „${T[1]}”: ${n(now, T[1])}, a powinno być ${wantWater}`);
    if (text && !text.test(now.txt)) say(`na karcie wody brakuje ${text}`);
    await p.evaluate(() => { location.hash = "dlaczego"; }); await p.waitForTimeout(400); const why = await look(), past = n(why, T[2]);
    if (past !== (sun.noc ? 1 : 0)) say(`przebieg dnia w Dlaczego: ${past}`);
    for (const t of ["14:49", "13:10", "11:40", "10:20"]) if ([now, why].filter((l) => l.txt.includes(t)).length !== 1) say(`decyzja z ${t} ma być na jednym ekranie`);
    for (const l of [now, why]) { if (l.wide > 0) say("strona za szeroka"); if (/NaN|undefined|\b(wd|sn)_[a-z]/.test(l.txt)) say("pusta wartość albo surowy klucz"); }
    if (OUT && name === "noc" && lang === "en" && past) await (await p.$("#sunPast")).screenshot({path: `${OUT}/dlaczego-${size}.png`});
    await p.close();
  };
  const all = Object.keys(SIZES).flatMap((s) => ["en", "pl"].flatMap((l) => Object.keys(CASES).map((c) => [s, l, c])));
  await Promise.all(Array.from({length: 5}, async () => { while (all.length) { const j = all.shift(); try { await one(...j); } catch (e) { bad.push(`${j.join(" ")}: ${e.message}`); } } }));
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0);
})();
