"""Command line demo.

    python -m domplan.cli --scenario spring              # Polish (default)
    python -m domplan.cli --scenario summer --lang en    # English
    python -m domplan.cli --scenario winter --ideal      # old idealised simulation
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta

from .advisor import tips
from .devices.solis import SOLIS_RHI_3K
from .forecast import ForecastManager, backend_name
from .history import SEASONS, HistoryGenerator
from .i18n import DEFAULT_LANG, LANGS, name, reason_text, t
from .inputs import OWNER_TARIFF
from .model import HotWaterSpec
from .simulate import run_real

START = datetime(2026, 12, 6)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="domplan prototype")
    ap.add_argument("--scenario", choices=sorted(SEASONS), default="spring")
    ap.add_argument("--lang", choices=LANGS, default=DEFAULT_LANG, help="pl | en")
    ap.add_argument("--days", type=int, default=2, help="days to simulate (day 1 is warm-up)")
    ap.add_argument("--forecast", choices=["ml", "average", "perfect"], default="ml")
    ap.add_argument("--risk", choices=["cautious", "balanced", "bold"], default="balanced")
    ap.add_argument("--oil-price", type=float, default=1.0, help="oil price £/L")
    ap.add_argument("--oil-level", type=float, default=693.0, help="litres in the tank now")
    ap.add_argument("--history-days", type=int, default=60)
    ap.add_argument("--hourly", action="store_true")
    a = ap.parse_args(argv)
    L = a.lang

    hw = HotWaterSpec(oil_price_per_litre=a.oil_price)
    t_mean, clear_kwh, *_rest, load_kwh, _cloud = SEASONS[a.scenario]
    print(f"\n{SOLIS_RHI_3K.brand} {SOLIS_RHI_3K.model} | simulated home | "
          + t("cli.header", L, sc=a.scenario, pv=clear_kwh, load=load_kwh))
    print(t("cli.tariff", L, oil=hw.oil_pence_per_kwh_heat))

    # one forecaster, shared by all strategies so they see identical forecasts
    recs, oil = HistoryGenerator(a.scenario).generate(START - timedelta(days=a.history_days),
                                                      a.history_days + a.days + 3)
    fm = ForecastManager(a.forecast).train(recs[:a.history_days * 48], oil[:a.history_days])
    print("\n" + t("cli.forecasts", L, engine=backend_name()))
    for key, what in (("load", "fc.load"), ("solar", "fc.solar"), ("oil", "fc.oil")):
        acc = fm.accuracy[key]
        print("  " + t("cli.fc_line", L, what=t(what, L), method=name(acc.name, L),
                       mae=acc.mae, unit=t("unit." + acc.unit, L), imp=acc.improvement_pct))

    runs = {}
    for strat in ("baseline", "planner", "brain"):
        days, _ = run_real(a.scenario, a.days, strat, a.forecast, a.history_days, hw=hw,
                           risk=a.risk, oil_litres=a.oil_level, fm=fm)
        runs[strat] = days[-1]
    base, pl, br = runs["baseline"], runs["planner"], runs["brain"]

    if br.oil_days_left is not None:
        print("  " + t("cli.oil_days", L, litres=a.oil_level, days=br.oil_days_left,
                       date=br.oil_empty.strftime("%d.%m.%Y")))

    d = br.decision
    if d:
        print("\n" + t("cli.brain", L))
        head = [name(s.key, L) for s in d.scenarios]
        print(f"  {'':46s}" + "".join(f"{h:>15s}" for h in head) + f"{t('cli.score', L):>9s}")
        for e in d.evaluations:
            mark = "►" if e.key == d.chosen.key else " "
            print(f" {mark}{name(e.key, L):46s}" + "".join(f"{e.costs[s.key]:15.0f}" for s in d.scenarios)
                  + f"{e.score:9.0f}")
        print("\n" + t("cli.why", L))
        for key, vals in d.reasons:
            print("  • " + reason_text(key, vals, L))

    if a.hourly:
        print("\n" + t("cli.hourly", L))
        for r in br.rows:
            print(f" {r.hour:02d}   {name(r.state, L):12s} {r.soc_pct:5.0f}  {r.pv:5.2f} {r.load:5.2f}  "
                  f"{r.imp:5.2f}  {r.exp:5.2f}  {r.curtailed:5.2f}")

    print("\n" + t("cli.compare", L))
    cols = (t("cli.col_now", L), t("cli.col_plan", L), t("cli.col_brain", L))
    print(f"{'':26s}" + "".join(f"{c:>19s}" for c in cols))
    for key, f in [
        ("cli.row_elec", lambda r: r.electricity_p),
        ("cli.row_hw", lambda r: r.hot_water_p),
        ("cli.row_total", lambda r: r.total_p),
        ("cli.row_import", lambda r: r.import_kwh),
        ("cli.row_export", lambda r: r.export_kwh),
        ("cli.row_wasted", lambda r: r.curtailed_kwh),
        ("cli.row_writes", lambda r: sum(r.register_writes.values())),
    ]:
        line = f"{t(key, L):26s}" + "".join(f"{f(r):19.1f}" for r in (base, pl, br))
        print(line.replace(".", ",") if L == "pl" else line)

    if br.register_writes:
        print("\n" + t("cli.writes", L))
        for addr, n in sorted(br.register_writes.items()):
            print(f"  {addr} {t('reg.' + SOLIS_RHI_3K.registers[addr].name, L):30s} {n}")

    print("\n" + t("cli.tips", L))
    for tip in tips(base, br, OWNER_TARIFF, hw, L):
        print("  • " + tip)
    print()


if __name__ == "__main__":
    main()
