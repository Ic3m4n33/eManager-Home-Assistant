// =====================================================================
//  KREATOR: podłączenie domu bez wiedzy technicznej + sprawdzanie, czy wybrane czujniki są właściwe
//  (eManager sam szuka dowodów; użytkownik tylko potwierdza prostymi odpowiedziami)
// =====================================================================
Object.assign(T.pl, {
  su_falownik:"Falownik i bateria", su_pogoda:"Pogoda i prognoza słońca", su_taryfa:"Taryfa prądu",
  wz_t:"Podłączanie domu", wz_step:"Krok {n} z {m}", wz_next:"Dalej", wz_anyway:"Dalej mimo to", wz_back:"Wstecz", wz_again:"Szukaj ponownie", wz_run:"Uruchom kreator",
  wz_run_d:"Przeprowadzi Cię przez falownik, taryfę i pogodę i sprawdzi, czy wszystkie czujniki są właściwe. Niczego nie zmienia w falowniku.",
  wz_hi:"Witaj w eManager", wz_hi_l:"Znajdę Twój sprzęt w Home Assistant, sprawdzę, czy odczyty się zgadzają, i policzę pierwszy plan. Zajmie to kilka minut.", wz_start:"Zaczynamy",
  wz_1:"To znalazłem w Twoim domu", wz_1_l:"Odczyty na żywo z Home Assistant. W następnym kroku sprawdzę, czy są właściwe.",
  wz_soc:"Bateria", wz_pv:"Panele", wz_load:"Dom", wz_batt:"Moc baterii", wz_grid:"Sieć", wz_wx:"Pogoda", wz_sun:"Prognoza słońca",
  wz_none:"Nie znaleziono", wz_opt:"Nie znaleziono – eManager policzy to sam", wz_pick:"Wybierz z listy…",
  wz_noinv:"Nie widzę falownika w Home Assistant", wz_noinv_l:"eManager czyta falownik przez Home Assistant. Dodaj tam integrację swojego falownika (Ustawienia → Urządzenia i usługi → Dodaj integrację), a potem wróć tutaj i naciśnij „Szukaj ponownie”.",
  wz_miss:"Brakuje mi: {x}. Wybierz z listy – obok nazwy jest wartość z tej chwili.", wz_nobatt:"eManager planuje pracę baterii, więc na razie potrzebuje domu z baterią.",
  wz_2:"Sprawdzam, czy odczyty są właściwe", wz_2_ok:"Wszystko się zgadza", wz_2_ok_l:"To, co wpływa do domu, równa się temu, co dom i bateria zużywają. Czujniki są wybrane dobrze.",
  wz_many:"Znalezione falowniki: {n}", wz_many_l:"Wybierz jeden. Odczyty wezmę tylko z niego.",
  wz_2_run:"Porównuję: słońce i sieć z domem i baterią. Zgodne odczyty: {g} z {n}.", wz_2_wait:"Teraz płynie za mało prądu, żeby mieć pewność. Możesz włączyć czajnik albo iść dalej – dokończę sprawdzanie sam.",
  wz_2_some:"Na razie wszystko się zgadza. Oznaczone na zielono są pewne, resztę potwierdzę, gdy popłynie przez nie więcej prądu – pomoże czajnik.",
  wz_2_bad:"Odczyty nie zgadzają się ze sobą. Szukam lepszych czujników…", wz_2_part:"Nie ma czujnika mocy baterii albo sieci, więc nie da się porównać całości. Włącz czajnik, a sprawdzę odczyt domu.",
  wz_fix:"Poprawiłem wybór", wz_fix_l:"Poprzednie czujniki nie zgadzały się ze sobą. Z tymi wszystko się zgadza:", wz_undo:"Cofnij",
  wz_q:"Czy aplikacja falownika pokazuje to samo?", wz_q_v:"Bateria {s}%{d}.", wz_q_c:" i ładuje się ({w})", wz_q_o:" i oddaje prąd ({w})", wz_q_i:" i teraz odpoczywa", wz_yes:"Tak", wz_no:"Nie", wz_dunno:"Nie wiem", wz_q_done:"Dzięki, zapamiętane.",
  wz_q_no:"Wybierz czujnik, który pokazuje to samo co aplikacja falownika:",
  wz_k:"Test czajnika", wz_k_l:"Naciśnij przycisk, a potem włącz czajnik (albo inny mocny sprzęt). Sprawdzę, czy widać go w odczytach.", wz_k_b:"Zacznij test", wz_k_w:"Włącz teraz czajnik… czekam jeszcze {s} s", wz_k_ok:"Widać go: dom wzrósł o {w}. Odczyt domu jest właściwy.",
  wz_k_no:"Nie zobaczyłem czajnika. Odczyt domu może odświeżać się rzadko – spróbuj jeszcze raz i zostaw czajnik włączony dłużej.", wz_k_o:"Zużycie domu się nie zmieniło, ale zmieniło się coś innego. Czy to jest zużycie domu?", wz_use:"Użyj tego",
  wz_why:"Wpisz jeszcze pojemność baterii i moc paneli.", wz_ac:"Moc falownika (kW) – opcjonalnie", wz_ac_h:"Z naklejki na falowniku, np. 5. Puste = liczę dla 3 kW.", wz_num:"Liczby, których nie da się odczytać", wz_kwh:"Pojemność baterii (kWh)", wz_kwh_h:"Z naklejki na baterii albo z umowy. Kilka baterii – podaj sumę.", wz_kwh_f:"Znalazłem w odczytach: {v} kWh.", wz_kwp:"Moc paneli (kWp)", wz_kwp_h:"Z umowy na panele. Liczba paneli × moc jednego, np. 12 × 0,43 = 5,2.",
  wz_3:"Jak płacisz za prąd?", wz_3_l:"Ceny znajdziesz na rachunku albo w aplikacji dostawcy.", wz_3_have:"Taryfa jest już ustawiona", wz_3_chg:"Zmień taryfę",
  wz_noc:"Tańszy prąd w nocy", wz_noc_d:"Np. Economy 7, Octopus Go, G12", wz_flat:"Jedna cena cały czas", wz_flat_d:"Np. zwykła taryfa, G11", wz_agile:"Cena zmienia się co pół godziny", wz_agile_d:"Octopus Agile", wz_inna:"Inaczej", wz_inna_d:"Kilka cen w ciągu doby",
  wz_lo:"Cena nocna ({c})", wz_hi_p:"Cena w pozostałych godzinach ({c})", wz_one:"Cena ({c})", wz_from:"Tanio od", wz_to:"do", wz_exp:"Ile dostajesz za oddany prąd ({c})", wz_exp_h:"Jeśli nic – zostaw 0.", wz_cur:"Waluta", wz_no_octo:"Do tej taryfy potrzebna jest integracja Octopus Energy w Home Assistant. Nie widzę jej – dodaj ją i naciśnij „Szukaj ponownie”, albo wybierz inny rodzaj.", wz_octo_ok:"Ceny będą pobierane automatycznie z integracji Octopus Energy.",
  wz_4:"Pogoda i reszta sprzętu", wz_4_l:"Prognoza mówi, ile jutro da słońce i ile ładować w nocy.", wz_nowx:"Nie widzę pogody w Home Assistant. Dodaj tam integrację pogody (np. Met.no) i naciśnij „Szukaj ponownie”.", wz_out:"Czy to temperatura na dworze?", wz_nosun:"Brak osobnej prognozy słońca. eManager policzy ją z zachmurzenia. Dokładniejszą da darmowa integracja Forecast.Solar albo Open-Meteo.", wz_more:"Znalazłem też", wz_more_l:"Zaznaczone dodam teraz.", wz_nomore:"Nie znalazłem innych urządzeń, które eManager zna. Możesz dodać je później w zakładce Urządzenia.",
  wz_5:"Gotowe", wz_5_l:"Liczę pierwszy plan…", wz_5_ok:"Pierwszy plan jest gotowy.", wz_5_err:"Dane są zapisane, ale plan jeszcze nie powstał: {e}", wz_mon:"eManager tylko doradza. Niczego nie zmieni w falowniku, dopóki sam tego nie włączysz.", wz_mon2:"Tryb pracy zostaje taki, jaki był.", wz_keep:"Sprawdzam dalej w tle. Jeśli coś się nie zgodzi, zobaczysz to na karcie urządzenia.", wz_show:"Zobacz plan",
  vf_ok:"Sprawdzone", vf_run:"Odczyt działa", vf_bad:"Wymaga uwagi", vf_none:"Brak odczytów", vf_t:"Sprawdzam urządzenie", vf_t_ok:"Działa poprawnie", vf_t_bad:"Coś się nie zgadza", vf_l_ok:"Wszystkie odczyty są sprawdzone.", vf_l_run:"Odczyty działają. Pełne potwierdzenie przyjdzie, gdy urządzenie popracuje – możesz włączyć je na chwilę teraz albo zamknąć to okno.", vf_l_bad:"Zobacz zaznaczone pozycje i wybierz inny czujnik.", vf_done:"Gotowe", vf_edit:"Zmień czujniki",
});
Object.assign(T.en, {
  su_falownik:"Inverter and battery", su_pogoda:"Weather and solar forecast", su_taryfa:"Electricity tariff",
  wz_t:"Connecting your home", wz_step:"Step {n} of {m}", wz_next:"Next", wz_anyway:"Continue anyway", wz_back:"Back", wz_again:"Search again", wz_run:"Run the setup guide",
  wz_run_d:"Takes you through the inverter, tariff and weather and checks that every sensor is the right one. It changes nothing in the inverter.",
  wz_hi:"Welcome to eManager", wz_hi_l:"I'll find your equipment in Home Assistant, check that the readings add up and work out the first plan. It takes a few minutes.", wz_start:"Get started",
  wz_1:"Here's what I found in your home", wz_1_l:"Live readings from Home Assistant. Next, I'll check they're the right ones.",
  wz_soc:"Battery", wz_pv:"Solar", wz_load:"Home", wz_batt:"Battery power", wz_grid:"Grid", wz_wx:"Weather", wz_sun:"Solar forecast",
  wz_none:"Not found", wz_opt:"Not found – eManager works it out itself", wz_pick:"Choose from the list…",
  wz_noinv:"I can't see an inverter in Home Assistant", wz_noinv_l:"eManager reads the inverter through Home Assistant. Add your inverter's integration there (Settings → Devices & services → Add integration), then come back and press “Search again”.",
  wz_miss:"I'm missing: {x}. Choose from the list – each name shows its value right now.", wz_nobatt:"eManager plans what the battery does, so for now it needs a home with a battery.",
  wz_2:"Checking the readings are right", wz_2_ok:"Everything adds up", wz_2_ok_l:"What flows into the home equals what the home and battery use. The right sensors are selected.",
  wz_many:"{n} inverters found", wz_many_l:"Choose one. Readings will come only from it.",
  wz_2_run:"Comparing solar and grid with home and battery. Matching readings: {g} of {n}.", wz_2_wait:"Too little power is flowing to be sure. You can switch on a kettle or carry on – I'll finish checking by myself.",
  wz_2_some:"Everything matches so far. The green ones are certain; I'll confirm the rest once more power flows through them – a kettle helps.",
  wz_2_bad:"The readings don't match each other. Looking for better sensors…", wz_2_part:"There's no battery or grid power sensor, so I can't compare everything. Switch on a kettle and I'll check the home reading.",
  wz_fix:"I corrected the selection", wz_fix_l:"The previous sensors didn't match each other. With these, everything adds up:", wz_undo:"Undo",
  wz_q:"Does your inverter's app show the same?", wz_q_v:"Battery {s}%{d}.", wz_q_c:" and charging ({w})", wz_q_o:" and discharging ({w})", wz_q_i:" and idle right now", wz_yes:"Yes", wz_no:"No", wz_dunno:"Not sure", wz_q_done:"Thanks, noted.",
  wz_q_no:"Pick the sensor that shows the same as your inverter's app:",
  wz_k:"Kettle test", wz_k_l:"Press the button, then switch on a kettle (or another powerful appliance). I'll check it shows up in the readings.", wz_k_b:"Start the test", wz_k_w:"Switch the kettle on now… waiting {s} s more", wz_k_ok:"I can see it: the home went up by {w}. The home reading is right.",
  wz_k_no:"I didn't see the kettle. The home reading may refresh rarely – try again and leave the kettle on longer.", wz_k_o:"The home reading didn't change, but something else did. Is this the home's use?", wz_use:"Use this",
  wz_why:"Enter the battery capacity and panel size.", wz_ac:"Inverter power (kW) – optional", wz_ac_h:"From the inverter's label, e.g. 5. Empty = I assume 3 kW.", wz_num:"Numbers I can't read", wz_kwh:"Battery capacity (kWh)", wz_kwh_h:"From the battery's label or your contract. Several batteries – enter the total.", wz_kwh_f:"Found in the readings: {v} kWh.", wz_kwp:"Solar panel size (kWp)", wz_kwp_h:"From your solar contract. Panels × size of one, e.g. 12 × 0.43 = 5.2.",
  wz_3:"How do you pay for electricity?", wz_3_l:"You'll find the prices on your bill or in your supplier's app.", wz_3_have:"Your tariff is already set", wz_3_chg:"Change the tariff",
  wz_noc:"Cheaper at night", wz_noc_d:"E.g. Economy 7, Octopus Go", wz_flat:"One price all day", wz_flat_d:"E.g. a standard tariff", wz_agile:"Price changes every half hour", wz_agile_d:"Octopus Agile", wz_inna:"Something else", wz_inna_d:"Several prices through the day",
  wz_lo:"Night price ({c})", wz_hi_p:"Price the rest of the time ({c})", wz_one:"Price ({c})", wz_from:"Cheap from", wz_to:"to", wz_exp:"What you're paid for exports ({c})", wz_exp_h:"Nothing? Leave 0.", wz_cur:"Currency", wz_no_octo:"This tariff needs the Octopus Energy integration in Home Assistant. I can't see it – add it and press “Search again”, or choose another type.", wz_octo_ok:"Prices will come automatically from the Octopus Energy integration.",
  wz_4:"Weather and other equipment", wz_4_l:"The forecast says how much sun tomorrow brings and how much to charge overnight.", wz_nowx:"I can't see any weather in Home Assistant. Add a weather integration there (e.g. Met.no) and press “Search again”.", wz_out:"Is this the outdoor temperature?", wz_nosun:"No separate solar forecast. eManager will work it out from cloud cover. The free Forecast.Solar or Open-Meteo integration is more accurate.", wz_more:"I also found", wz_more_l:"Ticked ones will be added now.", wz_nomore:"I found no other equipment eManager knows. You can add some later on the Devices tab.",
  wz_5:"All set", wz_5_l:"Working out the first plan…", wz_5_ok:"Your first plan is ready.", wz_5_err:"Everything is saved, but there's no plan yet: {e}", wz_mon:"eManager only advises. It won't change anything in the inverter until you switch that on yourself.", wz_mon2:"The working mode stays as it was.", wz_keep:"I'll keep checking in the background. If something doesn't match, you'll see it on the device's card.", wz_show:"See the plan",
  vf_ok:"Checked", vf_run:"Reading works", vf_bad:"Needs attention", vf_none:"No readings", vf_t:"Checking the device", vf_t_ok:"Working correctly", vf_t_bad:"Something doesn't match", vf_l_ok:"Every reading is checked.", vf_l_run:"The readings work. Full confirmation comes when the device has run – you can switch it on briefly now or close this window.", vf_l_bad:"Look at the marked items and choose another sensor.", vf_done:"Done", vf_edit:"Change sensors",
});

const WZ_CORE = [["bateria_procent", "wz_soc", "batt"], ["moc_pv", "wz_pv", "sun"], ["zuzycie_domu", "wz_load", "home"], ["moc_baterii", "wz_batt", "bolt"], ["moc_sieci_falownik", "wz_grid", "pylon"]];
const WZ_MUST = ["bateria_procent", "moc_pv", "zuzycie_domu"], WZ_N = 5;
const WZ_MINOR = {GBP: "p", EUR: "ct", PLN: "gr", USD: "¢"};
const wzPost = async (u, b) => (await fetch(u, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(b)})).json();
const wzVal = (st) => fmtState(st) ?? tr("no_data");
// moc baterii i sieci bez znaku: minus znaczy co innego w każdej integracji i tylko myli
const wzRoleVal = (r, st) => st && (r === "moc_baterii" || r === "moc_sieci_falownik") && !isNaN(Number(st.stan)) ? wzVal({...st, stan: Math.abs(Number(st.stan))}) : wzVal(st);
const VF_LOOK = {potwierdzone: ["check", "--green", "vf_ok"], dziala: ["refresh", "--blue", "vf_run"], zle: ["warn", "--orange", "vf_bad"], brak: ["info", "--gray", "vf_none"]};
function vfChip(stan) { const [ic, c, k] = VF_LOOK[stan] || VF_LOOK.brak;
  return `<span class="chip vf" style="background:color-mix(in srgb,var(${c}) 15%,transparent);color:color-mix(in srgb,var(${c}) 78%,var(--text))">${icon(ic, 13)}${esc(tr(k))}</span>`; }
// Znacznik na karcie urządzenia (zakładka Urządzenia)
function vfBadge(id) { const r = ((S.ver || {}).urzadzenia || []).find((x) => x.id === id); return r && r.stan !== "brak" ? vfChip(r.stan) : ""; }
async function loadVerify() { try { S.ver = await getJSON("api/weryfikacja"); } catch (e) { S.ver = null; } }

// ---------- Po dodaniu / zmianie urządzenia: od razu sprawdź, czy działa ----------
function openCheck(id) { S.sheet = {step: "spr", id}; checkTick(); }
async function checkTick() {
  const sh = S.sheet; if (!sh || sh.step !== "spr") return;
  clearTimeout(sh.t); await loadVerify();
  await settled(); if (S.sheet !== sh) return;
  wzTicked(renderCheck); sh.t = setTimeout(checkTick, 5000);
}
function renderCheck() {
  const sh = S.sheet, v = ((S.ver || {}).urzadzenia || []).find((x) => x.id === sh.id), dev = S.dev.urzadzenia.find((x) => x.id === sh.id);
  if (!v || !dev) return closeSheet();
  const bad = v.stan === "zle", ok = v.stan === "potwierdzone", R = S.dev.katalog.odczyty;
  const rows = v.odczyty.slice().sort((a, b) => (b.stan === "zle") - (a.stan === "zle"));
  wzFrame(devLabel(dev), `<div class="wz-head"><h3>${esc(tr(bad ? "vf_t_bad" : ok ? "vf_t_ok" : "vf_t"))}</h3><p class="lead">${esc(tr(bad ? "vf_l_bad" : ok ? "vf_l_ok" : "vf_l_run"))}</p></div>
    <div class="wz-rows">${rows.map((r) => `<div class="wz-row"><div class="wz-m"><b>${esc(L(R[r.rola].label))}</b><span class="small muted">${esc(L(r.opis))}</span></div>
      <span class="wz-v">${esc(roleVal(r.rola, (S.dev.stany || {})[r.encja]) ?? "")}</span>${vfChip(r.stan)}</div>`).join("")}</div>`,
    `<button class="btn ghost" id="vfEdit">${esc(tr("vf_edit"))}</button><button class="btn" data-act="close">${esc(tr("vf_done"))}</button>`);
  $("#vfEdit").onclick = () => { clearTimeout(sh.t); openSheet(JSON.parse(JSON.stringify(dev))); };
  document.querySelectorAll("#sheet [data-act=close]").forEach((b) => b.onclick = () => { clearTimeout(sh.t); closeSheet(); render(); });
}
let WZ_HTML = "", WZ_TICK = false;
function wzTicked(fn) { WZ_TICK = true; try { fn(); } finally { WZ_TICK = false; } }
function wzFrame(title, body, foot, cls = "") {
  const html = `<div class="sheet-bg still" id="sbg"><div class="sheet wz ${cls}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
    <header><h2>${esc(title)}</h2><button class="icon-btn" data-act="close" aria-label="${esc(tr("cancel"))}">${icon("x", 18)}</button></header>
    <div class="body">${body}</div><footer>${foot}</footer></div></div>`;
  document.body.style.overflow = "hidden";
  // samo sprawdzanie co kilka sekund, a na ekranie nic nowego: nie ruszamy arkusza, bo można go akurat przewijać
  if (WZ_TICK && WZ_HTML === html && $("#sheet .wz")) return;
  WZ_HTML = html; keepSheet("wz" + (S.wiz ? S.wiz.k : "spr"), () => { $("#sheet").innerHTML = html; });
}

// ---------- Kreator ----------
async function openWizard() {
  S.wiz = {k: 1, load: true}; S.sheet = {step: "wiz"}; renderWizard();
  await wzLoad();
}
async function wzLoad() {
  const w = S.wiz; w.load = true; renderWizard();
  try { const [d] = await Promise.all([getJSON("api/kreator"), loadDevices(), loadConn(), (async () => { S.ents = await getJSON("api/encje"); })()]);
    w.d = d; w.enc = {...d.falownik.encje, ...(w.mine || {})};      // świeże wykrycie + to, co użytkownik wybrał sam
    const p = d.falownik.parametry || {}, cap = S.dev && S.dev.pojemnosc;
    w.kwh = w.kwh ?? (d.falownik.jest ? p.pojemnosc_baterii_kwh : cap ? cap.kwh : ""); w.kwp = w.kwp ?? (d.falownik.jest ? p.moc_paneli_kwp : ""); w.ac = w.ac ?? (d.falownik.jest && p.limit_falownika_w ? p.limit_falownika_w / 1000 : "");
    const oldW = S.dev && S.dev.urzadzenia.find((x) => x.id === "pogoda"); w.hadT = !!(oldW && oldW.encje.temperatura_zewnetrzna);
    w.wx = w.wx || d.pogoda.encje.pogoda; w.off = w.off || {};
    if (!w.tax) { const t = S.dev.urzadzenia.find((x) => x.id === "taryfa"), have = !d.brakuje.includes("taryfa") && !(t && t.przyklad);        // stawki z fabrycznej konfiguracji to przykład, nie ceny użytkownika
      w.tax = {have, typ: null, cur: (have && t && t.parametry.waluta) || (WZ_MINOR[d.waluta] ? d.waluta : "GBP"), lo: "", hi: "", od: "00:00", do: "07:00", exp: have && t ? t.parametry.eksport_pensy : 0, rows: [{od: "00:00", do: "00:00", pensy: ""}]}; }
    w.err = null; } catch (e) { w.err = tr("offline"); }
  w.link = w.link || {con: null, unit: null, name: ""};
  if (!w.err && S.conn.rejestr && !w.d.falownik.jest) {                       // bez wyboru użytkownika nic nie jest wstawione
    if (w.link.unit && !connUnit(w.link)) w.link.unit = null;
    const sure = S.conn.polaczenia.filter((c) => c.pewne), one = !w.link.con && sure.length === 1 ? connPick(w.link, sure[0].integracja) : null;
    if (one) { w.link.unit = one.id; w.link.name = one.pelna || one.nazwa || one.model || ""; }
    const u = w.link.unit && connUnit(w.link); if (u) await wzUnit(u.marka, u.id); else w.enc = {};
  }
  w.load = false; if (S.wiz === w && S.sheet) renderWizard();
}
// Wybrany falownik: odczyty tylko z niego (nic nie jest jeszcze zapisane)
async function wzUnit(marka, id) {
  const w = S.wiz; w.err = null;
  try { const r = await wzPost("api/wykryj", {kategoria: "falownik", marka, jednostka: id, id: "falownik"});
    Object.assign(w.d.falownik, {marka, jednostka: r.jednostka, stan: r.stan, kandydaci: r.kandydaci, parametry: w.d.falownik.parametry});
    w.enc = {}; w.mine = {}; w.unit = [marka, id];
    for (const [k, v] of Object.entries(r.encje || {})) if (v) w.enc[k] = v; } catch (e) { w.err = tr("offline"); }
  if (S.wiz === w) renderWizard();
}
function wzClose() { const w = S.wiz; if (w) clearTimeout(w.t); S.wiz = null; closeSheet(); loadState(); }
function wzGo(k) { const w = S.wiz; clearTimeout(w.t); w.k = k; w.err = null; const b = $("#sheet .body"); if (b) b.scrollTop = 0;
  if (k === 2) { w.chk = null; w.fixed = null; w.first = true; wzTick(); } if (k === 5) wzPlan(); renderWizard(); }
async function wzTick() {
  const w = S.wiz; if (!w || w.k !== 2) return;
  clearTimeout(w.t);
  const body = {encje: w.enc, kandydaci: w.d.falownik.kandydaci, nowy: !!w.first, czajnik: !!w.kettle}; w.first = false; w.kettle = false;
  try { const r = await wzPost("api/kreator/sprawdz", body);
    if (S.wiz !== w || w.k !== 2) return;
    w.chk = r;
    // lepszy zestaw czujników: podmieniamy w kreatorze (nic nie jest jeszcze zapisane) i mówimy o tym wprost
    if (r.zamiana && Object.keys(r.zamiana).length && !w.noFix) { w.prev = {...w.enc}; w.fixed = r.zamiana; Object.assign(w.enc, r.zamiana); } } catch (e) {}
  await settled(); if (S.wiz !== w || w.k !== 2) return;
  const a = document.activeElement;                          // nie przerywaj pisania ani wybierania z listy
  if (!(a && a.closest("#sheet") && /INPUT|SELECT/.test(a.tagName))) wzTicked(renderWizard); else w.late = true;
  w.t = setTimeout(wzTick, w.chk && w.chk.czajnik && w.chk.czajnik.stan === "czeka" ? 2500 : 4000);
}
function wzSelect(role, cur) {
  const c = (w => (w.d.falownik.kandydaci[role] || []))(S.wiz), R = S.dev.katalog.odczyty[role], by = entBy();
  const okU = (e) => !R.units.length || R.units.includes(e.jednostka);
  const rest = (S.ents || []).filter((e) => R.domains.includes(e.domena) && okU(e) && !c.includes(e.id)).map((e) => e.id);
  const opt = (id) => { const e = by[id]; return e ? `<option value="${esc(id)}" ${id === cur ? "selected" : ""}>${esc(e.nazwa)} · ${esc(fmtState({stan: e.stan, jednostka: e.jednostka}) ?? "—")}</option>` : ""; };
  return `<select data-wzrole="${role}" aria-label="${esc(L(R.label))}"><option value="">${esc(tr("wz_pick"))}</option>${c.filter((x) => by[x] && okU(by[x])).map(opt).join("")}${rest.slice(0, 200).map(opt).join("")}</select>`;
}
const wzSt = (id) => { const s = S.wiz.chk && S.wiz.chk.stany[id]; if (s) return s; const e = id && entBy()[id]; return e ? {stan: e.stan, jednostka: e.jednostka, nazwa: e.nazwa} : null; };
function wz1() {
  const w = S.wiz, d = w.d, miss = WZ_MUST.filter((r) => !w.enc[r]);
  const con = S.conn && S.conn.rejestr && !d.falownik.jest, pickBox = con ? connPanel(w.link) : "";
  if (con && !w.link.unit) return pickBox;
  if (miss.length === 3) return `<div class="wz-head"><h3>${esc(tr("wz_noinv"))}</h3><p class="lead">${esc(tr("wz_noinv_l"))}</p></div><p class="muted small">${esc(tr("wz_nobatt"))}</p>`;
  const M = S.dev.katalog.kategorie.falownik.marki, wx = d.pogoda.encje;
  const row = (ic, name, sub, val, ok) => `<div class="wz-row"><span class="wz-ic${ok ? "" : " off"}">${icon(ic, 18)}</span><div class="wz-m"><b>${esc(name)}</b>${sub ? `<span class="small muted">${esc(sub)}</span>` : ""}</div><span class="wz-v">${esc(val)}</span></div>`;
  return `${pickBox}<div class="wz-head"><h3>${esc(tr("wz_1"))}</h3><p class="lead">${esc(tr("wz_1_l"))}</p></div>
    <div class="wz-rows">${WZ_CORE.map(([r, k, ic]) => { const s = wzSt(w.enc[r]);
      return row(ic, tr(k), s ? s.nazwa : tr(WZ_MUST.includes(r) ? "wz_none" : "wz_opt"), s ? wzRoleVal(r, s) : "—", !!s); }).join("")}
      ${row("cloud", tr("wz_wx"), wzSt(wx.pogoda) ? wzSt(wx.pogoda).nazwa : tr("wz_none"), wzSt(wx.pogoda) ? wzVal(wzSt(wx.pogoda)) : "—", !!wx.pogoda)}</div>
    <p class="small muted">${esc(L(M[d.falownik.marka]) || "")}</p>
    ${miss.length ? `<div class="wz-box"><p>${esc(tr("wz_miss", {x: miss.map((r) => L(S.dev.katalog.odczyty[r].label)).join(", ")}))}</p>${miss.map((r) => `<label class="wz-f"><span>${esc(L(S.dev.katalog.odczyty[r].label))}</span>${wzSelect(r, "")}</label>`).join("")}</div>` : ""}`;
}
function wz2() {
  const w = S.wiz, c = w.chk, O = c ? Object.fromEntries(c.wynik.odczyty.map((x) => [x.rola, x])) : {};
  if (!c) return `<div class="wz-head"><h3>${esc(tr("wz_2"))}</h3></div><div class="wz-spin"><div class="spin"></div></div>`;
  const b = c.bilans, ok = b.stan === "ok" && ["zuzycie_domu", "moc_baterii"].every((r) => (O[r] || {}).stan === "potwierdzone"), names = {}; WZ_CORE.forEach(([r, k]) => names[r] = tr(k));
  const quiet = b.stan === "za_malo" && !b.odczyty;
  const head = ok ? [tr("wz_2_ok"), tr("wz_2_ok_l")] : [tr("wz_2"), b.stan === "zle" ? tr("wz_2_bad") : b.stan === "brak" ? tr("wz_2_part") : b.stan === "ok" ? tr("wz_2_some") : quiet ? tr("wz_2_wait") : tr("wz_2_run", {g: b.zgodne, n: b.potrzeba})];
  const soc = wzSt(w.enc.bateria_procent), bw = c.bateria_w, dir = bw === null || bw === undefined ? "" : Math.abs(bw) < 60 ? tr("wz_q_i") : tr(bw > 0 ? "wz_q_c" : "wz_q_o", {w: kw(Math.abs(bw))});
  const q = !soc ? "" : w.ans === "tak" ? `<div class="wz-box good">${icon("check", 18)}<span>${esc(tr("wz_q_done"))}</span></div>` : w.ans === "nw" ? ""
    : `<div class="wz-box"><b>${esc(tr("wz_q"))}</b><p>${esc(tr("wz_q_v", {s: num(Number(soc.stan), 0), d: dir}))}</p>${w.ans === "nie"
        ? `<p class="small muted">${esc(tr("wz_q_no"))}</p><label class="wz-f"><span>${esc(tr("wz_soc"))}</span>${wzSelect("bateria_procent", w.enc.bateria_procent)}</label><label class="wz-f"><span>${esc(tr("wz_batt"))}</span>${wzSelect("moc_baterii", w.enc.moc_baterii)}</label>
           <div class="wz-btns"><button class="btn" data-ans="tak">${esc(tr("wz_yes"))}</button></div>`
        : `<div class="wz-btns"><button class="btn" data-ans="tak">${esc(tr("wz_yes"))}</button><button class="btn ghost" data-ans="nie">${esc(tr("wz_no"))}</button><button class="btn ghost" data-ans="nw">${esc(tr("wz_dunno"))}</button></div>`}</div>`;
  const k = c.czajnik, kt = !k ? `<p>${esc(tr("wz_k_l"))}</p><div class="wz-btns"><button class="btn ghost" id="wzKettle">${esc(tr("wz_k_b"))}</button></div>`
    : k.stan === "czeka" ? `<p>${esc(tr("wz_k_w", {s: k.zostalo}))}</p>` : k.stan === "ok" ? `<p>${esc(tr("wz_k_ok", {w: kw(k.skok_w)}))}</p>`
    : k.stan === "inny" ? `<p>${esc(tr("wz_k_o"))}</p>${k.czujniki.map((id) => `<div class="wz-row"><div class="wz-m"><b>${esc((wzSt(id) || {}).nazwa || id)}</b></div><span class="wz-v">${esc(wzVal(wzSt(id)))}</span><button class="btn ghost" data-wzload="${esc(id)}">${esc(tr("wz_use"))}</button></div>`).join("")}`
    : `<p>${esc(tr("wz_k_no"))}</p><div class="wz-btns"><button class="btn ghost" id="wzKettle">${esc(tr("wz_k_b"))}</button></div>`;
  const cap = S.dev.pojemnosc;
  return `<div class="wz-head${ok ? " good" : b.stan === "zle" ? " bad" : ""}"><h3>${esc(head[0])}</h3><p class="lead">${esc(head[1])}</p></div>
    ${w.fixed ? `<div class="wz-box good"><div style="flex:1"><b>${esc(tr("wz_fix"))}</b><p>${esc(tr("wz_fix_l"))}</p>${Object.entries(w.fixed).map(([r, id]) => `<p class="small">${esc(names[r])}: <b>${esc((wzSt(id) || {}).nazwa || id)}</b></p>`).join("")}<button class="link" id="wzUndo">${esc(tr("wz_undo"))}</button></div></div>` : ""}
    <div class="wz-rows">${WZ_CORE.filter(([r]) => w.enc[r]).map(([r, n]) => { const x = O[r] || {stan: "dziala", opis: ""}; return `<div class="wz-row"><div class="wz-m"><b>${esc(tr(n))}</b><span class="small muted">${esc(L(x.opis))}</span></div><span class="wz-v">${esc(wzRoleVal(r, wzSt(w.enc[r])))}</span>${vfChip(x.stan)}</div>`; }).join("")}</div>
    ${q}<div class="wz-box${k && k.stan === "ok" ? " good" : ""}" style="display:block"><b>${esc(tr("wz_k"))}</b>${kt}</div>
    <div class="wz-box" style="display:block"><b>${esc(tr("wz_num"))}</b>
      <label class="wz-f"><span>${esc(tr("wz_kwh"))}<i class="small muted">${esc(cap && !w.d.falownik.jest ? tr("wz_kwh_f", {v: num(cap.kwh, 1)}) : tr("wz_kwh_h"))}</i></span><input type="number" inputmode="decimal" id="wzKwh" min="1" max="200" step="0.1" value="${esc(w.kwh ?? "")}"></label>
      <label class="wz-f"><span>${esc(tr("wz_kwp"))}<i class="small muted">${esc(tr("wz_kwp_h"))}</i></span><input type="number" inputmode="decimal" id="wzKwp" min="0.3" max="100" step="0.1" value="${esc(w.kwp ?? "")}"></label>
      <label class="wz-f"><span>${esc(tr("wz_ac"))}<i class="small muted">${esc(tr("wz_ac_h"))}</i></span><input type="number" inputmode="decimal" id="wzAc" min="0.5" max="30" step="0.1" value="${esc(w.ac ?? "")}"></label></div>`;
}
function wz3() {
  const t = S.wiz.tax, c = WZ_MINOR[t.cur];
  if (t.have) { const p = S.dev.urzadzenia.find((x) => x.id === "taryfa").parametry;
    return `<div class="wz-head good"><h3>${esc(tr("wz_3_have"))}</h3></div><div class="wz-rows">${(p.taryfa || []).map((r) => `<div class="wz-row"><div class="wz-m"><b>${esc(r.od)}–${esc(r.do)}</b></div><span class="wz-v">${num(r.pensy, 2)} ${esc(c)}</span></div>`).join("")}</div>
      <button class="btn ghost" id="wzChg">${esc(tr("wz_3_chg"))}</button>`; }
  const N = (id, lab, v, h) => `<label class="wz-f"><span>${esc(lab)}${h ? `<i class="small muted">${esc(h)}</i>` : ""}</span><input type="number" inputmode="decimal" step="0.01" min="0" max="200" data-tax="${id}" value="${esc(v)}"></label>`;
  const H = (id, lab, v) => `<label class="wz-f"><span>${esc(lab)}</span><input type="time" data-tax="${id}" value="${esc(v)}"></label>`;
  const oc = ((S.dev || {}).octopus || {}).import || [];
  let f = "";
  if (t.typ === "noc") f = H("od", tr("wz_from"), t.od) + H("do", tr("wz_to"), t.do) + N("lo", tr("wz_lo", {c}), t.lo) + N("hi", tr("wz_hi_p", {c}), t.hi);
  if (t.typ === "flat") f = N("hi", tr("wz_one", {c}), t.hi);
  if (t.typ === "agile") f = `<p>${esc(tr(oc.length ? "wz_octo_ok" : "wz_no_octo"))}</p>`;
  if (t.typ === "inna") f = `<div class="trow small muted"><span>${esc(tr("t_from"))}</span><span>${esc(tr("t_to"))}</span><span>${esc(c)}</span><span></span></div>${t.rows.map((r, i) => `<div class="trow"><input type="time" data-tr="${i}" data-k="od" value="${esc(r.od)}"><input type="time" data-tr="${i}" data-k="do" value="${esc(r.do)}"><input type="number" inputmode="decimal" step="0.01" min="0" max="200" data-tr="${i}" data-k="pensy" value="${esc(r.pensy)}"><button class="icon-btn" data-trdel="${i}" aria-label="−">${icon("x", 16)}</button></div>`).join("")}<button class="btn ghost" id="wzRow">${icon("plus", 15)}${esc(tr("t_add"))}</button>`;
  return `<div class="wz-head"><h3>${esc(tr("wz_3"))}</h3><p class="lead">${esc(tr("wz_3_l"))}</p></div>
    <div class="wz-pick">${["noc", "flat", "agile", "inna"].map((k) => `<button data-typ="${k}" aria-pressed="${t.typ === k}"><b>${esc(tr("wz_" + k))}</b><span class="small muted">${esc(tr("wz_" + k + "_d"))}</span></button>`).join("")}</div>
    ${t.typ ? `<div class="wz-box" style="display:block">${f}${t.typ === "agile" && !oc.length ? "" : N("exp", tr("wz_exp", {c}), t.exp, tr("wz_exp_h"))
      + `<label class="wz-f"><span>${esc(tr("wz_cur"))}</span><select data-tax="cur">${[["GBP", "£ GBP"], ["EUR", "€ EUR"], ["PLN", "zł PLN"], ["USD", "$ USD"]].map(([v, l]) => `<option value="${v}" ${t.cur === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>`}</div>` : ""}`;
}
function wz4() {
  const w = S.wiz, d = w.d, by = entBy(), P = propsVisible(), K = S.dev.katalog;
  return `<div class="wz-head"><h3>${esc(tr("wz_4"))}</h3><p class="lead">${esc(tr("wz_4_l"))}</p></div>
    ${w.wx ? `<label class="wz-f"><span>${esc(tr("wz_wx"))}</span><select id="wzWx">${[...new Set([w.wx, ...d.pogoda.do_wyboru])].map((id) => `<option value="${esc(id)}" ${id === w.wx ? "selected" : ""}>${esc((by[id] || {}).nazwa || id)} · ${esc(fmtState({stan: (by[id] || {}).stan}) ?? "—")}</option>`).join("")}</select></label>`
      : `<div class="wz-box"><p>${esc(tr("wz_nowx"))}</p></div>`}
    ${w.d.pogoda.encje.temperatura_zewnetrzna && !w.hadT ? `<label class="nphone" style="margin:6px 0"><input type="checkbox" id="wzTemp" ${w.noT ? "" : "checked"}><span style="flex:1"><b>${esc(tr("wz_out"))}</b><span class="small muted">${esc((by[d.pogoda.encje.temperatura_zewnetrzna] || {}).nazwa || "")}</span></span><span class="wz-v">${esc(wzVal(wzSt(d.pogoda.encje.temperatura_zewnetrzna)))}</span></label>` : ""}
    <div class="wz-row"><div class="wz-m"><b>${esc(tr("wz_sun"))}</b><span class="small muted">${esc(d.pogoda.slonce ? L(K.kategorie.pogoda.marki[d.pogoda.slonce]) : tr("wz_nosun"))}</span></div></div>
    ${P.length ? `<h3 class="rsec">${esc(tr("wz_more"))}</h3><p class="muted small">${esc(tr("wz_more_l"))}</p>${P.map((p, i) => { const id = p.kategoria + ":" + p.marka, r = (KEY_ROLES[p.kategoria] || []).find((x) => p.encje[x]);
      return `<label class="nphone"><input type="checkbox" data-wzp="${esc(id)}" ${w.off[id] ? "" : "checked"}><span style="flex:1"><b>${esc(L(K.kategorie[p.kategoria].marki[p.marka]))}</b><span class="small muted">${esc(L(K.kategorie[p.kategoria].label))}</span></span><span class="wz-v">${esc(r ? roleVal(r, S.dev.stany[p.encje[r]]) ?? "" : "")}</span></label>`; }).join("")}` : `<p class="muted small">${esc(tr("wz_nomore"))}</p>`}`;
}
function wz5() {
  const w = S.wiz, V = ((S.ver || {}).urzadzenia || []).filter((x) => x.stan !== "brak"), md = ((S.status || {}).sterowanie || {}).tryb;
  return `<div class="wz-head${w.plan === "ok" ? " good" : ""}"><h3>${esc(tr("wz_5"))}</h3><p class="lead">${esc(w.plan === "ok" ? tr("wz_5_ok") : w.plan ? tr("wz_5_err", {e: w.plan}) : tr("wz_5_l"))}</p></div>
    ${w.plan ? "" : `<div class="wz-spin"><div class="spin"></div></div>`}
    <div class="wz-rows">${V.map((x) => { const d = S.dev.urzadzenia.find((y) => y.id === x.id); return d ? `<div class="wz-row"><div class="wz-m"><b>${esc(devLabel(d))}</b></div>${vfChip(x.stan)}</div>` : ""; }).join("")}</div>
    ${S.ver && S.ver.zegar ? `<div class="wz-box">${icon("clock", 18)}<p style="flex:1;margin:0">${esc(L(S.ver.zegar))}</p></div>` : ""}
    <p>${esc(tr(!md || md === "doradca" ? "wz_mon" : "wz_mon2"))}</p><p class="muted small">${esc(tr("wz_keep"))}</p>`;
}
async function wzPlan() {
  const w = S.wiz; w.plan = null; const t0 = Date.now();
  await wzPost("api/przelicz", {}).catch(() => 0);
  const poll = async () => { if (S.wiz !== w || w.k !== 5) return;
    try { const j = await getJSON("api/stan"); S.status = j.status; S.data = j.wynik; } catch (e) {}
    await loadDevices(); await loadVerify();
    const s = S.status || {}, fresh = S.data && S.data.czas && parseT(S.data.czas).getTime() >= w.saved - 90000;
    if (!s.trwa && s.ma_wynik && !s.blad && (fresh || Date.now() - t0 > 60000)) w.plan = "ok";
    else if (!s.trwa && s.blad && Date.now() - t0 > 12000) w.plan = L(s.blad.tekst || s.blad.pl || s.blad) + "";
    if (S.wiz === w) renderWizard();
    if (!w.plan) w.t = setTimeout(poll, 3000); };
  poll();
}
// Zapis kroku – dokładnie tym samym, sprawdzonym zapisem co zwykły formularz urządzenia
async function wzSave() {
  const w = S.wiz, k = w.k, post = async (b) => { const r = await wzPost("api/urzadzenia", b); if (!r.ok) throw r.blad; return r; };
  w.busy = true; w.err = null; renderWizard();
  try {
    if (k === 2) { const f = w.d.falownik;
      await post({id: "falownik", kategoria: "falownik", marka: f.marka, nazwa: (w.link && w.link.unit ? w.link.name : f.nazwa) || null, encje: w.enc, parametry: {...f.parametry, pojemnosc_baterii_kwh: w.kwh, moc_paneli_kwp: w.kwp,
        // moc falownika: ogranicza też ładowanie i oddawanie z baterii, o ile użytkownik nie podał dokładniej
        ...(w.ac === "" ? {} : {limit_falownika_w: Math.round(w.ac * 1000), moc_ladowania_w: f.parametry.moc_ladowania_w || Math.round(w.ac * 1000), moc_rozladowania_w: f.parametry.moc_rozladowania_w || Math.round(w.ac * 1000)})}}); }
    if (k === 3 && !w.tax.have) { const t = w.tax, old = S.dev.urzadzenia.find((x) => x.id === "taryfa"), p = (old && old.parametry) || {};
      const n = (x) => x === "" || x === null ? NaN : Number(x); let rates = [];
      if (t.typ === "noc") rates = [{od: t.od, do: t.do, pensy: n(t.lo)}, {od: t.do, do: t.od, pensy: n(t.hi)}];
      if (t.typ === "flat") rates = [{od: "00:00", do: "00:00", pensy: n(t.hi)}];
      if (t.typ === "inna") rates = t.rows.map((r) => ({...r, pensy: n(r.pensy)}));
      if (rates.some((r) => isNaN(r.pensy))) throw {pl: "Wpisz cenę prądu.", en: "Enter the electricity price."};
      const oc = S.dev.octopus || {};
      await post({id: "taryfa", kategoria: "taryfa", marka: old && old.marka, encje: {}, parametry: {...p, taryfa: rates, tanie_okno: t.typ === "noc" ? [t.od, t.do] : ["00:00", "00:00"], waluta: t.cur, eksport_pensy: Number(t.exp || 0),
        zrodlo: t.typ === "agile" ? "octopus" : "custom", octopus_import: t.typ === "agile" ? (oc.import || [])[0] : null, octopus_eksport: t.typ === "agile" ? (oc.eksport || [])[0] || null : null}});
      t.have = true; await loadDevices(); }
    if (k === 4) { const g = w.d.pogoda; await post({id: "pogoda", kategoria: "pogoda", marka: g.marka, nazwa: g.nazwa, encje: {...g.encje, ...(w.noT ? {temperatura_zewnetrzna: null} : {}), pogoda: w.wx}, parametry: g.parametry || {}});
      for (const p of propsVisible()) if (!w.off[p.kategoria + ":" + p.marka] && !(await addProp(p))) throw {pl: "Nie udało się dodać: ", en: "Couldn't add: "}[LANG] + L(S.dev.katalog.kategorie[p.kategoria].marki[p.marka]);
      await loadDevices(); }
    w.saved = Date.now(); w.busy = false; wzGo(k + 1);
  } catch (e) { w.busy = false; w.err = L(e && (e.pl || typeof e === "string") ? e : tr("offline")); renderWizard(); const b = $("#sheet .body"); if (b) b.scrollTop = 0; }
}
function wzReady() {
  const w = S.wiz, r = (v, a, b) => Number(v) >= a && Number(v) <= b;
  if (w.load || !w.d) return false;
  if (w.k === 1 && S.conn && S.conn.rejestr && !w.d.falownik.jest && !w.link.unit) return false;
  if (w.k === 1) return WZ_MUST.every((x) => w.enc[x]);
  if (w.k === 2) return !!w.chk && r(w.kwh, 1, 200) && r(w.kwp, 0.3, 100) && (w.ac === "" || r(w.ac, 0.5, 30));
  if (w.k === 3) return w.tax.have || (!!w.tax.typ && !(w.tax.typ === "agile" && !((S.dev.octopus || {}).import || []).length));
  if (w.k === 4) return !!w.wx;
  return true;
}
function renderWizard() {
  const w = S.wiz; if (!w || !S.sheet) return;
  w.late = false;
  const body = w.load || !w.d ? (w.err ? `<div class="formerr">${esc(w.err)}</div>` : `<div class="wz-spin"><div class="spin"></div></div>`) : [wz1, wz2, wz3, wz4, wz5][w.k - 1]();
  const bad = w.k === 2 && w.chk && w.chk.bilans.stan === "zle", again = !w.load && ((w.k === 1 && !wzReady()) || (w.k === 3 && !wzReady() && w.tax && w.tax.typ === "agile") || (w.k === 4 && !w.wx));
  const foot = w.k === 5 ? `<button class="btn" id="wzEnd">${esc(tr("wz_show"))}</button>`
    : `${w.k > 1 ? `<button class="btn ghost" id="wzBack" style="margin-right:auto">${esc(tr("wz_back"))}</button>` : ""}${again ? `<button class="btn ghost" id="wzAgain">${esc(tr("wz_again"))}</button>` : ""}
       ${w.k === 2 && w.chk && !wzReady() ? `<span class="small muted" id="wzWhy">${esc(tr("wz_why"))}</span>` : ""}
       <button class="btn" id="wzNext" ${wzReady() && !w.busy ? "" : "disabled"}>${esc(w.busy ? tr("saving_btn") : tr(bad ? "wz_anyway" : "wz_next"))}</button>`;
  wzFrame(tr("wz_t"), `<div class="wz-bar" role="progressbar" aria-valuemin="1" aria-valuemax="${WZ_N}" aria-valuenow="${w.k}" aria-label="${esc(tr("wz_step", {n: w.k, m: WZ_N}))}">${Array.from({length: WZ_N}, (_, i) => `<i class="${i < w.k ? "on" : ""}"></i>`).join("")}</div>
    ${w.err && w.d ? `<div class="formerr">${esc(w.err)}</div>` : ""}${body}`, foot, "wide");
  const on = (id, f) => { const b = $("#" + id); if (b) b.onclick = f; }, all = (q, f) => document.querySelectorAll("#sheet " + q).forEach(f);
  all("[data-act=close]", (b) => b.onclick = wzClose);
  on("wzBack", () => wzGo(w.k - 1)); on("wzAgain", wzLoad); on("wzEnd", () => { wzClose(); go("teraz"); });
  on("wzNext", () => w.k === 1 ? wzGo(2) : wzSave());
  on("wzKettle", () => { w.kettle = true; wzTick(); });
  on("wzUndo", () => { w.enc = w.prev; w.fixed = null; w.noFix = true; w.first = true; wzTick(); });
  on("wzChg", () => { w.tax.have = false; renderWizard(); });
  on("wzRow", () => { w.tax.rows.push({od: "00:00", do: "00:00", pensy: ""}); renderWizard(); });
  all("[data-wzrole]", (s) => s.onchange = () => { w.mine = w.mine || {}; if (s.value) w.enc[s.dataset.wzrole] = w.mine[s.dataset.wzrole] = s.value; else { delete w.enc[s.dataset.wzrole]; delete w.mine[s.dataset.wzrole]; } w.first = true; w.fixed = null; if (w.k === 2) { s.blur(); wzTick(); } else renderWizard(); });
  if (w.k === 1 && w.link && S.conn) bindConn(w.link, () => { if (S.wiz === w && w.k === 1) renderWizard(); }, async (u) => {
    if (u) return wzUnit(u.marka, u.id); w.enc = {}; w.mine = {}; w.unit = null; });
  all("[data-wzload]", (b) => b.onclick = () => { w.enc.zuzycie_domu = b.dataset.wzload; w.first = true; w.fixed = null; wzTick(); });
  all("[data-ans]", (b) => b.onclick = async () => { const a = b.dataset.ans; w.ans = a; renderWizard();
    if (a !== "nw") { const E = {}; ["bateria_procent", "moc_baterii"].forEach((r) => { if (w.enc[r]) E[r] = w.enc[r]; }); await wzPost("api/weryfikacja/potwierdz", {tak: a === "tak", encje: E}); wzTick(); } });
  [["wzKwh", "kwh"], ["wzKwp", "kwp"], ["wzAc", "ac"]].forEach(([id, k]) => { const i = $("#" + id); if (i) i.oninput = () => { w[k] = i.value === "" ? "" : Number(i.value); const n = $("#wzNext"); if (n) n.disabled = !wzReady(); const y = $("#wzWhy"); if (y) y.hidden = wzReady(); }; });
  all("[data-typ]", (b) => b.onclick = () => { w.tax.typ = b.dataset.typ; renderWizard(); });
  all("[data-tax]", (i) => i.onchange = i.oninput = () => { w.tax[i.dataset.tax] = i.value; if (i.dataset.tax === "cur") renderWizard(); });
  all("[data-tr]", (i) => i.oninput = () => { w.tax.rows[+i.dataset.tr][i.dataset.k] = i.value; });
  all("[data-trdel]", (b) => b.onclick = () => { w.tax.rows.splice(+b.dataset.trdel, 1); renderWizard(); });
  const wt = $("#wzTemp"); if (wt) wt.onchange = () => { w.noT = !wt.checked; };
  const wx = $("#wzWx"); if (wx) wx.onchange = () => { w.wx = wx.value; };
  all("[data-wzp]", (c) => c.onchange = () => { w.off[c.dataset.wzp] = !c.checked; });
}
// Świeża instalacja: powitanie z jednym przyciskiem
function viewSetup() {
  return `<div class="grid"><section class="card s12 wz-hi"><div style="margin-bottom:18px">${langSeg()}</div><h2>${esc(tr("wz_hi"))}</h2><p class="lead">${esc(tr("wz_hi_l"))}</p><p class="muted">${esc(tr("wz_mon"))}</p>
    <button class="btn" id="wzStart">${esc(tr("wz_start"))}</button></section></div>`;
}
function bindSetup() { bindLook(); const b = $("#wzStart"); if (b) b.onclick = openWizard; }
