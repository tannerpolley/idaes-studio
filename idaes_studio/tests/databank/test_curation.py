"""Independent checks on the packaged data, including a binary VLE calculation."""

import json
import keyword
import re
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

DATA = Path(__file__).resolve().parents[2] / "databank" / "data"
PURE = json.loads((DATA / "compounds.json").read_bytes())
C = PURE["compounds"]
BIPS = json.loads((DATA / "bips.json").read_bytes())


def psat(c, t):
    p = c["psat"]
    return 1e5 * 10 ** (p["A"] - p["B"] / (t + p["C"] - 273.15))


@pytest.mark.unit
def test_catalog():
    assert len(C) >= 300
    assert PURE["version"] == BIPS["version"] == "2026.12.0"
    for table in (PURE, BIPS):
        assert not re.search(r"\bnull\b", json.dumps(table, allow_nan=False))
        for s in table["sources"].values():
            assert len(s["commit"]) == 40 and len(s["sha256"]) == 64
            assert s["path"] and s["license"] and s["title"] and s["repo"]
    assert {
        "hydrogen",
        "methane",
        "carbon_dioxide",
        "nitrogen",
        "oxygen",
        "ammonia",
        "propane",
        "n_butane",
        "isobutane",
    } <= C.keys()
    for key in "water benzene toluene ethanol methanol acetone".split():
        assert {"hf_liq", "sf_liq", "cp_liq", "dens_liq", "psat"} <= C[key].keys()
    families = {
        "water": "Water",
        "hydrogen": "Light gases and inorganics",
        "carbon_dioxide": "Light gases and inorganics",
        "methane": "Alkanes",
        "ethylene": "Alkenes and alkynes",
        "benzene": "Aromatics",
        "toluene": "Aromatics",
        "ethanol": "Alcohols and glycols",
        "acetone": "Aldehydes and ketones",
        "acetic_acid": "Acids and esters",
        "diethyl_ether": "Ethers",
        "acetonitrile": "Nitrogen compounds",
        "chloroform": "Halogenated and refrigerants",
        "dimethyl_sulfide": "Sulfur compounds",
        "methylal": "Other",
    }
    assert {k: C[k]["family"] for k in families} == families
    assert {v["family"] for v in C.values()} == set(families.values())
    assert C["benzene"]["formula"] == "C6H6" and "benzol" in C["benzene"]["aliases"]
    assert C["ethanol"]["mw"]["value"] == pytest.approx(0.04606844)
    assert C["water"]["hf_liq"]["value"] == pytest.approx(-285830, abs=500)


@pytest.mark.unit
def test_properties():
    for ident, c in C.items():
        assert (
            ident.isidentifier()
            and not ident.startswith("_")
            and not keyword.iskeyword(ident)
        )
        assert {"mw", "tc", "pc", "omega", "hf_vap", "sf_vap", "cp_ig"} <= c.keys()
        assert (
            c["mw"]["value"] > 0
            and c["pc"]["value"] > 0
            and -1 < c["omega"]["value"] < 2
        )
        if "tb" in c:
            assert 0 < c["tb"]["value"] < c["tc"]["value"]
        for v in c.values():
            if isinstance(v, dict):
                assert v["source"] in PURE["sources"] or v["source"] == "derived"
        cp = c["cp_ig"]
        assert cp["form"] == "rpp5" and len(cp["a"]) == 5
        t = np.linspace(*cp["t_range"], 1001)
        ratio = np.polyval(cp["a"][::-1], t)
        assert 0.5 <= ratio.min() <= ratio.max() <= 60, ident
        if "psat" in c:
            tb = c["tb"]["value"]
            lo, hi = c["psat"]["t_range"]
            assert lo <= tb <= hi and psat(c, tb) == pytest.approx(101325, rel=0.03)
        if "cp_liq" in c:
            assert c["cp_liq"]["form"] == "perrys_100" and len(c["cp_liq"]["c"]) == 5
        if "dens_liq" in c:
            den = c["dens_liq"]
            assert den["form"] == "perrys_105"
            a, b, d, e = den["c"]
            lo, hi = den["t_range"]
            assert np.all(a / b ** (1 + (1 - np.linspace(lo, hi) / d) ** e) > 0)
            if lo <= 298.15 <= hi:
                assert 0.3 <= a / b ** (1 + (1 - 298.15 / d) ** e) <= 60
        if {"hf_liq", "sf_liq"} & c.keys():
            lo, hi = c["psat"]["t_range"]
            assert lo <= 298.15 <= hi and c["tc"]["value"] > 298.15
            h = c["hvap_298"]["value"]
            assert h > 0
            assert c["hf_liq"]["value"] == pytest.approx(c["hf_vap"]["value"] - h)
            ds = c["sf_liq"]["value"] - c["sf_vap"]["value"]
            assert ds < 0 and ds == pytest.approx(
                8.314462618 * np.log(1e5 / psat(c, 298.15)) - h / 298.15
            )


@pytest.mark.unit
def test_interactions():
    assert BIPS["srk"] == []
    for method in ("peng_robinson", "nrtl", "uniquac"):
        seen = set()
        for row in BIPS[method]:
            i, j = row["pair"]
            assert i < j and i in C and j in C and (i, j) not in seen
            seen.add((i, j))
            assert row["source"] in BIPS["sources"]
            if method == "nrtl":
                assert 0 < row["alpha"] <= 1
        if method != "peng_robinson":
            assert ("ethanol", "water") in seen


@pytest.mark.unit
@pytest.mark.parametrize("method", ["nrtl", "uniquac"])
def test_azeotrope(method):
    # At an interior azeotrope y=x, so each gamma_i Psat_i equals P.
    pair = ["ethanol", "water"]
    row = next(v for v in BIPS[method] if v["pair"] == pair)

    def residual(v):
        T, x1 = v
        x = np.array([x1, 1 - x1])
        ij, ji = [row["a_" + k] + row["b_" + k] / T for k in ("ij", "ji")]
        tau = np.array([[0, ij], [ji, 0]])
        if method == "nrtl":
            G = np.exp(-row["alpha"] * tau)
            mean = x @ (tau * G) / (x @ G)
            gamma = mean + (G * (tau - mean)) @ (x / (x @ G))
        else:
            tau = np.exp(-tau)
            r, q = np.array([[C[k]["uniquac"][p] for k in pair] for p in ("r", "q")])
            phi = r / (x @ r)
            theta = q / (x @ q)
            shape = 5 * (r - q) - (r - 1)
            s = (x * theta) @ tau
            gamma = (
                np.log(phi)
                + 5 * q * np.log(theta / phi)
                + shape
                - phi * (x @ shape)
                + q * (1 - np.log(s) - tau @ (x * theta / s))
            )
        return gamma + np.log([psat(C[k], T) / 101325 for k in pair])

    v = np.array([350.0, 0.8])
    for _ in range(8):
        f = residual(v)
        if np.linalg.norm(f, np.inf) < 1e-11:
            break
        jac = np.column_stack(
            [(residual(v + h) - f) / h.sum() for h in np.diag([1e-4, 1e-6])]
        )
        v -= np.linalg.solve(jac, f)
    print(method, v, residual(v))
    assert np.linalg.norm(residual(v), np.inf) < 1e-9
    assert v[0] == pytest.approx(351.3, abs=1)
    assert v[1] == pytest.approx(0.89, abs=0.04)


@pytest.mark.component
def test_reproduce():
    subprocess.run(
        [
            sys.executable,
            "-m",
            "idaes_studio.databank.curate",
            "--out",
            str(DATA),
            "--check",
        ],
        check=True,
    )
