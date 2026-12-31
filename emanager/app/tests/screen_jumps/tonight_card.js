// Karta „Dziś w nocy” w prawdziwych sytuacjach: co mówi, czy zgadza się z wykresem i czy to, co z niej przeniesiono, jest w Planie albo w Dlaczego.
// Użycie: node tonight_card.js http://127.0.0.1:PORT [katalog na zrzuty]     Kod 1, gdy coś się nie zgadza.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_, OUT] = process.argv, bad = [];
const SIZES = {telefon: [360, 800], tablet: [820, 1100], komputer: [1700, 1000]};
const T = {en: {when: "Grid charging, about", inv: "Inverter charges", cheap: "Cheap rate", top: "Battery tomorrow with sun", sun: "Sun tomorrow", start: "Battery before charging", rest: "The sun should charge the rest", enough: "is enough until the next cheap rate", noGrid: "no grid power is needed", holds: "What the battery holds is enough", dear: "sun alone won't be enough", nofill: "won't fill", cur: "The current settings would charge it to 100%", range: "from 5.7 to 22.3 kWh", adds: "add about 36%", win: "may charge 01:00–08:00", dull: "costs 27 p more", save: "61 p cheaper"},
  pl: {when: "Ładowanie z sieci, ok.", inv: "Falownik ładuje", cheap: "Tani prąd", top: "Bateria jutro ze słońcem", sun: "Słońce jutro", start: null, rest: "Resztę powinno jutro naładować słońce", enough: "wystarczy do następnego taniego prądu", noGrid: "prąd z sieci nie jest potrzebny", holds: "To, co jest w baterii, wystarczy", dear: "samo słońce jutro nie wystarczy", nofill: null, cur: "Obecne ustawienia naładowałyby ją do 100%", range: "od 5,7 do 22,3 kWh", adds: "36%", win: "może ładować 01:00–08:00", dull: "o 27 p drożej", save: "61 p taniej"}};
// co zmienić: [noc, plan (godzina → %), godziny ładowania, sprawdzenie karty]; d: {t: teksty, tiles: {etykieta: wartość}, card, chart: % najwyższego słupka po nocy}
const SUNNY = {8: 69, 9: 67, 10: 68, 11: 73, 12: 80, 13: 87, 14: 94, 15: 97, 16: 94, 17: 90}, DULL = {8: 69, 9: 66, 10: 64, 11: 65, 12: 66, 13: 66, 14: 64, 15: 60, 16: 55};
const PRAD = [{klucz: "chg.tou_zero", co: {pl: "Prąd ładowania TOU (bez ładowania z sieci)", en: "TOU charge current (no grid charging)"}, teraz: "62.5", powinno: "0"}], jutro = (w, h) => w.noc.od.slice(0, 11) + h;
const NONE = {rodzaj: "none", z_sieci_kwh: 0, zdazy: null, pelna_o: null, cel_proc: 68, start_proc: 68};
const must = (c, m) => c ? [] : [m];
const CASES = {
  do_czesci_slonce: [{}, SUNNY, (d) => [...must(d.tiles[d.t.when] === "01:00–01:30", "godziny ładowania"), ...must(/97% (at|o) 15:00/.test(d.tiles[d.t.top]) && d.chart === 97, "poziom jutro jak na wykresie"),
    ...must(d.card.includes(d.t.rest), "powód"), ...must(!d.tiles[d.t.inv] && !d.tiles[d.t.cheap], "okno falownika zbędne"), ...must(/11[.,]1/.test(d.tiles[d.t.sun]) && Object.values(d.tiles).includes("66%"), "słońce i % przed ładowaniem")]],
  malo_slonca: [{slonce_proc: 4, slonce_zakres_proc: [0, 20], cel_proc: 62}, DULL, (d) => [...must(d.card.includes("62% " + d.t.enough) && !d.card.includes(d.t.rest), "nie obiecuje, że słońce doładuje do pełna"), ...must(d.tiles[d.t.top] === undefined || parseInt(d.tiles[d.t.top]) < 90, "poziom")]],
  bez_slonca: [{slonce_proc: 0, slonce_zakres_proc: null, pv_jutro_kwh: .4}, DULL, (d) => [...must(!d.tiles[d.t.top], "pole „ze słońcem” bez słońca"), ...must(d.card.includes(d.t.enough) && !d.card.includes(d.t.rest), "powód")]],
  do_pelna: [{rodzaj: "full", cel_proc: 100, pelna_o: "04:00", slonce_proc: 5}, DULL, (d) => [...must(d.card.includes(d.t.dear), "powód"), ...must(d.tiles[d.t.when] === "01:00–04:00", "godziny"), ...must(!d.tiles[d.t.top], "bez poziomu ze słońcem")]],
  bez_ladowania_slonce: [{rodzaj: "none", z_sieci_kwh: 0, zdazy: null, pelna_o: null, cel_proc: 60, start_proc: 60}, SUNNY, (d) => [...must(d.card.includes(d.t.noGrid), "powód"), ...must(/97%/.test(d.tiles[d.t.top]), "poziom"), ...must(!d.tiles[d.t.when] && !d.tiles[d.t.inv] && d.tiles[d.t.cheap] === "01:00–08:00", "nie pisze, że falownik ładuje")]],
  bez_ladowania_pochmurno: [{rodzaj: "none", z_sieci_kwh: 0, zdazy: null, pelna_o: null, cel_proc: 90, start_proc: 90, slonce_proc: 1}, DULL, (d) => must(d.card.includes(d.t.holds) && !d.card.includes(d.t.noGrid), "powód")],
  inne_godziny: [{falownik_okno: ["02:00", "06:00"]}, SUNNY, (d) => must(d.tiles[d.t.inv] === "02:00–06:00" && d.tiles[d.t.cheap] === "01:00–08:00" && !d.tiles[d.t.when], "oba zakresy godzin")],
  wylaczone: [{falownik_laduje: false}, SUNNY, (d) => must(/0 A/.test(d.tiles[d.t.inv]) && d.tiles[d.t.cheap] === "01:00–08:00" && !d.tiles[d.t.when], "wyłączone ładowanie widać")],
  za_wolno: [{zdazy: false, pelna_o: null, koniec_proc: 68, moc_kw: .4}, SUNNY, (d) => [...must(d.warn, "ostrzeżenie, że nie zdąży"), ...must(!d.tiles[d.t.when] && d.tiles[d.t.inv] === "01:00–08:00", "bez godziny, której nie będzie")]],
  brak_falownika: [{falownik_okno: null, falownik_laduje: null}, SUNNY, (d) => must(d.tiles[d.t.cheap] === "01:00–08:00" && !d.tiles[d.t.inv] && !d.tiles[d.t.when], "tylko tani prąd z taryfy")],
  brak_prognozy: [{slonce_proc: null, slonce_zakres_proc: null, pv_zakres: null, oszczednosc_p: null, pochmurno_roznica_p: null}, SUNNY, (d) => must(!d.tiles[d.t.top] && !d.card.includes(d.t.rest), "bez prognozy nic nie obiecuje")],
  pusty_plan: [{}, null, (d) => must(!d.tiles[d.t.top] && !d.card.includes(d.t.rest), "bez planu nic nie obiecuje")],
  // drugie tanie okno po południu: 100 % o 16:00 to prąd z sieci, nie słońce
  ladowanie_po_poludniu: [{}, {...DULL, 11: 72, 12: 78, 13: 100, 14: 100, 15: 100}, (d) => must(/78%/.test(d.tiles[d.t.top]) && !d.card.includes(d.t.rest), "ładowanie z sieci nie udaje słońca"), [13]],
  // przed południem następna noc kończy się prawie dobę później, a wykres 24 h nie sięga popołudnia
  rano: [{}, SUNNY, (d) => must(/97% (at|o) 15:00/.test(d.tiles[d.t.top]), "poziom na jutro także rano"), [], 9],
  // 31.12.2026: „62.5 → 0” i „63 p” stały na drugim końcu karty niż ich opis
  zmiana_zaplanowana: [NONE, SUNNY, (d) => must(d.near === 1 && d.inv.includes("62.5 → 0"), "zaplanowana zmiana na karcie"), [], 20, (w) => { w.pozniej = {od: jutro(w, "00:40"), czas: jutro(w, "01:00"), zmiany: PRAD}; }],
  zmiana_przed_noca: [NONE, SUNNY, (d) => must(d.near === 2 && /61 p/.test(d.inv), "zmiana i jej wartość na karcie"), [], 20, (w) => { w.zmiany_przed = {czas: jutro(w, "01:00"), zmiany: PRAD}; }],
  zmiana_teraz: [NONE, SUNNY, (d) => must(d.near === 1 && d.inv.includes("62.5 → 0"), "zmiana teraz na karcie"), [], 20, (w) => { w.zmiany = PRAD; }],
  // plan różni się dopiero później: „nic nie trzeba zmieniać” stało na karcie dwa razy, jedno pod drugim
  roznica_pozniej: [{}, SUNNY, (d) => must((d.inv.match(/nic nie trzeba zmieniać|nothing (to change|needs changing)/gi) || []).length === 1, "że nic nie trzeba zmieniać, dokładnie raz"), [], 20, (w) => { w.nastepna_zmiana = {pl: "jutro o 04:00", en: "tomorrow at 04:00"}; }]};

(async () => {
  const b = await chromium.launch({args: ["--no-proxy-server"]});
  const one = async (size, lang, name) => {
    const [night, levels, check, grid = [], hour = 20, extra] = CASES[name], t = T[lang], say = (m) => bad.push(`${size} ${lang} ${name}: ${m}`);
    const p = await b.newPage({viewport: {width: SIZES[size][0], height: SIZES[size][1]}, locale: "en-GB"});
    p.on("pageerror", (e) => say(`błąd strony: ${e.message}`));
    await p.addInitScript((l) => localStorage.setItem("emanager-jezyk", l), lang); await p.route("**/em3d.js*", (r) => r.abort());
    await p.route("**/api/stan", async (r) => { const x = await (await r.fetch()).json(), w = x.wynik, d0 = w.czas.slice(0, 10), t1 = new Date(d0 + "T12:00:00Z"); t1.setUTCDate(t1.getUTCDate() + 1); const d1 = t1.toISOString().slice(0, 10), H = String(hour).padStart(2, "0");
      delete x.status.ostatni_zapis; w.czas = `${d0}T${H}:30:00`;
      Object.assign(w, {zmiany: [], zmiany_przed: null, pozniej: null, oszczednosc_p: 61, sprzedaz: null, nastepna_zmiana: null, noc: {od: d1 + "T01:00", do: d1 + "T08:00", rodzaj: "partial", z_sieci_kwh: .8, cel_proc: 70, start_proc: 66, pv_jutro_kwh: 11.1, zuzycie_jutro_kwh: 14.3, pv_zakres: [5.7, 22.3],
        slonce_proc: 36, slonce_zakres_proc: [10, 90], oszczednosc_p: 61, pochmurno_roznica_p: 27, falownik_okno: ["01:00", "08:00"], falownik_laduje: true, zdazy: true, pelna_o: "01:30", koniec_proc: 70, moc_kw: 3, moc_zmierzona: true, ...night}});
      const row = w.plan[0]; w.plan = levels ? Array.from({length: 96}, (_, i) => { const q = new Date(`${d0}T${H}:30:00Z`); q.setUTCMinutes(q.getUTCMinutes() + 30 * i); const s = q.toISOString().slice(0, 16), h = q.getUTCHours();
        return {...row, t: s, tanie: h >= 1 && h < 8, stan: s === d1 + "T01:00" && w.noc.rodzaj !== "none" || s.startsWith(d1) && grid.includes(h) ? "charge" : "normal", bateria: s.startsWith(d1) ? levels[h] || 70 : 70}; }) : [];
      const o = w.decyzja.opcje; o.forEach((q) => { q.wybrana = false; }); const c = o.find((q) => q.klucz !== "current_settings"), cu = o.find((q) => q.klucz === "current_settings"); Object.assign(c, {wybrana: true, noc_proc: w.noc.cel_proc}); cu.noc_proc = 100; if (extra) extra(w);
      r.fulfill({json: x}); });
    await p.goto(URL_ + "/#teraz"); await p.waitForSelector(".nfacts", {timeout: 20000}); await p.waitForTimeout(300);
    const d = await p.evaluate(() => { const c = document.querySelector(".bsub:has(.nfacts)"), n = [...c.querySelectorAll(".nfacts>div")]; return {card: c.innerText.replace(/\s+/g, " "), tiles: Object.fromEntries(n.map((e) => [e.children[0].textContent, e.children[1].textContent])), warn: !!c.querySelector(".sunline"),
      cut: n.filter((e) => [...e.children].some((q) => q.getBoundingClientRect().right > e.getBoundingClientRect().right - 8)).map((e) => e.innerText), wide: document.documentElement.scrollWidth - innerWidth, inv: document.querySelector("#invCard").innerText.replace(/\s+/g, " "), near: document.querySelectorAll("#invCard .row.near").length,
      // opis i wartość w jednym wierszu: odstęp mały, a gdy się nie mieszczą, wartość jest pod opisem
      far: [...document.querySelectorAll("#invCard .row,#invCard .srow")].filter((e) => { const [a, z] = [e.firstElementChild, e.lastElementChild].map((q) => { const g = document.createRange(); g.selectNodeContents(q); return g.getBoundingClientRect(); }); return a.bottom > z.top + 2 && z.left - a.right > 24; }).map((e) => e.innerText),
      chart: Math.max(0, ...[...document.querySelectorAll(".h24 .c")].filter((e) => { const h = parseInt(e.querySelector(".t").textContent); return h >= 8 && h < 20; }).map((e) => parseInt(e.querySelector(".p").textContent)))}; });
    d.t = t; check(d).forEach((m) => say(`${m}; na ekranie: ${d.card}`));
    if (d.far.length) say(`wartość daleko od opisu: ${d.far}`); if (d.cut.length) say(`nie mieści się w polu: ${d.cut}`); if (d.wide > 0) say(`strona za szeroka o ${d.wide}`);
    if (OUT) await (await p.$("#invCard")).screenshot({path: `${OUT}/${name}-${lang}-${size}.png`});
    const seen = {teraz: await p.evaluate(() => document.querySelector("#invCard").innerText)};
    for (const tab of ["plan", "dlaczego"]) { if (name === "pusty_plan" && tab === "plan") continue;
      await p.evaluate((x) => { location.hash = x; }, tab); await p.waitForTimeout(350); seen[tab] = (await p.evaluate(() => document.querySelector("#view").innerText)).replace(/\s+/g, " ");
      if (await p.evaluate(() => document.documentElement.scrollWidth - innerWidth) > 0) say(`${tab}: strona za szeroka`); }
    for (const [k, v] of Object.entries(seen)) if (/NaN|undefined|null|\b[npy]_[a-z]+|\{[a-z]+\}/.test(v)) say(`${k}: puste pole albo surowy klucz: ${v.match(/.{0,40}(NaN|undefined|null|\b[npy]_[a-z]+|\{[a-z]+\}).{0,20}/)[0]}`);
    if (name === "do_czesci_slonce") { if (!seen.plan.includes(t.cur)) say("w Planie brakuje porównania z obecnymi ustawieniami");
      for (const k of ["range", "adds", "win", "dull", "save"]) if (!seen.dlaczego.includes(t[k])) say(`w Dlaczego brakuje: ${t[k]}`); }
    if (name === "inne_godziny" && seen.dlaczego.includes(t.win)) say("Dlaczego podaje nieaktualne godziny falownika");
    await p.close();
  };
  const all = Object.keys(SIZES).flatMap((s) => ["en", "pl"].flatMap((l) => Object.keys(CASES).map((c) => [s, l, c])));
  await Promise.all(Array.from({length: 5}, async () => { while (all.length) { const j = all.shift(); try { await one(...j); } catch (e) { bad.push(`${j.join(" ")}: ${e.message}`); } } }));
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0);
})();
