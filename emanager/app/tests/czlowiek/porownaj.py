"""Czy ustawienia sprzed restartu albo aktualizacji zostały: porównuje dwa pliki z kroku „stan”.

Nowe pola wolno dodać, starych nie wolno zmienić ani zgubić."""
import json
import sys

SKIP = {"od_zapisu", "stan", "odczyt", "teraz", "udzial"}      # „udzial”: opis z programu, nie ustawienie


def lost(a, b, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k, v in a.items():
            if k in SKIP:
                continue
            if k in b:
                out += lost(v, b[k], f"{at}/{k}")
            elif v not in (None, "", [], {}):
                out.append(f"{at}/{k}: zniknęło {v!r}")
        return out
    if isinstance(a, list) and isinstance(b, list) and a and all(isinstance(x, dict) and "id" in x for x in a):
        new, out = {x.get("id"): x for x in b}, []
        for v in a:
            out += lost(v, new[v["id"]], f"{at}[{v['id']}]") if v["id"] in new else [f"{at}[{v['id']}]: zniknęło"]
        return out
    return [] if a == b else [f"{at}: {a!r} → {b!r}"]


if __name__ == "__main__":
    r = lost(*(json.load(open(p, encoding="utf-8")) for p in sys.argv[1:3]))
    print("\n".join(r) or "wszystkie ustawienia zostały")
    sys.exit(bool(r))
