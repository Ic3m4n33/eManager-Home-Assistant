// Język powiadomień idzie za językiem aplikacji, a ekran każdego urządzenia zostaje po swojemu; przycisk „Wyślij ponownie”.
// Użycie: node one_language.js http://127.0.0.1:PORT [katalog na zrzuty]   (świeży serve.py)   Kod 1, gdy coś się nie zgadza.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [, , URL_, OUT] = process.argv, bad = [], ok = (c, m) => { if (!c) bad.push(m); };
(async () => {
  const b = await chromium.launch({args: ["--no-proxy-server"]});
  const open = async (w, h, lang) => { const c = await b.newContext({viewport: {width: w, height: h}, colorScheme: "dark"}), p = await c.newPage();
    p.on("pageerror", (e) => bad.push(`błąd strony: ${e.message}`)); await p.route("**/em3d.js*", (r) => r.abort());
    await p.addInitScript((l) => { if (!localStorage.getItem("emanager-jezyk")) localStorage.setItem("emanager-jezyk", l); }, lang);
    await p.goto(URL_ + "/#aplikacja"); await p.waitForSelector("[data-lang]"); await p.waitForTimeout(1500); return p; };
  const lang = (p) => p.evaluate(() => document.querySelector("[data-lang][aria-pressed=true]").dataset.lang);
  const server = (p) => p.evaluate(async () => (await (await fetch("api/stan")).json()).status.jezyk_app.jezyk);
  const click = async (p, l) => { await p.click(`[data-lang=${l}]`); await p.waitForTimeout(700); };
  const tel = await open(390, 844, "en"); ok(await server(tel) === "en", "po aktualizacji powiadomienia nie przeszły na angielski");
  const tab = await open(820, 1180, "pl"); ok(await lang(tab) === "pl" && await server(tab) === "en", "samo otwarcie drugiego ekranu coś przestawiło");
  await click(tab, "en"); await click(tab, "pl"); ok(await server(tab) === "pl" && await lang(tel) === "en", "kliknięcie nie zmieniło języka powiadomień albo zmieniło cudzy ekran");
  await click(tel, "en"); ok(await server(tel) === "en", "ponowne kliknięcie zaznaczonego języka nie działa");
  await tel.route("**/api/jezyk", (r) => r.abort()); await click(tel, "pl");
  ok(/Nie udało się zapisać języka powiadomień/.test(await tel.textContent("#banner")), "brak informacji o nieudanym zapisie"); await tel.unroute("**/api/jezyk"); await tel.waitForTimeout(3500);      // komunikat znika i rysuje ekran od nowa
  for (const [n, p] of [["telefon", tel], ["tablet", tab]]) {
    await click(p, "pl"); await p.evaluate(() => { location.hash = "powiadomienia"; }); await p.waitForSelector("#nagain"); await p.waitForTimeout(500);
    await p.click("#nagain"); await p.waitForTimeout(500); ok(/Zaznacz co najmniej jeden telefon/.test(await p.textContent("#nmsg")), "bez telefonu brak podpowiedzi");
    for (const [odp, tekst] of [[{ok: true, wyslano: 1}, /Wysłano na 1/], [{ok: false, powod: "plan"}, /Nie ma jeszcze planu/], [{ok: false, blad: "notify.x: brak"}, /Nie udało się \(notify\.x/], [null, /Nie udało się/]]) {
      await p.route("**/api/powiadomienia/wieczorne", (r) => odp ? r.fulfill({json: odp}) : r.abort());
      await p.evaluate(() => { document.querySelector("[data-nsvc]").checked = true; });            // odświeżenie ekranu cofa niezapisane zaznaczenie
      await p.click("#nagain"); await p.waitForTimeout(300); ok(tekst.test(await p.textContent("#nmsg")), `${n}: brak ${tekst}`); await p.unroute("**/api/powiadomienia/wieczorne"); }
    ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${n}: strona za szeroka`); }
  await b.close(); console.log(bad.join("\n") || "ok"); process.exit(bad.length ? 1 : 0);
})();
