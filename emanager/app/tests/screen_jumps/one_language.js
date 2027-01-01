// Jeden język na wszystkich ekranach. Serwer: python serve.py PORT --jezyk (świeżo uruchomiony).
// Użycie: node one_language.js http://127.0.0.1:PORT [katalog na zrzuty]     Kod 1, gdy coś się nie zgadza.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_, OUT] = process.argv, bad = [], ok = (c, m) => { if (!c) bad.push(m); };
(async () => {
  const b = await chromium.launch({args: ["--no-proxy-server"]});
  const open = async (w, h, lang) => { const c = await b.newContext({viewport: {width: w, height: h}, colorScheme: "dark"}), p = await c.newPage();
    p.on("pageerror", (e) => bad.push(`błąd strony: ${e.message}`)); await p.route("**/em3d.js*", (r) => r.abort());
    await p.goto(URL_ + "/#aplikacja"); if (lang) { await p.evaluate((l) => localStorage.setItem("emanager-jezyk", l), lang); await p.reload(); }
    await p.waitForSelector("[data-lang]"); await p.waitForTimeout(1500); return p; };
  const lang = (p) => p.evaluate(() => document.querySelector("[data-lang][aria-pressed=true]").dataset.lang);
  const server = async (p) => p.evaluate(async () => (await (await fetch("api/stan")).json()).status.jezyk_app);
  const click = async (p, l) => { await p.click(`[data-lang=${l}]`); await p.waitForTimeout(700); };
  const tel = await open(390, 844, "en");                                  // dodatek po polsku, ten telefon od dawna po angielsku
  ok(await lang(tel) === "en", "telefon stracił angielski"); ok((await server(tel)).jezyk === "en" && (await server(tel)).wspolny, "serwer nie przyjął języka z ekranu");
  const tab = await open(820, 1180, "pl");                                 // drugi ekran miał polski: dostosowuje się
  ok(await lang(tab) === "en", "tablet nie przeszedł na wspólny język");
  const nowy = await open(1280, 900); ok(await lang(nowy) === "en", "nowe urządzenie nie ma wspólnego języka");
  await click(tab, "pl"); ok((await server(tab)).jezyk === "pl", "kliknięcie nie zapisało języka");
  await tel.evaluate(() => loadState()); await tel.waitForTimeout(500); ok(await lang(tel) === "pl", "telefon nie przełączył się sam");
  // zapis się nie udaje
  await tel.route("**/api/jezyk", (r) => r.abort()); await click(tel, "en");
  ok(await lang(tel) === "pl", "po nieudanym zapisie ekran został po angielsku"); ok(/Nie udało się zapisać języka/.test(await tel.textContent("#banner")), "brak informacji o nieudanym zapisie");
  if (OUT) await tel.screenshot({path: `${OUT}/blad-telefon.png`});
  await tel.unroute("**/api/jezyk");
  // odpowiedź o stanie sprzed kliknięcia nie cofa wyboru
  await tel.route("**/api/stan", async (r) => { const x = await r.fetch(); await new Promise((f) => setTimeout(f, 900)); r.fulfill({response: x}); });
  const slow = tel.evaluate(() => loadState()); await tel.waitForTimeout(300); await click(tel, "en"); await slow; await tel.waitForTimeout(300);
  ok(await lang(tel) === "en", "spóźniona odpowiedź cofnęła język"); await tel.unroute("**/api/stan");
  await tab.evaluate(() => loadState()); await tab.waitForTimeout(4500);
  if (OUT) for (const [n, p] of [["telefon", tel], ["tablet", tab]]) await p.screenshot({path: `${OUT}/nowy-${n}.png`});
  for (const p of [tel, tab]) ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "strona za szeroka");
  for (const w of [360, 390, 600, 768, 820, 1024, 1180, 1280, 1920]) for (const l of ["en", "pl"]) {      // każdy wybór widać w całości
    await nowy.setViewportSize({width: w, height: 900}); await click(nowy, l);
    const cut = await nowy.evaluate(() => [...document.querySelectorAll(".srow>.seg2 button")].filter((x) => { const a = x.getBoundingClientRect(), g = x.parentElement.getBoundingClientRect(), k = x.closest("section").getBoundingClientRect(); return a.right > g.right + 1 || g.right > k.right; }).map((x) => x.textContent));
    ok(!cut.length, `${w} px ${l}: ucięte ${cut}`); }
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0);
})();
