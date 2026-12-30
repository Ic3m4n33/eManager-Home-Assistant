"""Samodzielny zapis na Power Down: tylko po włączeniu, tylko w Sterowaniu, bez powtórek, z wiadomością, gdy się nie uda."""
from datetime import timedelta

import pytest
from test_octopus_storm import DOWN, H, N, TZ, down, iso, octo  # noqa: F401

from domplan.ha import octopus_dod as OD
from domplan.ha.client import HAClient, HAError
from domplan.ha.store import Store

M = timedelta(minutes=1)


class Ha:
    def __init__(self, zle=False):
        self.got, self.zle = [], zle

    def octopus_join(self, e, code, confirmed=False):
        assert confirmed
        self.got.append((e, code))
        if self.zle:
            raise HAError("event cannot be joined")


def ogloszona(a=N + 7 * H, code="EV1", **k):
    s = down(a, a + H, joined=False)
    s[DOWN]["attributes"]["available_events"][0].update({"code": code, **k})
    return s


def sklep(tryb="sterowanie"):
    s = Store(None)
    s.set_control({**s.control_copy(), "tryb": tryb})
    return s


def dzien(ha, s, st, minut=120, **p):
    said, out = [], []
    for i in range(minut):
        r = OD.zapisz_sie(ha, s, [octo(**{"dolacz": True, **p})], st, TZ, N + i * M, lambda *x: said.append(x))
        out += [r["stan"]] if r else []
    return out, said


def test_joins_once_and_only_when_asked():
    ha, s, st = Ha(), sklep(), ogloszona()
    assert dzien(ha, s, st, dolacz=False) == ([], []) and dzien(ha, s, st, sesje=False) == ([], []) and not ha.got
    assert dzien(ha, sklep("doradca"), st) == ([], []) and not ha.got
    assert dzien(ha, sklep("proba"), st)[0] == ["proba"] and not ha.got
    assert dzien(ha, s, st, minut=10)[0] == ["zapis"] and ha.got == [(DOWN, "EV1")]
    assert dzien(ha, s, down(N + 7 * H, N + 8 * H))[0] == [] and len(ha.got) == 1      # integracja pokazuje, że już bierzemy udział


def test_refused_twice_then_the_user_is_told():
    ha, s = Ha(zle=True), sklep()
    out, said = dzien(ha, s, ogloszona(), minut=300)
    assert len(ha.got) == OD.PROBY and out == ["blad"] * 3 and len(said) == 1 and "Octopus" in said[0][1]


@pytest.mark.parametrize("st", [{}, {DOWN: {"state": "unavailable", "attributes": {}}}, ogloszona(code=None), ogloszona(a=N + 2 * M), ogloszona(a=N - 2 * H), ogloszona(end="?"),
                                {DOWN: {"state": "x", "attributes": {"available_events": "zle"}}}])
def test_missing_or_broken_data_joins_nothing(st):
    ha = Ha()
    assert dzien(ha, sklep(), st, minut=5) == ([], []) and not ha.got


def test_the_client_sends_only_this_one_action():
    c, got = HAClient.__new__(HAClient), []
    c._req = lambda m, p, body=None, **k: got.append((p, body))
    c.octopus_join("event.a_octoplus_power_down_events", "X", confirmed=True)
    c.octopus_join("event.a_octoplus_saving_session_events", "Y", confirmed=True)
    assert [p.rsplit("/", 1)[1] for p, _ in got] == ["join_octoplus_power_down_session_event", "join_octoplus_saving_session_event"] and got[0][1]["event_code"] == "X"
    for bad in (("switch.a", "X"), ("event.a/b", "X"), ("event.a", "")):
        with pytest.raises(HAError):
            c.octopus_join(*bad, confirmed=True)
    with pytest.raises(HAError):
        c.octopus_join("event.a", "X")
