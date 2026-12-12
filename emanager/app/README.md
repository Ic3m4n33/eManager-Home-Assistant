# domplan – the planning engine behind eManager

Local-first planner for a home battery, solar, hot water (myenergi Eddi) and heating oil.
It powers the eManager Home Assistant add-on (folder `emanager/`).

- `planner.py` – exact dynamic-programming optimiser over battery levels in 30-minute slots
  (inverter AC limit and clipping, charge/discharge efficiency, optional battery wear cost)
- `brain.py` – decides between candidate plans across many realistic futures (CVaR "bad day")
- `forecast.py`, `learning.py` – usage model and forecast corrections learned from your own data
- `ha/` – the Home Assistant side: devices, live loop, web UI, reports, control

Command-line demo on simulated data (no real hardware is touched):

```
python -m domplan.cli --scenario winter --lang en
```

Requires Python 3.11+, numpy and scikit-learn.
