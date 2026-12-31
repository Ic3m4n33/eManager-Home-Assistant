// Pola godziny i daty: równe z sąsiednimi, nie nachodzą na nie i nie wystają z karty.
// Użycie: PLAYWRIGHT=… node time_fields.js PORT [KATALOG_NA_ZDJĘCIA]
// Safari z iPada nie da się tu uruchomić. IPAD powtarza to, co WebKit na iOS robi z polem, które ma jego własny wygląd:
// content-box, wysokość co najmniej 20/11 pisma i tekst na środku. Pole z appearance:none zostawia w spokoju, tak jak Safari.
const {chromium} = require(process.env.PLAYWRIGHT || "playwright");
const [port, dir] = process.argv.slice(2), bad = [], T = "input[type=time],input[type=date],input[type=datetime-local]";
const IPAD = (T) => { const fix = () => document.querySelectorAll(T).forEach((e) => { if (e.dataset.ipad || getComputedStyle(e).appearance === "none") return;
  e.dataset.ipad = 1; e.style.cssText += `;box-sizing:content-box;min-height:${parseFloat(getComputedStyle(e).fontSize) * 20 / 11}px;text-align:center`; });
  fix(); new MutationObserver(fix).observe(document.documentElement, {childList: true, subtree: true}); };
const LOOK = (T) => { const out = [], R = (e) => e.getBoundingClientRect(); let n = 0;
  for (const e of document.querySelectorAll(T)) { const r = R(e); if (!r.width) continue; n++;
    const id = e.id || JSON.stringify({...e.dataset}), par = e.parentElement, p = R(par);
    if (r.right > p.right + 1 || r.left < p.left - 1) out.push(`${id} wystaje o ${Math.round(r.right - p.right)}`);
    const row = e.closest(".zform,.trow") || par;
    for (const o of row.querySelectorAll("input,select,button")) { const q = R(o); if (o === e || !q.width) continue;
      if (r.left < q.right - 1 && q.left < r.right - 1 && r.top < q.bottom - 1 && q.top < r.bottom - 1) out.push(`${id} nachodzi na ${o.id || JSON.stringify({...o.dataset})}`);
      if (o.type === "number" && Math.abs(q.top - r.top) < 12 && Math.abs(q.height - r.height) > 1) out.push(`${id} wysokość ${r.height}, sąsiad ${q.height}`); } }
  return {n, out}; };
(async () => {
  const b = await chromium.launch({args: ["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--no-proxy-server"]});
  for (const [who, viewport] of [["telefon", {width: 390, height: 844}], ["tablet", {width: 1180, height: 820}]]) {
    const p = await b.newPage({viewport, deviceScaleFactor: 2}); p.on("pageerror", (e) => bad.push(`${who}: ${e.message}`));
    await p.goto(`http://127.0.0.1:${port}/#plan`); await p.evaluate(IPAD, T); await p.waitForSelector("#z_o", {state: "attached", timeout: 30000});
    const check = async (name, min, sel) => { await p.waitForTimeout(400); const {n, out} = await p.evaluate(LOOK, T);
      if (n < min) bad.push(`${who} ${name}: widać ${n} pól z ${min}`); out.forEach((x) => bad.push(`${who} ${name}: ${x}`));
      if (dir) { const e = await p.evaluateHandle((s) => { const x = document.querySelector(s); return x.closest(".zform,.trow,.field") || x; }, sel); await e.scrollIntoViewIfNeeded(); await p.screenshot({path: `${dir}/${who}-${name}.png`}); } };
    const tab = async (t, sel) => { await p.evaluate((t) => { location.hash = t; }, t); await p.waitForSelector(sel, {state: "attached", timeout: 20000}); };
    await p.evaluate(() => { for (const i of ["z_o", "z_od"]) document.getElementById(i).closest("details").open = true; });
    await check("plan", 3, "#z_o");
    await tab("raporty", "[data-tnew]"); await p.evaluate(() => document.querySelector("[data-tnew]").click()); await check("porownanie-taryf", 2, "[data-tr]");
    await tab("powiadomienia", "#ntime"); await check("powiadomienia", 1, "#ntime");
    await tab("urzadzenia", "[data-dev]");
    for (const [k, sel, min] of [["taryfa", "[data-rate]", 4], ["ev", "#ev_wyjazd", 1]]) {
      await p.evaluate((k) => { const d = [...document.querySelectorAll("[data-dev]")].find((e) => (S.dev.urzadzenia || []).some((u) => u.id === e.dataset.dev && u.kategoria === k)); if (d) return d.click();
        openSheet(null); document.querySelector(`#sheet [data-cat="${k}"]`).click(); const m = document.querySelector("#sheet [data-brand]"); if (m) m.click(); }, k);
      await p.waitForSelector("#sheet " + sel, {state: "attached", timeout: 8000}); await check(k, min, "#sheet " + sel); await p.evaluate(() => closeSheet()); await p.waitForTimeout(200); }
    await p.close(); }
  console.log(bad.join("\n") || "ok"); await b.close(); process.exit(bad.length ? 1 : 0);
})().catch((e) => { console.error(bad.join("\n"), e); process.exit(1); });
