"""Rebuild the bundled compound and interaction tables from pinned ChEDL data."""

import argparse
import csv
import hashlib
import json
import keyword
import math
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen

CHEMICALS = "e79047588b30cfabc564c79fb26d760c746877d7"
THERMO = "2bb466e98439c2395a004e7095d07f9b97a5a0f0"
IDAES = "cb3d4bfabd9047f49e742540fd2312ad81759e62"
FILES = {
    "pubchem": "chemicals/Identifiers/chemical identifiers pubchem small.tsv",
    "identifiers": "chemicals/Identifiers/chemical identifiers example user db.tsv",
    "inorganic": "chemicals/Identifiers/Inorganic db.tsv",
    "water_105": "idaes/models/properties/modular_properties/examples/CO2_H2O_Ideal_VLE.py",
    "chemsep": "chemicals/Misc/ChemSep8.32.xml",
    "poling_cp": "chemicals/Heat Capacity/PolingDatabank.tsv",
    "poling_antoine": "chemicals/Vapor Pressure/Antoine Collection Poling.tsv",
    "perry_2_153": "chemicals/Heat Capacity/Perry_Table_2-153_DIPPR_100.tsv",
    "perry_105": "chemicals/Density/Perry Parameters 105.tsv",
    "yaws": "chemicals/Reactions/Yaws Hf S0 (g).tsv",
    **{
        f"chemsep_{m}": f"thermo/Interaction Parameters/ChemSep/{m}.json"
        for m in ("pr", "nrtl", "uniquac")
    },
}


def download(path):
    repo = "CalebBell/" + path.split("/")[0]
    commit = THERMO if repo.endswith("thermo") else CHEMICALS
    if path.startswith("idaes/"):
        repo, commit = "IDAES/idaes-pse", IDAES
    target = Path.home() / ".cache/idaes-studio-databank" / commit / path
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        with urlopen(
            f"https://raw.githubusercontent.com/{repo}/{commit}/{quote(path)}",
            timeout=60,
        ) as response:
            target.write_bytes(response.read())
    data = target.read_bytes()
    return data, dict(
        title=target.stem,
        repo=repo,
        commit=commit,
        path=path,
        url=f"https://github.com/{repo}/blob/{commit}/{quote(path)}",
        sha256=hashlib.sha256(data).hexdigest(),
        license="Artistic-2.0"
        if "ChemSep" in path
        else "BSD-3-Clause"
        if commit == IDAES
        else "MIT",
    )


T = 298.15
R = 8.31446261815324
VERSION = "2026.12.0"
LIQUID = {"psat", "cp_liq", "dens_liq", "hf_liq", "sf_liq"}
ANCHORS = "water benzene toluene ethanol methanol acetone".split()
GASES = "hydrogen methane carbon_dioxide nitrogen oxygen propane n_butane isobutane ammonia".split()


def family(name, formula):
    if name == "Water":
        return "Water"
    elements = set(re.findall("[A-Z][a-z]?", formula))
    if "C" not in elements or formula in ("CO", "CO2", "CHN"):
        return "Light gases and inorganics"
    if elements & {"Cl", "Br", "F", "I"}:
        return "Halogenated and refrigerants"
    if "S" in elements:
        return "Sulfur compounds"
    if "N" in elements:
        return "Nitrogen compounds"
    for pattern, group in [
        ("acid|ate$|anhydride", "Acids and esters"),
        ("ol$|glycol|glycerin", "Alcohols and glycols"),
        ("furfural|aldehyde|one$|anal$", "Aldehydes and ketones"),
        ("anisole|ether|oxide|furan|dioxane", "Ethers"),
        (
            "benz|toluen|xylen|styren|cumene|naphth|phenyl|anthracene|cymene|indane",
            "Aromatics",
        ),
        ("ane$", "Alkanes"),
        ("ene$|yne$|ethylene", "Alkenes and alkynes"),
    ]:
        if re.search(pattern, name.lower()):
            return group
    return "Other"


def slug(name):
    value = re.sub("[^a-z0-9]+", "_", name.lower()).strip("_")
    return (
        value if value.isidentifier() and not keyword.iskeyword(value) else "c_" + value
    )


def fields(node):
    return {child.tag: child.get("value") for child in node if child.get("value")}


def interval(row):
    return [float(row["Tmin"]), float(row["Tmax"])]


def contains(bounds, t):
    return bounds[0] <= t <= bounds[1]


def heat_capacity(node, row):
    from numpy.polynomial import Polynomial

    # Poling TSV coefficients are already normalized by R and unscaled.
    if row.get("Tmin") and row.get("Tmax") and row.get("a0"):
        a = [float(row[f"a{i}"]) for i in range(5)]
        source = "poling_cp"
    else:
        # ChemSep's RPP polynomials are dimensional (J/kmol/K). Equation
        # 4 is cubic, 5 and 100 are quartic. No fitting or extrapolation.
        curve = node.find("RPPHeatCapacityCp")
        if curve is None:
            return
        row = fields(curve)
        if row["eqno"] not in {"4", "5", "100"}:
            return
        a = [float(row[k]) / (1000 * R) for k in "ABCD"]
        a.append(0.0 if row["eqno"] == "4" else float(row["E"]) / (1000 * R))
        source = "chemsep"
    bounds = interval(row)
    cp = Polynomial(a)
    extrema = [
        z.real for z in cp.deriv().roots() if not z.imag and contains(bounds, z.real)
    ]
    if 0 < bounds[0] < bounds[1] and all(0.5 <= cp(t) <= 60 for t in bounds + extrema):
        return dict(form="rpp5", a=a, t_range=bounds, source=source)


def quantity(value, units, source="chemsep", **extra):
    return dict(value=value, units=units, source=source, **extra)


def liquids(c, node, tables, reject):
    cas = c["cas"]
    for source, key, form, cols in [
        ("perry_2_153", "cp_liq", "perrys_100", "ABCDE"),
        ("perry_105", "dens_liq", "perrys_105", ("C1", "C2", "C3", "C4")),
    ]:
        row = tables[source].get(cas)
        if not row:
            continue
        bounds = interval(row)
        coeff = [float(row[k]) for k in cols]
        if key == "dens_liq":
            coeff[0] /= 1000  # mol/m³ to kmol/m³
            a, b, d, e = coeff
            if not (a > 0 and b > 0 and e > 0 and 0 < bounds[0] < bounds[1] <= d) or (
                contains(bounds, T) and not 0.3 <= a / b ** (1 + (1 - T / d) ** e) <= 60
            ):
                reject("invalid liquid density or temperature range")
                continue
        c[key] = dict(form=form, c=coeff, t_range=bounds, source=source)
    if cas == "7732-18-5":
        # Perry's water row is absent from the ChEDL 105 table. Transcribed
        # from the pinned IDAES H2O parameter_data, including its stated range.
        # Preserve the 333.15 K limit for validity warnings above the fit.
        c["dens_liq"] = dict(
            form="perrys_105",
            c=[5.459, 0.30542, 647.13, 0.081],
            t_range=[273.16, 333.15],
            source="water_105",
        )
    row = tables["poling_antoine"].get(cas)
    if not row:
        return
    bounds = interval(row)
    A, B, C = map(float, (row["A"], row["B"], row["C"]))

    def pressure(t):
        return 10 ** (A - B / (t + C))

    tb = c.get("tb", {}).get("value", 0)
    if not contains(bounds, tb) or abs(pressure(tb) / 101325 - 1) > 0.03:
        reject("psat outside Antoine range at Tb or exceeds 3% pressure error")
        return
    c["psat"] = dict(
        form="rpp5_antoine",
        A=A - 5,
        B=B,
        C=C + 273.15,
        t_range=bounds,
        source="poling_antoine",
    )
    hv = node.find("HeatOfVaporization")
    tc = c["tc"]["value"]
    if hv is None or tc <= T or not contains(bounds, T):
        return
    h = fields(hv)
    if h.get("eqno") != "106" or not contains(interval(h), T):
        return
    tr = T / tc
    latent = (
        float(h["A"])
        / 1000
        * (1 - tr) ** sum(float(h[k]) * tr**i for i, k in enumerate("BCDE"))
    )
    ds = R * math.log(1e5 / pressure(T)) - latent / T
    if latent <= 0 or ds >= 0:
        reject("invalid heat or entropy of vaporization")
        return
    c["hvap_298"] = quantity(latent, "J/mol")
    c["hf_liq"] = quantity(
        c["hf_vap"]["value"] - latent,
        "J/mol",
        "derived",
        derivation="hf_vap - hvap_298",
    )
    c["sf_liq"] = quantity(
        c["sf_vap"]["value"] + ds,
        "J/mol/K",
        "derived",
        derivation="sf_vap + R ln(1e5 Pa / Psat(298.15 K)) - hvap_298/298.15",
    )


def compounds(raw):
    tables = {}
    ids = {}
    for key, data in raw.items():
        if key in ("pubchem", "identifiers", "inorganic"):
            for row in csv.reader(
                data.decode().splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE
            ):
                ids[row[1]] = row
        elif FILES[key].endswith(".tsv"):
            tables[key] = {
                r["CAS"]: r
                for r in csv.DictReader(data.decode().splitlines(), delimiter="\t")
            }
    result = {}
    excluded = []
    for node in ET.fromstring(raw["chemsep"]):
        d = fields(node)
        name, cas = d["CompoundID"], d["CAS"]

        def reject(reason):
            excluded.append(dict(name=name, cas=cas, reason=reason))

        row = ids.get(cas)
        formula = row[2] if row else d["StructureFormula"]
        aliases = (
            sorted(
                {s for s in row[7:13] if s and s.lower() != name.lower() and s != cas}
            )
            if row
            else []
        )
        c = dict(
            name=name,
            cas=cas,
            formula=formula,
            aliases=aliases,
            family=family(name, formula),
        )
        for key, tag, units, scale in [
            ("mw", "MolecularWeight", "kg/mol", 1000),
            ("tc", "CriticalTemperature", "K", 1),
            ("pc", "CriticalPressure", "Pa", 1),
            ("omega", "AcentricityFactor", "dimensionless", 1),
            ("tb", "NormalBoilingPointTemperature", "K", 1),
            ("hf_vap", "HeatOfFormation", "J/mol", 1000),
            ("sf_vap", "AbsEntropy", "J/mol/K", 1000),
        ]:
            if tag in d:
                c[key] = quantity(float(d[tag]) / scale, units)
            elif key in ("hf_vap", "sf_vap"):
                val = (
                    tables["yaws"].get(cas, {}).get("Hfg" if key == "hf_vap" else "S0g")
                )
                if val:
                    c[key] = quantity(float(val), units, "yaws")
        cp = heat_capacity(node, tables["poling_cp"].get(cas, {}))
        if cp:
            c["cp_ig"] = cp
        missing = {"mw", "tc", "pc", "omega", "hf_vap", "sf_vap", "cp_ig"} - c.keys()
        if missing:
            reject("missing or out of range: " + ", ".join(sorted(missing)))
            continue
        if not (
            c["mw"]["value"] > 0
            and c["tc"]["value"] > 0
            and c["pc"]["value"] > 0
            and -1 < c["omega"]["value"] < 2
        ):
            reject("invalid molecular weight, critical constants or acentric factor")
            continue
        if "tb" in c and not 0 < c["tb"]["value"] < c["tc"]["value"]:
            reject("invalid normal boiling point")
            del c["tb"]
        if float(d.get("UniquacR", 0)) > 0 and float(d.get("UniquacQ", 0)) > 0:
            c["uniquac"] = dict(
                r=float(d["UniquacR"]), q=float(d["UniquacQ"]), source="chemsep"
            )
        liquids(c, node, tables, reject)
        ident = slug(name)
        if ident in result:
            ident += "_" + slug(formula)
        if ident in result:
            raise ValueError(ident)
        result[ident] = c
    return result, excluded


def interactions(raw, records, excluded):
    ids = {v["cas"]: k for k, v in records.items()}
    out = {"srk": []}
    for model in ("pr", "nrtl", "uniquac"):
        source = "chemsep_" + model
        data = json.loads(raw[source])["data"]
        pairs = {}
        for key, row in data.items():
            i, j = key.split()
            if i not in ids or j not in ids:
                continue
            pair = tuple(sorted((ids[i], ids[j])))
            entry = dict(pair=list(pair), source=source)
            if model == "pr":
                entry["kij"] = row["kij"]
            else:
                if ids[i] >= ids[j]:
                    continue
                reverse = data[f"{j} {i}"]
                # thermo stores NRTL energy/R, but UNIQUAC -energy/R
                # for exp(b/T). IDAES Studio uses exp(-b/T).
                sign = 1 if model == "nrtl" else -1
                entry.update(
                    a_ij=0.0,
                    a_ji=0.0,
                    b_ij=sign * row["bij"],
                    b_ji=sign * reverse["bij"],
                )
                if model == "nrtl":
                    alpha = row["alphaij"]
                    if not 0 < alpha <= 1:
                        excluded.append(
                            dict(
                                name=row["name"],
                                cas=f"{i} / {j}",
                                reason=f"NRTL alpha {alpha} outside (0, 1]",
                            )
                        )
                        continue
                    entry["alpha"] = alpha
            if pair in pairs or pair[0] == pair[1]:
                raise ValueError(f"invalid {model} pair {pair}")
            pairs[pair] = entry
        if model != "pr" and ("ethanol", "water") not in pairs:
            raise ValueError(f"missing ethanol-water in {model}")
        out["peng_robinson" if model == "pr" else model] = [
            pairs[k] for k in sorted(pairs)
        ]
    return out


def generate():
    raw, sources = {}, {}
    for key, path in FILES.items():
        raw[key], sources[key] = download(path)
    records, excluded = compounds(raw)
    if (
        len(records) < 300
        or not set(GASES) <= records.keys()
        or any(not LIQUID <= records.get(k, {}).keys() for k in ANCHORS)
    ):
        raise ValueError("compound count or anchor check failed")
    bips = interactions(raw, records, excluded)
    pure = {k: v for k, v in sources.items() if not k.startswith("chemsep_")}
    binary = {k: v for k, v in sources.items() if k.startswith("chemsep_")}
    return {
        "compounds.json": dict(
            version=VERSION,
            generated_by="idaes_studio.databank.curate",
            sources=pure,
            compounds=records,
            excluded=excluded,
        ),
        "bips.json": dict(version=VERSION, sources=binary, **bips),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    for name, table in generate().items():
        path = args.out / name
        data = (
            json.dumps(table, sort_keys=True, indent=2, allow_nan=False) + "\n"
        ).encode()
        if args.check:
            if not path.exists() or data != path.read_bytes():
                parser.error(f"{path} differs from regenerated data")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)


if __name__ == "__main__":
    main()
