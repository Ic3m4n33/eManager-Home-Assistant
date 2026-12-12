"""Advice mode: plain-language tips with an estimated saving (Polish / English)."""
from __future__ import annotations

from .i18n import t
from .inputs import Tariff
from .model import HotWaterSpec
from .simulate import DayResult


def tips(base: DayResult, opt: DayResult, tariff: Tariff, hw: HotWaterSpec,
         lang: str = "pl") -> list[str]:
    out: list[str] = []
    saving = base.total_p - opt.total_p
    if saving > 1:
        out.append(t("tip.saving", lang, p=saving, m=saving * 30 / 100))
    else:
        out.append(t("tip.no_saving", lang))
    if base.import_kwh - opt.import_kwh > 1:
        out.append(t("tip.less_charge", lang, kwh=base.import_kwh - opt.import_kwh))
    if base.curtailed_kwh > 0.3:
        out.append(t("tip.wasted", lang, a=base.curtailed_kwh, b=opt.curtailed_kwh))

    oil_p = hw.oil_pence_per_kwh_heat
    cheapest = min(r.pence for r in tariff.import_rates)
    key = "tip.no_grid_water" if cheapest > oil_p else "tip.grid_water_ok"
    out.append(t(key, lang, r=cheapest, o=oil_p))
    solar = opt.heat.get("solar", 0)
    if solar > 0.5:
        out.append(t("tip.solar_water", lang, kwh=solar, e=tariff.export_pence))

    w = sum(opt.register_writes.values())
    ok = t("tip.writes_none", lang) if w == 0 else t("tip.writes_ok", lang)
    out.append(t("tip.writes", lang, n=w, ok=ok))
    return out
