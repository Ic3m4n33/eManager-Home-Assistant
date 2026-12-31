"""Kilka okien ładowania na dobę w falowniku, który ma tylko jedno okno (Solis lokalnie, SolaX).

Taryfy półgodzinowe (Agile, ceny dynamiczne) i z kilkoma tanimi porami (Cosy, G12w, G13) mają więcej niż jedną porę, w której
opłaca się naładować baterię. eManager wpisuje do falownika godziny najbliższego ładowania z planu, a gdy ono minie – godziny
następnego. Gdy plan nic więcej nie ładuje, okno jest puste (00:00–00:00), bo falownik powtarza je co dobę.

Zwykła taryfa z jedną tanią porą działa po staremu: okno stoi na całym tanim oknie i nic go nie rusza (apply.auto).
Kiedy przestawiać okno, żeby nie zużywać pamięci falownika, rozstrzygają te same zasady co u innych marek (zapisy.settle).
Falownik nie zna poziomu docelowego – ładuje do końca okna. Dlatego przy celu poniżej pełnej baterii koniec okna wyznacza
też sam poziom baterii: gdy cel jest osiągnięty, od razu wpisujemy następne okno.
"""
from __future__ import annotations

from datetime import datetime, timedelta

from ..model import BatteryState
from ..planner import DEFAULT_ENTRY_PENALTY, PlannerConfig
from .adapter import in_window
from .data import _num

ROLE = ("ladowanie_start_godzina", "ladowanie_start_minuta", "ladowanie_stop_godzina", "ladowanie_stop_minuta")
MIN_ROZNICA_P = 3.0      # poza tanim oknem ceny różnią się o tyle → może się opłacić ładowanie także tam
KARA_P = 1.0             # dodatkowy koszt rozpoczęcia ładowania w planie (zamiast 8 p): okno i tak jest przestawiane
KARA_CZESTO_P = 0.5      # gdy zapisów nie trzeba oszczędzać: tylko tyle, żeby nie zaczynać ładowania dla ułamka pensa
ZMIANA_P = 3.0           # o tyle lepszy musi być inny wariant planu, żeby go wybrać (przy jednym oknie 10 p)
CEL_LUZ = 5              # po osiągnięciu celu to ładowanie jest skończone; wraca tylko, gdy nowy plan ma cel wyższy o tyle %
PELNA = 98               # od takiego celu nie skracamy okna: bateria i tak się napełni, a do końca okna niech stoi
MAX_MIN = 1410           # najdłuższe okno: 23,5 h (start = koniec znaczy w falowniku „brak okna”)
NAZWA = "solis_okna"


def plan_cfg(czesto: bool = False, **kw) -> PlannerConfig:
    """Zasady planu, gdy ładowanie wolno zaczynać kilka razy na dobę. Jedno miejsce dla planu na żywo, powtórki dni i porównania taryf.
    Pełna moc, bez trzymania baterii między ładowaniami.
    czesto: zapisów nie trzeba oszczędzać (pamiec.czesto) – ładowanie zaczyna się tyle razy, ile razy się to opłaca."""
    if czesto:
        kw["entry_penalty_p"] = {**DEFAULT_ENTRY_PENALTY, BatteryState.NORMAL: 0.0, BatteryState.CHARGE: KARA_CZESTO_P}
        kw.setdefault("extra_entry_penalty", None)
    return PlannerConfig(**{"export_allowed": lambda s: False, "hold_allowed": lambda s: False, "full_power": True,
                            "extra_entry_penalty": lambda s, st: KARA_P if st is BatteryState.CHARGE else 0.0, **kw})


def wiele(ceny: list[tuple], cw: tuple) -> bool:
    """Czy taryfa ma tanie godziny także poza tanim oknem? ceny: [(początek półgodziny, pensy)] na najbliższe dwie doby."""
    if not ceny:
        return False
    w = [p for t, p in ceny if in_window(t.time(), *cw)]
    poza = [p for t, p in ceny if not in_window(t.time(), *cw)]
    if not poza:
        return False
    return max(poza) - min(poza) >= MIN_ROZNICA_P or bool(w) and min(poza) <= max(w) + 0.01 and max(ceny, key=lambda x: x[1])[1] - min(w) >= MIN_ROZNICA_P


def toczy(cfg, control: dict | None, ceny: list[tuple], zyczenie: bool = False, wolno: bool = True) -> bool:
    """Czy eManager sam przestawia okno: Sterowanie albo Próba, Solis/SolaX z czterema polami godzin i taryfa z kilkoma tanimi porami
    albo życzenie użytkownika, którego nie da się spełnić w tanim oknie (zamiary.py: bateria pełna na godzinę, zapas).
    wolno: pamięć falownika na to pozwala (pamiec.wiecej)."""
    from .drivers import can_write, controller
    brand, c = getattr(cfg, "inverter_brand", None), control or {}
    inv = getattr(cfg.entities, "inverter", None) or {}
    return bool(can_write(brand) and controller(brand) is None and c.get("tryb") in ("sterowanie", "proba")
                and (c.get("urzadzenia") or {}).get("falownik") and all(inv.get(r) for r in ROLE) and (zyczenie or wolno and wiele(ceny, cfg.cheap_window)))


def okno(inv: dict, states: dict) -> tuple[int, int] | None:
    """Okno w falowniku teraz → (minuta startu, minuta końca) albo None (brak odczytu)."""
    v = [_num((states.get(inv.get(r) or "") or {}).get("state")) for r in ROLE]
    if any(x is None for x in v):
        return None
    return (int(v[0]) % 24 * 60 + int(v[1])) % 1440, (int(v[2]) % 24 * 60 + int(v[3])) % 1440


def pokrycie(o: tuple[int, int] | None):
    if not o or o[0] == o[1]:
        return lambda m: False
    a, b = o
    return lambda m: a <= m < b if a < b else m >= a or m < b


def bateria_stoi(cfg, snap: dict | None, states: dict, now: datetime) -> bool:
    """Czy falownik trzyma teraz baterię (w oknie ładowania nie oddaje z niej prądu)? Zwykle to całe tanie okno,
    a przy przestawianym oknie – tylko to, co naprawdę jest wpisane w falowniku."""
    if not (snap or {}).get("okna_toczone"):
        return in_window(now.time(), *cfg.cheap_window)
    return pokrycie(okno(getattr(cfg.entities, "inverter", None) or {}, states))(now.hour * 60 + now.minute)


def koniec(cfg, snap: dict | None, states: dict, now: datetime) -> datetime:
    """Kiedy skończy się okno, w którym bateria teraz stoi."""
    m = cfg.cheap_window[1].hour * 60 + cfg.cheap_window[1].minute
    if (snap or {}).get("okna_toczone") and (o := okno(getattr(cfg.entities, "inverter", None) or {}, states)):
        m = o[1]
    k = now.replace(hour=m // 60, minute=m % 60, second=0, microsecond=0)
    return k if k > now else k + timedelta(days=1)


def wstrzymane(cfg, store, snap: dict | None, now: datetime) -> bool:
    """Plan chce przestawiać okno, ale pamięć falownika już na to nie pozwala (limit na dziś albo zmieniony wybór)."""
    from . import pamiec as PA
    s, c = snap or {}, store.control_copy()
    return bool(s.get("okna_toczone") and (PA.pauza(c, now) or not s.get("okna_zyczenie") and not PA.wiecej(cfg, c, PA.zapisane(store, now))))


def do_zwrotu(cfg, store, snap: dict | None, states: dict, now: datetime) -> bool:
    """Okno w falowniku zostało z przestawiania za planem, a eManager już go nie przestawia (wybrano ochronę pamięci, wyczerpał się
    dzienny limit albo zmieniła się taryfa) → trzeba oddać zwykłe tanie godziny, bo falownik powtarza okno co dobę."""
    cw = cfg.cheap_window
    if cw[0] == cw[1] or (snap or {}).get("okna_toczone") and not wstrzymane(cfg, store, snap, now):
        return False
    last = next((w for w in reversed(store.writes_copy()) if w.get("wynik") != "blad" and any(r.get("rola") in (*ROLE, "okno") for r in w.get("zmiany") or [])), None)
    return bool(last and last.get("sterownik") == NAZWA and okno(getattr(cfg.entities, "inverter", None) or {}, states) not in (None, _tanie(cfg)))


def _przed_koncem(store, o: tuple[int, int] | None, now: datetime) -> bool:
    """Czy okno, które eManager ostatnio wpisał, jeszcze się nie odbyło?"""
    last = next((w for w in reversed(store.writes_copy()) if w.get("sterownik") == NAZWA and w.get("okno")), None)
    try:
        t = datetime.fromisoformat(last["czas"]).replace(tzinfo=now.tzinfo) if last and o else None
    except ValueError:
        t = None
    if t is None:
        return False
    k = t.replace(hour=o[1] // 60, minute=o[1] % 60, second=0, microsecond=0)
    return now < (k if k > t else k + timedelta(days=1))


def _tanie(cfg) -> tuple[int, int]:
    a, b = cfg.cheap_window
    return a.hour * 60 + a.minute, b.hour * 60 + b.minute


def nastepne(store, plan: list[dict], now: datetime, soc: float | None) -> tuple[dict | None, bool]:
    """→ (najbliższe okno do wpisania, czy trwające ładowanie właśnie osiągnęło cel)."""
    from .sterowniki import charge_block
    want, done = charge_block(plan, now), getattr(store, "_okno_cel", None)      # (koniec, cel) ładowania, które już osiągnęło cel
    if done and now >= done[0]:
        done = store._okno_cel = None
    if want and want["od"] <= now < want["do"] and soc is not None and want["cel"] < PELNA:
        if soc >= want["cel"] or (done and want["cel"] < done[1] + CEL_LUZ):
            if not done or soc >= want["cel"]:
                store._okno_cel = (want["do"], max(want["cel"], done[1] if done else 0))
            nxt = charge_block(plan, want["do"])
            return (nxt if nxt and nxt["do"] <= now + timedelta(hours=24) else None), True
    if want and want["do"] - want["od"] > timedelta(minutes=MAX_MIN):
        want = {**want, "do": want["od"] + timedelta(minutes=MAX_MIN)}
    return want, False


def zapisy(cfg, states: dict, reg: dict, store, snap: dict, now: datetime, soc: float | None, powrot: bool = False) -> dict:
    """To samo co sterowniki.plan_writes, ale dla jednego okna Solisa: co wpisać teraz. powrot: oddaj zwykłe tanie godziny (do_zwrotu)."""
    from .adapter import ReadOnlyHAAdapter, user_amps
    from .apply import LIMITS, _solax_prepare
    from .sprzedaz import _call
    from .sterowniki import _w
    from .zapisy import keep_start
    inv = getattr(cfg.entities, "inverter", None) or {}
    o = okno(inv, states)
    cov = pokrycie(o)
    m = now.hour * 60 + now.minute
    if powrot:
        from . import pamiec as PA
        a, b = _tanie(cfg)
        od = now.replace(hour=a // 60, minute=a % 60, second=0, microsecond=0)
        want, cel = {"od": od, "do": od + timedelta(minutes=(b - a) % 1440), "cel": 100}, False
        if cov(m) and not pokrycie((a, b))(m) or (snap or {}).get("okna_toczone") and not PA.pauza(store.control_copy(), now) and _przed_koncem(store, o, now):
            # trwające ładowanie niech się skończy, a wpisane przed wyczerpaniem limitu – niech się jeszcze odbędzie. Po pętli nie czekamy
            return {"profil": NAZWA, "zapisy": [], "problem": None, "decyzja": want, "pokrycie": cov, "pilne": False, "przycisk": None}
    else:
        want, cel = nastepne(store, (snap or {}).get("plan") or [], now, soc)
        want = keep_start(want, now, cov)
    out = {"profil": NAZWA, "zapisy": [], "problem": None, "decyzja": want, "pokrycie": cov, "pilne": powrot or cel and cov(m), "przycisk": None}
    mode = str((states.get(inv.get("tryby") or "") or {}).get("state") or "")
    head = _num(mode.split(":")[0].strip())
    if "no timed" in mode.lower() or (head is not None and not int(head) & 2):
        out["problem"] = {"pl": "Tryb pracy falownika ma wyłączone godziny ładowania (Time of Use). Włącz je w falowniku.",
                          "en": "The inverter's working mode has timed charging (Time of Use) switched off. Switch it on in the inverter."}
        return out
    if want:
        do = want["do"]
        cele = (want["od"].hour, want["od"].minute, do.hour, do.minute)
    elif o and o[0] != o[1]:
        cele = (0, 0, 0, 0)
    else:
        return out
    rows = [{"rola": r, "encja": inv[r], "ustaw": v} for r, v in zip(ROLE, cele)]
    a = inv.get("prad_ladowania_tou")
    amp = _num((states.get(a or "") or {}).get("state"))
    if want and amp is not None and amp <= 0:              # 0 A = falownik w ogóle nie ładuje z sieci
        ad = ReadOnlyHAAdapter(inv, cfg.cheap_window, user_amps=user_amps(store.writes_copy(), getattr(store, "prady", None)))
        rows.append({"rola": "prad_ladowania_tou", "encja": a, "ustaw": ad.read(states).back_charge_a})
    rows = [r | {"bylo": (states.get(r["encja"]) or {}).get("state")} for r in rows]
    rows = [r for r in rows if _num(r["bylo"]) is None or abs(_num(r["bylo"]) - r["ustaw"]) >= 0.5]
    btn = _solax_prepare(reg or {}, rows)
    if btn == "":
        out["problem"] = {"pl": "Brak przycisku „Update Charge/Discharge Times”, który wysyła godziny do falownika.",
                          "en": "The “Update Charge/Discharge Times” button, which sends the times to the inverter, is missing."}
        return out
    out["przycisk"] = btn
    for r in rows:
        _, _, pl, en = LIMITS[r["rola"]]
        w = _w(r["rola"], {"id": r["encja"]}, r["bylo"], r["ustaw"], pl, en, _call(r["encja"], r["ustaw"]), "num")
        out["zapisy"].append(w | ({"czytaj": r["sprawdz"]} if r.get("sprawdz") else {}))
    out["okno"] = f"{cele[0]:02d}:{cele[1]:02d}–{cele[2]:02d}:{cele[3]:02d}"
    return out
