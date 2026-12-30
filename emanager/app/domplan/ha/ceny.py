"""Ceny prądu z encji Home Assistant – każda integracja, która trzyma ceny na dziś/jutro w atrybutach encji.

Tak jak przy falowniku: eManager sam znajduje w HA integracje z cenami, użytkownik wybiera i łączy.
Rozpoznajemy po KSZTAŁCIE danych, nie po nazwach: atrybut z listą pozycji, z których każda ma czas początku
i cenę. Tak podają m.in.:
  • RCE – Rynkowa Cena Energii (PSE, ha_rce):   today / tomorrow: [{start, tariff}]          zł/MWh
  • ENTSO-e (hass-entso-e):                      prices: [{time, price}]                        €/kWh
  • Nord Pool (custom nordpool), Energi Data:    raw_today / raw_tomorrow: [{start, end, value}]  np. PLN/kWh
  • EPEX Spot:                                   data: [{start_time, end_time, price_per_kwh}]
  • Octopus Energy ma własny odczyt (octopus.py) – tu go nie dublujemy.

Jednostkę bierzemy z encji (zł/MWh, PLN/kWh, €/kWh, c/kWh, gr/kWh…) i zamieniamy na grosze/pensy za kWh.
Ceny giełdowe nie zawierają dystrybucji i opłat – dlatego „dopłata” (gr/kWh) dodawana do każdej ceny.
Sloty godzinowe dzielimy na dwie półgodziny, 15-minutowe uśredniamy do półgodziny. Tylko odczyt.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, time

from ..inputs import Rate, Tariff, _slot_key

TIME_KEYS = ("start", "start_time", "startsAt", "starts_at", "time", "from", "valid_from", "begin", "datetime", "hour")
PRICE_KEYS = ("price_per_kwh", "price_ct_per_kwh", "value", "price", "tariff", "total", "rate", "value_inc_vat", "cena")
MIN_SLOTS = 8                      # mniej przyszłych półgodzin = to nie jest encja z cenami na przód

# Znane integracje cen (domena z rejestru HA → nazwa i która encja ma ceny). Wybór po stałych kluczach
# integracji (translation_key / unique_id), nie po nazwach encji. Same ceny czytamy z danych encji.
# „lista” = ceny na dziś/jutro w atrybutach; „plan” = strefy taryfy (godziny z ustawień integracji, ceny z atrybutów).
PROFILES = {
    "octopus_energy":    {"nazwa": "Octopus Energy", "rodzaj": "octopus"},
    "rce":               {"nazwa": "RCE – Rynkowa Cena Energii (PSE)", "rodzaj": "lista"},
    "nordpool":          {"nazwa": "Nord Pool", "rodzaj": "lista"},
    "entsoe":            {"nazwa": "ENTSO-e", "rodzaj": "lista"},
    "epex_spot":         {"nazwa": "EPEX Spot", "rodzaj": "lista"},
    "energidataservice": {"nazwa": "Energi Data Service", "rodzaj": "lista"},
    "energy_hub_poland": {"nazwa": "Energy Hub Poland", "rodzaj": "hub"},
}
HUB_PLANS = ("g11", "g12", "g12w", "g13")      # Energy Hub Poland: taryfy, których strefy umiemy odtworzyć z ustawień


def _when(v) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is not None:                     # czas lokalny HA (jak w octopus.py): bez strefy
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


def factor(unit: str | None, key: str, values: list[float]) -> float:
    """Mnożnik → grosze/pensy za kWh. Klucz „price_ct_per_kwh” mówi sam za siebie; inaczej jednostka encji;
    bez jednostki – rząd wielkości (setki = za MWh, ułamki = za kWh w złotych/euro)."""
    if key == "price_ct_per_kwh":
        return 1.0
    u = (unit or "").lower().replace(" ", "")
    if u:
        money = u.split("/")[0]
        minor = money in ("gr", "gr.", "grosz", "ct", "c", "cent", "cents", "p", "pence", "öre", "ore", "øre")
        return (1.0 if minor else 100.0) / (1000.0 if "mwh" in u else 1.0)
    vals = sorted(abs(v) for v in values) or [0]
    med = vals[len(vals) // 2]
    if med > 50:
        return 100.0 / 1000.0                    # np. 450 zł/MWh → 45 gr/kWh
    if med < 5:
        return 100.0                             # np. 0,62 zł/kWh → 62 gr/kWh
    return 1.0


def series(state: dict | None) -> tuple[list[tuple[datetime, float]], str | None]:
    """Encja → [(początek, cena w jednostce encji)] i klucz ceny. Pusta lista = brak cen na przód."""
    attrs = (state or {}).get("attributes") or {}
    best: dict[datetime, float] = {}
    pkey = None
    base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
    for name, day in (("today_prices", 0), ("tomorrow_prices", 1)):     # {0: cena, 1: cena, …} – godzina doby
        val = attrs.get(name)
        if isinstance(val, dict):
            for h, p in val.items():
                try:
                    hh, pp = int(h), float(p)
                except (TypeError, ValueError):
                    continue
                if 0 <= hh <= 23:
                    best[base + timedelta(days=day, hours=hh)] = pp
                    pkey = pkey or "price"
    for name, val in attrs.items():
        if not isinstance(val, list) or not val or not isinstance(val[0], dict):
            continue
        tk = next((k for k in TIME_KEYS if k in val[0]), None)
        pk = next((k for k in PRICE_KEYS if k in val[0]), None)
        if not tk or not pk:
            continue
        for row in val:
            t = _when(row.get(tk))
            try:
                p = float(row.get(pk))
            except (TypeError, ValueError):
                continue
            if t is not None:
                best[t] = p
        pkey = pkey or pk
    return sorted(best.items()), pkey


def half_hours(pts: list[tuple[datetime, float]]) -> dict[str, float]:
    """Dowolny krok (15 min, 30 min, 1 h) → ceny półgodzinne (średnia z krótszych, kopia dłuższych)."""
    if not pts:
        return {}
    step = min(((b[0] - a[0]) for a, b in zip(pts, pts[1:]) if b[0] > a[0]), default=timedelta(hours=1))
    out: dict[str, list[float]] = {}
    for t, p in pts:
        n = max(1, int(step.total_seconds() // 1800))
        for i in range(n):                          # godzina → dwie półgodziny
            s = t + timedelta(minutes=30 * i)
            k = _slot_key(s.replace(minute=0 if s.minute < 30 else 30, second=0, microsecond=0))
            out.setdefault(k, []).append(p)
    return {k: sum(v) / len(v) for k, v in out.items()}


def prices(state: dict | None, addon: float = 0.0) -> dict[str, float]:
    """Ceny półgodzinne w groszach/pensach za kWh (z dopłatą). Wartości poza rozsądnym zakresem odrzucamy."""
    pts, key = series(state)
    if not pts:
        return {}
    f = factor(((state or {}).get("attributes") or {}).get("unit_of_measurement"), key or "", [p for _, p in pts])
    out = {}
    for k, p in half_hours(pts).items():
        v = round(p * f + (addon or 0.0), 2)
        if -500.0 <= v <= 3000.0:
            out[k] = v
    return out


def hub_plan(klucz: str) -> str | None:
    """Energy Hub Poland: encja „current_price_<taryfa>” → taryfa (g11/g12/g12w/g13), gdy umiemy odtworzyć strefy."""
    t = klucz[len("current_price_"):] if klucz.startswith("current_price_") else ""
    return t if t in HUB_PLANS else None


def octopus_rates(reg: dict) -> dict:
    """Encje cen Octopus z rejestru (integracja octopus_energy, klucz „electricity_current_day_rates”):
    {"import": [...], "eksport": [...]}. Eksport poznajemy po stałym unique_id integracji („…_export_current_day_rates”)."""
    out = {"import": [], "eksport": []}
    for eid, r in (reg or {}).items():
        if r.get("platforma") == "octopus_energy" and r.get("klucz") == "electricity_current_day_rates":
            out["eksport" if "_export_current_day_rates" in (r.get("uid") or "") else "import"].append(eid)
    return {k: sorted(v) for k, v in out.items()}


def next_day_entity(reg: dict, current: str) -> str | None:
    """Encja cen na jutro do tej samej taryfy Octopus: ten sam unique_id z „next_day” zamiast „current_day”."""
    uid = ((reg or {}).get(current) or {}).get("uid") or ""
    want = uid.replace("_current_day_rates", "_next_day_rates") if uid else ""
    return next((e for e, r in (reg or {}).items() if want and r.get("platforma") == "octopus_energy" and r.get("uid") == want), None)


def detect(states: dict, reg: dict | None = None, names: dict | None = None, now: datetime | None = None) -> list[dict]:
    """Encje z cenami (bez Octopus – ma własny wybór). → [{encja, nazwa, integracja, znana, rodzaj, teraz, jednostka, sloty, plan?}].
    Najpierw znane integracje z rejestru HA (PROFILES), potem każda inna encja z cenami na przód (rozpoznana po kształcie)."""
    now = now or datetime.now()
    key_now = _slot_key(now.replace(minute=0 if now.minute < 30 else 30, second=0, microsecond=0))
    out = []
    for eid, st in states.items():
        if not eid.startswith(("sensor.", "event.")):
            continue
        r = (reg or {}).get(eid) or {}
        plat = r.get("platforma") or ""
        prof = PROFILES.get(plat)
        if plat == "octopus_energy":
            continue
        attrs = st.get("attributes") or {}
        base = {"encja": eid, "nazwa": attrs.get("friendly_name") or eid, "integracja": (names or {}).get(plat) or (prof or {}).get("nazwa") or plat or None,  # nazwa z HA, nasza tylko zapasowo
                "znana": prof is not None, "jednostka": attrs.get("unit_of_measurement")}
        if plat == "energy_hub_poland" and hub_plan(r.get("klucz") or ""):
            plan = hub_plan(r["klucz"])                  # strefy taryfy G11/G12/G12w/G13 – ceny z „tariff_rates”
            try:
                teraz = round(float(st.get("state")) * factor(attrs.get("unit_of_measurement"), "", [float(st.get("state"))]), 2)
            except (TypeError, ValueError):
                teraz = None
            out.append({**base, "rodzaj": "plan", "plan": plan, "teraz": teraz, "sloty": 0, "wpis": r.get("wpis") or ""})
            continue
        p = prices(st)
        if len(p) < MIN_SLOTS:                      # kształt danych decyduje; przyszłe ceny tylko porządkują listę
            continue
        future = [k for k in p if k >= key_now]
        out.append({**base, "rodzaj": "lista", "teraz": p.get(key_now), "sloty": len(future)})
    # najpierw znane integracje, potem inne integracje, na końcu szablony; dalej po liczbie przyszłych cen
    return sorted(out, key=lambda x: (not x["znana"], x["integracja"] in (None, "template"), -x["sloty"], x["encja"]))


def _hours(txt) -> list[tuple[int, int]]:
    """„6-13,15-22” → [(6, 13), (15, 22)] (format godzin Energy Hub Poland)."""
    out = []
    for part in str(txt or "").split(","):
        a, _, b = part.strip().partition("-")
        try:
            out.append((int(a), int(b)))
        except ValueError:
            continue
    return [(a % 24, b % 24) for a, b in out if 0 <= a <= 24 and 0 <= b <= 24]


def hub_rows(plan: str, settings: dict, rates: dict) -> list[dict] | None:
    """Energy Hub Poland → wiersze taryfy eManagera ({od, do, pensy, dni?, miesiace?}).
    Godziny stref: z ustawień integracji (diagnostyka wpisu). Ceny: „tariff_rates” encji (total_gross, zł/kWh → gr).
    Gdy czegoś brakuje (godziny, cena strefy) → None: nie zgadujemy, użytkownik zobaczy, czego brak."""
    def gr(zone):
        try:
            return round(float((rates.get(zone) or {})["total_gross"]) * 100, 2)
        except (KeyError, TypeError, ValueError):
            return None
    hm = lambda h: f"{h % 24:02d}:00"                       # noqa: E731
    lato, zima = [4, 5, 6, 7, 8, 9], [1, 2, 3, 10, 11, 12]

    def day(peaks: list[tuple[list, float]], cheap: float, months, dni) -> list[dict]:
        """Doba: strefy szczytowe (godziny, cena), reszta = tania. Dzielimy dobę na godziny i łączymy sąsiednie."""
        price = [cheap] * 24
        for ranges, pr in reversed(peaks):                  # pierwszy szczyt ma pierwszeństwo (jak w integracji)
            for a, b in ranges:
                for h in (range(a, b) if a < b else list(range(a, 24)) + list(range(0, b))):
                    price[h] = pr
        rows, start = [], 0
        for h in range(1, 25):
            if h == 24 or price[h] != price[start]:
                rows.append({"od": hm(start), "do": hm(h), "pensy": price[start]})
                start = h
        if len(rows) > 1 and rows[0]["pensy"] == rows[-1]["pensy"]:     # 22–24 i 0–6 → 22–06
            rows[0]["od"] = rows.pop()["od"]
        for r in rows:
            if dni:
                r["dni"] = dni
            if months:
                r["miesiace"] = list(months)
        return rows
    if plan == "g11":
        p = gr("peak")
        return None if p is None else [{"od": "00:00", "do": "00:00", "pensy": p}]
    if plan in ("g12", "g12w"):
        pk, op = gr("peak"), gr("offpeak")
        hs = {"lato": _hours(settings.get("hours_peak_summer") or settings.get("hours_peak")),
              "zima": _hours(settings.get("hours_peak_winter") or settings.get("hours_peak"))}
        if pk is None or op is None or not hs["lato"] or not hs["zima"]:
            return None
        dni = "work" if plan == "g12w" else None
        rows = (day([(hs["zima"], pk)], op, zima, dni) + day([(hs["lato"], pk)], op, lato, dni)) if hs["lato"] != hs["zima"] \
            else day([(hs["lato"], pk)], op, None, dni)
        return rows + ([{"od": "00:00", "do": "00:00", "pensy": op, "dni": "off"}] if plan == "g12w" else [])
    if plan == "g13":
        p1, p2, op = gr("peak_1"), gr("peak_2"), gr("offpeak")
        h = {k: _hours(settings.get(k)) for k in ("hours_peak_1_summer", "hours_peak_2_summer", "hours_peak_1_winter", "hours_peak_2_winter")}
        if None in (p1, p2, op) or not all(h.values()):
            return None
        return (day([(h["hours_peak_1_winter"], p1), (h["hours_peak_2_winter"], p2)], op, zima, "work")
                + day([(h["hours_peak_1_summer"], p1), (h["hours_peak_2_summer"], p2)], op, lato, "work")
                + [{"od": "00:00", "do": "00:00", "pensy": op, "dni": "off"}])
    return None


_PLAN = {"t": -1e9, "key": None, "v": None}
PLAN_TTL = 3600                                   # ustawienia stref czytamy co godzinę (zmieniają się rzadko)


def plan_rows(client, reg: dict, states: dict, eid: str, fresh: bool = False) -> tuple[list[dict] | None, dict | None]:
    """Strefy taryfy z integracji (Energy Hub Poland) → (wiersze, problem). Problem = {pl, en}, gdy nie da się ich odczytać."""
    import time as _t
    r = (reg or {}).get(eid) or {}
    plan = hub_plan(r.get("klucz") or "") if r.get("platforma") == "energy_hub_poland" else None
    if not plan:
        return None, {"pl": "Ta encja nie ma planu stref, który eManager umie odczytać.", "en": "This entity has no zone plan eManager can read."}
    if fresh or _PLAN["key"] != r.get("wpis") or _t.monotonic() - _PLAN["t"] > PLAN_TTL:
        try:
            _PLAN["v"] = client.entry_diagnostics(r.get("wpis") or "")
        except Exception:  # noqa: BLE001 – brak dostępu do diagnostyki: zostają zapisane stawki
            _PLAN["v"] = None
        _PLAN["t"], _PLAN["key"] = _t.monotonic(), r.get("wpis")
    if not _PLAN["v"]:
        return None, {"pl": "Nie udało się odczytać ustawień integracji (diagnostyka).", "en": "Could not read the integration settings (diagnostics)."}
    rates = (((states or {}).get(eid) or {}).get("attributes") or {}).get("tariff_rates") or {}
    rows = hub_rows(plan, hub_settings(_PLAN["v"], plan), rates)
    if not rows:
        return None, {"pl": "W integracji brakuje godzin stref albo cen – uzupełnij je w Energy Hub Poland.",
                      "en": "The integration is missing zone hours or prices – fill them in Energy Hub Poland."}
    return rows, None


def apply_plan(cfg, client, reg: dict, states: dict):
    """Źródło „plan”: strefy i ceny prosto z integracji (co godzinę). Bez danych – zapisane wiersze (z chwili połączenia)."""
    if getattr(cfg, "tariff_source", "custom") != "plan" or not getattr(cfg, "price_entity", None):
        return cfg
    from ..inputs import rate_from_row
    rows, _ = plan_rows(client, reg, states, cfg.price_entity)
    if not rows:
        return cfg
    rates = tuple(rate_from_row(x, lambda v: time(int(v[:2]), int(v[3:5]))) for x in rows)
    return replace(cfg, tariff=Tariff(import_rates=rates, export_pence=cfg.tariff.export_pence,
                                      half_hourly_export=cfg.tariff.half_hourly_export))


def hub_settings(diag: dict | None, plan: str) -> dict:
    """Ustawienia taryfy z diagnostyki wpisu Energy Hub Poland (opcje mają pierwszeństwo przed danymi)."""
    ce = ((diag or {}).get("data") or {}).get("config_entry") or {}
    out = {}
    for part in (ce.get("data") or {}, ce.get("options") or {}):
        out.update(part.get(f"{plan}_settings") or {})
    return out


def apply(cfg, states: dict):
    """Kopia cfg z cenami z encji (źródło = „encja”). Bez danych – taryfa bez zmian (wpisane stawki jako zapas)."""
    if getattr(cfg, "tariff_source", "custom") != "encja" or not getattr(cfg, "price_entity", None):
        return cfg
    imp = prices(states.get(cfg.price_entity), getattr(cfg, "price_addon", 0.0) or 0.0)
    if not imp:
        return cfg
    rates = cfg.tariff.import_rates or (Rate(time(0, 0), time(0, 0), round(sum(imp.values()) / len(imp), 2)),)
    tar = Tariff(import_rates=rates, export_pence=cfg.tariff.export_pence, half_hourly=tuple(sorted(imp.items())),
                 half_hourly_export=cfg.tariff.half_hourly_export)
    return replace(cfg, tariff=tar)


def zapas(tar: Tariff, ceny: dict, now: datetime):
    """Integracja nie podała cen. → (prawdziwe ceny pobrane wcześniej + wpisane stawki, taryfa do planu, czy ta godzina ma pewną cenę).
    Plan nie może stanąć ani zgadywać po cichu: ogłoszone już ceny zostają, dalej liczą się wpisane stawki,
    a gdy ich nie ma – średnia tej samej półgodziny z ostatnich 7 zapisanych dni. Bez niczego → (tar, None, False)."""
    t0 = now.replace(minute=now.minute // 30 * 30, second=0, microsecond=0, tzinfo=None)
    dzis = t0.strftime("%Y-%m-%dT00:00")
    imp = {k: v[0] for k, v in ceny.items() if k >= dzis and v[0] is not None}
    exp = {k: v[1] for k, v in ceny.items() if k >= dzis and v[1] is not None}
    znana = replace(tar, half_hourly=tuple(sorted(imp.items())), half_hourly_export=tuple(sorted(exp.items())))
    pewna = t0.strftime("%Y-%m-%dT%H:%M") in imp
    if tar.import_rates:
        return znana, znana, pewna
    dni = set(sorted({k[:10] for k in ceny if k < dzis})[-7:])
    wz: dict = {}
    for k, v in ceny.items():
        if k[:10] in dni and v[0] is not None:
            wz.setdefault(k[11:16], []).append(v)
    if len(wz) < 48:
        if not imp:
            return tar, None, False
        sr = round(sum(imp.values()) / len(imp), 2)                 # nowy użytkownik: średnia ze znanych cen, jak przy braku cen na jutro
        return znana, replace(znana, import_rates=(Rate(time(0, 0), time(0, 0), sr),)), pewna
    h2 = [f"{i // 2:02d}:{i % 2 * 30:02d}" for i in range(48)]
    st = tuple(Rate(time(int(a[:2]), int(a[3:])), time(int(b[:2]), int(b[3:])), round(sum(v[0] for v in wz[a]) / len(wz[a]), 2))
               for a, b in zip(h2, h2[1:] + h2[:1]))
    return znana, replace(znana, import_rates=st), pewna
