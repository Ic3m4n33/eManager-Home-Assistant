// „Dziś w nocy”: te same godziny falownika i taniego prądu → tylko prawdziwe godziny ładowania, różne → oba zakresy.
// Użycie: node night_hours.js http://127.0.0.1:PORT [katalog na zrzuty]     Kod 1, gdy coś się nie zgadza.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_, OUT] = process.argv, bad = [];
const INV = "Inverter charges", CHEAP = "Cheap rate", W = "01:00–08:00";
const CASES = {
  te_same: [{falownik_okno: ["01:00", "08:00"], falownik_laduje: true, rodzaj: "full", zdazy: true, pelna_o: "05:00"}, []],
  rozne: [{falownik_okno: ["02:00", "06:00"], falownik_laduje: true}, [[INV, "02:00–06:00"], [CHEAP, W]]],
  wylaczone: [{falownik_okno: ["01:00", "08:00"], falownik_laduje: false}, [[INV, "off (0 A)"], [CHEAP, W]]],
  brak_odczytu: [{falownik_okno: null, falownik_laduje: null}, [[CHEAP, W]]]};
const SIZES = {telefon: [412, 820], tablet: [820, 1100], komputer: [1280, 900]};

(async () => {
  const b = await chromium.launch();
  for (const [size, [width, height]] of Object.entries(SIZES)) for (const [name, [night, want]] of Object.entries(CASES)) {
    const p = await b.newPage({viewport: {width, height}, locale: "en-GB"});
    p.on("pageerror", (e) => bad.push(`${size} ${name}: błąd strony: ${e.message}`));
    await p.addInitScript(() => localStorage.setItem("emanager-jezyk", "en"));
    await p.route("**/em3d.js*", (r) => r.abort());
    await p.route("**/api/stan", async (r) => { const x = await (await r.fetch()).json(), n = x.wynik.noc, day = x.wynik.czas.slice(0, 10);
      delete x.status.ostatni_zapis; Object.assign(n, {od: day + "T01:00:00", do: day + "T08:00:00"}, night); r.fulfill({json: x}); });
    await p.goto(URL_ + "/#teraz"); await p.waitForSelector(".nfacts", {timeout: 15000});
    const got = await p.$$eval(".nfacts>div", (l) => l.map((e) => [e.children[0].textContent, e.children[1].textContent]));
    const hours = got.filter(([l]) => l === INV || l === CHEAP);
    if (JSON.stringify(hours) !== JSON.stringify(want)) bad.push(`${size} ${name}: ${JSON.stringify(hours)}, a powinno być ${JSON.stringify(want)}`);
    if (await p.$$eval(".nfacts b", (l) => l.some((e) => e.scrollWidth > e.parentElement.clientWidth))) bad.push(`${size} ${name}: wartość nie mieści się w polu`);
    if (OUT) await (await p.$(".bsub:has(.nfacts)")).screenshot({path: `${OUT}/${name}-${size}.png`});
    await p.close();
  }
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0);
})();
