// Używa GOTOWEGO dodatku (obraz Dockera + udawany Home Assistant z ha.py) tak jak człowiek: klika, wpisuje, zapisuje.
// node przejscie.js ADRES KROK   kroki: kreator | ustaw | palec | klikanie | stan PLIK
// Kończy się kodem 1, gdy strona zgłosi błąd, serwer odmówi, zapis się nie przyjmie albo przycisk nic nie robi.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright"), fs = require("fs");
const [URL, STEP, FILE] = process.argv.slice(2), LANG = process.env.JEZYK || "pl", W = +(process.env.SZER || 900);
const bad = [], T0 = Date.now(), done = {}, say = (...a) => console.log(((Date.now() - T0) / 1000).toFixed(0).padStart(4) + "s", ...a);
let p, where = "";
const fail = (m) => { bad.push(where + ": " + m); say("BŁĄD", where, m); };
const wait = (ms) => p.waitForTimeout(ms);
const api = (u, b) => p.evaluate(async ([u, b]) => { const r = await fetch(u, b === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(b)}); return r.json().catch(() => null); }, [u, b]);

// Wszystko, w co da się kliknąć, z nazwą, po której ten sam element odnajdę po przerysowaniu strony
const controls = () => p.evaluate(() => {
  const s = document.querySelector("#sheet"), root = s && s.children.length ? s : document.body, seen = {};
  return [...root.querySelectorAll("button,a[href],select,input,summary,textarea,[role=button],[onclick]")].filter((x) => x.checkVisibility() && !x.disabled).map((x) => {
    const k = [x.tagName, x.id, JSON.stringify(x.dataset), x.id || Object.keys(x.dataset).length ? "" : x.textContent.trim().replace(/[\d.,:%]+/g, "#").slice(0, 40)].join("|");
    seen[k] = (seen[k] || 0) + 1; x.setAttribute("data-t-k", ""); x.__k = k + "|" + seen[k]; x.removeAttribute("data-t-k");
    return {k: x.__k, tag: x.tagName, type: x.type, sheet: root === s, text: (x.textContent || x.value || "").trim().slice(0, 50)}; }); });
const grab = (k) => p.evaluateHandle((k) => {
  const s = document.querySelector("#sheet"), root = s && s.children.length ? s : document.body, seen = {};
  for (const x of root.querySelectorAll("button,a[href],select,input,summary,textarea,[role=button],[onclick]")) { if (!x.checkVisibility() || x.disabled) continue;
    const j = [x.tagName, x.id, JSON.stringify(x.dataset), x.id || Object.keys(x.dataset).length ? "" : x.textContent.trim().replace(/[\d.,:%]+/g, "#").slice(0, 40)].join("|");
    seen[j] = (seen[j] || 0) + 1; if (j + "|" + seen[j] === k) return x; } return null; }, k);
const sheetOpen = () => p.evaluate(() => !!(document.querySelector("#sheet") || {children: []}).children.length);
async function closeSheet() { for (let i = 0; i < 5 && await sheetOpen(); i++) {
  const b = await p.$("#sheet [data-act=close]"); if (b) await b.click({timeout: 3000}).catch(() => {}); else await p.keyboard.press("Escape"); await wait(200);
  const y = await p.$("#sheet [data-act=leave], #sheet [data-act=discard]"); if (y) await y.click().catch(() => {}); }
  if (await sheetOpen()) { fail("okna nie da się zamknąć"); await p.reload(); await wait(1500); } }
async function use(c) {                                   // dotknięcie jednego elementu tak, jak zrobiłby to człowiek
  const h = (await grab(c.k)).asElement(); if (!h) return false;
  try {
    if (c.tag === "SELECT") { const o = await h.evaluate((x) => [...x.options].map((o) => o.value)), cur = await h.evaluate((x) => x.value); for (const v of o.slice(0, 4)) { const g = (await grab(c.k)).asElement(); if (g) await g.selectOption(v, {timeout: 3000}); await wait(60); } const g = (await grab(c.k)).asElement(); if (g) await g.selectOption(cur, {timeout: 3000}).catch(() => {}); }
    else if (c.tag === "INPUT" && !["checkbox", "radio", "button", "file", "range"].includes(c.type)) { const v = await h.inputValue(); await h.click({timeout: 3000}); await h.press("End"); if (c.type === "text" || c.type === "search") await h.type("a"); await wait(60); const g = (await grab(c.k)).asElement(); if (g) await g.fill(v, {timeout: 3000}).catch(() => {}); }
    else if (c.type === "file") return true;
    else { await h.scrollIntoViewIfNeeded({timeout: 3000}); await h.click({timeout: 4000}); }
  } catch (e) {
    if (/not attached/.test(e.message)) {                  // przerysowane w tej samej chwili: naciśnij w to samo miejsce, jak palec
      const g = (await grab(c.k)).asElement(), r = g && await g.boundingBox(); if (r) await p.mouse.click(r.x + r.width / 2, r.y + r.height / 2); return true; }
    const g = (await grab(c.k)).asElement(); if (!g) return true;                 // przerysowało się pod palcem – nie błąd
    const why = await g.evaluate((x) => { const r = x.getBoundingClientRect(), t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return t && !x.contains(t) && !t.contains(x) ? "zasłania go " + t.tagName + "." + t.className + "#" + t.id : ""; });
    if (await g.evaluate((x) => x.type === "checkbox")) { await g.evaluate((x) => (x.closest("label") || x).click()); return true; }
    fail(`„${c.text}” ${c.k} nie daje się nacisnąć ${why || String(e.message).replace(/\s+/g, " ").slice(0, 700)}`); }
  return true; }

async function go(tab) { where = tab; await closeSheet();
  if (await p.$(`[data-tab=${tab}]`)) await p.click(`[data-tab=${tab}] >> visible=true`);
  else { if (!await p.$(`[data-sub=${tab}]`)) await p.click("#settingsBtn"); await wait(300); if (!await p.$(`[data-sub=${tab}]`)) return fail("brak zakładki"); await p.click(`[data-sub=${tab}]`); }
  await wait(700); await health();
  const n = await p.evaluate(() => window.__n || 0); await wait(1000); const k = await p.evaluate(() => window.__n || 0); if (k - n > 4) fail(`ekran rysuje się bez przerwy: ${k - n} razy w sekundę`); }
async function health() {                                 // co widać: puste miejsca, „undefined”, wyjście poza ekran
  const r = await p.evaluate(() => { const t = document.body.innerText; return {junk: (t.match(/.{0,30}(undefined|NaN|\[object|null\b|Infinity|\{\w\}).{0,20}/) || [])[0], over: document.documentElement.scrollWidth - innerWidth, len: t.length, kto: [...document.querySelectorAll("body *")].filter((e) => e.getBoundingClientRect().right > innerWidth + 1 && !e.closest("svg") && !/^g-/.test(e.className)).slice(0, 4).map((e) => e.tagName + "." + e.className + "#" + e.id + " " + e.textContent.trim().slice(0, 40)).join(" | ")}; });
  if (r.junk) fail("na ekranie widać „" + r.junk + "”"); if (r.over > 1) fail("strona szersza niż ekran o " + r.over + " px: " + r.kto); if (r.len < 150) fail("pusta strona"); }

const TABS = ["teraz", "plan", "raporty", "dlaczego", "nauka", "ustawienia", "urzadzenia", "powiadomienia", "diagnostyka", "aplikacja"];
const DEL = /"act":"del"|usun|wyczysc|wipe|clear|reset|restore/i;     // kasowanie: osobny krok na końcu
async function crawl(tab, max) { await go(tab); const seen = new Set(); let n = 0;
  const deep = async (d, inSheet) => { for (let guard = 0; guard < max; guard++) {
    if (await sheetOpen() !== inSheet) { if (inSheet) return; await deep(d + 1, true); await closeSheet(); await wait(150); continue; }
    if (!inSheet && !(await p.evaluate((t) => S.tab === t, tab))) await go(tab);
    const c = (await controls()).find((c) => !seen.has((inSheet ? "S" : "") + c.k) && !DEL.test(c.k) && !(inSheet && /"act":"(close|save)"/.test(c.k)) && !/"(tab|sub)":|settingsBtn|"lang"/.test(c.k));
    if (!c) { if (inSheet) { const b = await p.$('#sheet [data-act="save"]:not([disabled])'); if (b && !seen.has("Ssave" + d)) { seen.add("Ssave" + d); await b.click().catch(() => {}); await wait(700); n++; } } return; }
    seen.add((inSheet ? "S" : "") + c.k); if (process.env.GADAJ) say(tab, c.k); await use(c); n++; await wait(inSheet ? 120 : 200); await health(); } fail("nie ma końca przycisków"); };
  await deep(0, false); await closeSheet(); done[tab] = n; say(tab, "sprawdzone elementy:", n); }

async function wizard() { where = "kreator"; const has = (s) => p.waitForSelector(s, {timeout: 15000});
  await p.click("#wzStart"); await has("#wzNext:not([disabled])"); await p.click("#wzNext");
  await p.click("[data-ans=tak]"); await p.click("#wzKettle"); await p.fill("#wzKwh", "20.2"); await p.fill("#wzKwp", "5.2"); await p.fill("#wzAc", "3"); await p.click("#wzNext");
  if (process.env.STARY) { await wait(1500); await p.click("#wzChg"); }                      // 0.37.11 pokazywało przykładowe ceny jako ustawione
  await has("[data-typ=noc]").catch(() => fail("na świeżej instalacji nie pyta o ceny prądu")); for (const t of ["flat", "agile", "inna", "noc"]) { await p.click(`[data-typ=${t}]`); await wait(200); }
  await p.click("#wzNext"); await wait(500); if (!await p.$("[data-tax=lo]")) fail("przyjęło puste ceny");
  for (const [k, v] of Object.entries({od: "01:00", do: "08:00", lo: "17.82", hi: "37.27", exp: "10.32"})) await p.fill(`[data-tax=${k}]`, v);
  await p.click("#wzNext"); await has("#wzWx"); await p.click("#wzNext"); await p.click("#wzEnd", {timeout: 60000}); await wait(1500);
  for (let i = 0; i < 40 && !(await api("api/stan")).wynik; i++) await wait(1000);
  const st = await api("api/stan"), dev = await api("api/urzadzenia"), t = dev.urzadzenia.find((x) => x.id === "taryfa").parametry;
  if (!st.wynik) fail("po przewodniku nie ma planu");
  if (t.taryfa.map((r) => r.pensy).sort().join() !== "17.82,37.27" || t.eksport_pensy !== 10.32) fail("ceny nie zapisane: " + JSON.stringify(t.taryfa)); say("przewodnik przeszedł"); }

(async () => {
  const b = await chromium.launch(), ctx = await b.newContext({viewport: {width: W, height: 1100}, acceptDownloads: true}); p = await ctx.newPage(); p.setDefaultTimeout(8000);
  p.on("pageerror", (e) => fail("błąd strony: " + e.message)); p.on("dialog", (d) => d.accept());
  p.on("console", (m) => { if (m.type() === "error" && !/status of 40[049]|favicon|WebGL|GPU|THREE/.test(m.text())) fail("konsola: " + m.text().slice(0, 200)); });
  p.on("response", async (r) => { if (r.status() < 400) return; const t = await r.text().catch(() => "");
    if ([400, 409].includes(r.status()) && /"blad": *\{"pl"/.test(t)) return say("odmowa z wyjaśnieniem:", t.slice(0, 150));      // zły wpis, użytkownik widzi dlaczego
    fail(`${r.request().method()} ${r.status()} ${r.url().split("/api/")[1] || r.url()} ${t.slice(0, 160)}`); });
  await p.goto(URL); await wait(2500);
  await p.evaluate(() => { window.__r = []; window.__n = 0; for (const n of ["render", "renderHeader"]) { const o = window[n]; window[n] = function (...a) { if (n === "render") window.__n++; __r.push(Math.round(performance.now()) + " " + n + " " + new Error().stack.split("\n").slice(2, 6).map((x) => (x.match(/at (\S+).*?:(\d+):\d+\)?$/) || []).slice(1).join(":")).join("<")); return o.apply(this, a); }; } });
  if (STEP === "kreator") await wizard();
  if (STEP === "klikanie") for (const t of (process.env.TYLKO ? process.env.TYLKO.split(",") : TABS)) await crawl(t, 500);
  if (STEP === "ustaw") {                                // włącz wszystko tak, jak robi to użytkownik, żeby było co zgubić
    await go("ustawienia"); await p.click('[data-mode="sterowanie"]'); await p.click("#ctlYes"); await wait(800);
    await p.evaluate(() => document.querySelectorAll("details").forEach((d) => { d.open = true; }));
    for (const s of ['[data-risk="cautious"]', '[data-iv="15"]']) if (await p.$(s)) { await p.click(s); await wait(500); }
    for (const k of await p.$$eval("[data-cdev]", (e) => e.map((x) => x.dataset.cdev))) { await p.evaluate((k) => { const x = document.querySelector(`[data-cdev="${k}"]`); if (x && !x.checked) x.click(); }, k); await wait(700); }
    for (const s of ['[data-wm-ev="inteligentny"]', '[data-wm-ciepla-woda="inteligentny"]', '[data-pcm="inteligentny"]', '[data-sun="sterowanie"]', '[data-sale="proba"]']) if (await p.$(s + ":not([disabled])")) { await p.click(s); await wait(700); }
    await go("powiadomienia"); await wait(800); const c = await p.$('[data-nsvc="notify.mobile_app_telefon"]');
    const u = (await api("api/sterowanie")).ustawienia; if (u.tryb !== "sterowanie" || !(u.urzadzenia || {}).falownik) fail("tryb Sterowanie się nie zapisał: " + JSON.stringify(u));
    if (c && !await c.isChecked()) await c.evaluate((x) => x.click()); await wait(500);
    const sv = await p.$("#nsave"); if (sv) await sv.click(); await wait(800); }
  if (STEP === "palec") {                                // ekran odświeża się dokładnie wtedy, gdy palec jest na przycisku
    await go("ustawienia"); for (const [q, k] of [["cautious", "render()"], ["bold", "keepPlace(renderHeader)"], ["auto", "loadState()"]]) {
      await p.evaluate((q) => document.querySelector(`[data-risk=${q}]`).scrollIntoView({block: "center"}), q); const r = await p.locator(`[data-risk=${q}]`).boundingBox(); await p.mouse.move(r.x + 20, r.y + 20); await p.mouse.down(); await p.evaluate(k); await wait(150); await p.mouse.up();
      if (!await p.waitForSelector(`[data-risk=${q}][aria-pressed=true]`, {timeout: 5000}).catch(() => null)) fail(`odświeżenie ${k} zgubiło kliknięcie`); }
    await p.mouse.move(5, 5); await p.mouse.down(); await p.evaluate("render()"); await wait(60); await p.mouse.up(); await wait(300); if (await p.evaluate("PRESS.on || PRESS.late.size")) fail("ekran nie wrócił do odświeżania"); }
  if (STEP === "stan") { const st = await api("api/stan"), d = await api("api/urzadzenia"), n = await api("api/powiadomienia");
    fs.writeFileSync(FILE, JSON.stringify({urzadzenia: d.urzadzenia, sterowanie: (await api("api/sterowanie")).ustawienia, powiadomienia: n}, null, 1)); }
  await b.close(); console.log(bad.length ? "NIE PRZESZŁO, błędów: " + bad.length : "OK " + JSON.stringify(done)); process.exit(bad.length ? 1 : 0);
})().catch(async (e) => { console.log("PRZERWANE w", where, e.message.split("\n")[0], "\nostatnie odświeżenia:\n" + await p.evaluate(() => (window.__r || []).slice(-25).join("\n") + "\n" + performance.now() + " " + S.tab).catch(() => "")); process.exit(2); });
