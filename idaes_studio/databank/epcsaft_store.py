#################################################################################
# The Institute for the Design of Advanced Energy Systems Integrated Platform
# Framework (IDAES IP) was produced under the DOE Institute for the
# Design of Advanced Energy Systems (IDAES).
#
# Copyright (c) 2018-2026 by the software owners: The Regents of the
# University of California, through Lawrence Berkeley National Laboratory,
# National Technology & Engineering Solutions of Sandia, LLC, Carnegie Mellon
# University, West Virginia University Research Corporation, et al.
# All rights reserved.  Please see the files COPYRIGHT.md and LICENSE.md
# for full copyright and license information.
#################################################################################
"""Detect the ePC-SAFT Engine, find its bundled parameters and check solved states."""

import json
import os
import re
import sys
from dataclasses import dataclass
from functools import cache
from importlib.util import find_spec

from . import store

PURE_PACKETS = ("feos-gross-sadowski-2001/1", "feos-gross-sadowski-2002/1")
PAIR_PACKET = "feos-gross-sadowski-2002-binary/1"
AGREEMENT = 1e-4
_PARAMETERS = "parameters/parameters.json"
_BENZENE = dict(
    packet=PURE_PACKETS[0],
    packet_id="benzene",
    mw=0.0781,
    tc=562.0,
    pc=4.9e6,
    psat=None,
    cp_ig=[3.551],
    t_range=(50.0, 1000.0),
    hf=82880.0,
    sf=269.3,
)


@dataclass(frozen=True)
class Capability:
    installed: bool
    usable: bool
    reason: str | None


def capability():
    """Test what the installation can do. Version numbers do not identify the Engine."""
    if find_spec("epcsaft") is None:
        return Capability(
            False,
            False,
            "Not installed. Install the ePC-SAFT Engine and epcsaft-pse in Studio's Python environment.",
        )
    reason = _defect()
    return Capability(True, reason is None, reason)


@cache
def _defect():
    try:
        from epcsaft import installed_packet_root

        root = installed_packet_root()
        if not all((root / p / _PARAMETERS).is_file() for p in packet_ids()):
            return "The installed Engine has no bundled parameters. Install an Engine build that includes them."
        if find_spec("epcsaft_pse") is None:
            return "The Engine is installed, but epcsaft-pse is missing."
        from .epcsaft_package import epcsaft_configuration

        epcsaft_configuration(
            components={"benzene": _BENZENE},
            kij={},
            phases=["Vap"],
            state="FTPx",
            bounds={"flow_mol": (0, 1, 10)},
        )
        # Records in an unexpected format also make the installation unusable.
        _records()
        sources()
    except KeyboardInterrupt:
        raise
    except BaseException as exc:  # A native panic does not derive from Exception.
        reason = (str(exc).strip() or type(exc).__name__).splitlines()[0]
        return f"The installed ePC-SAFT packages could not be loaded: {reason}"


def packet_ids():
    return (*PURE_PACKETS, PAIR_PACKET)


def _document(packet):
    from epcsaft import installed_packet_root

    text = (installed_packet_root() / packet / _PARAMETERS).read_text(encoding="utf-8")
    return json.loads(text)


@cache
def _records():
    """Map CAS numbers to packet records, and CAS pairs to sourced interactions."""
    pure = {
        c["identifier"]["cas"]: (packet, c["component_id"])
        for packet in PURE_PACKETS
        for c in _document(packet)["components"]
    }
    binary = _document(PAIR_PACKET)
    cas = {c["component_id"]: c["identifier"]["cas"] for c in binary["components"]}
    pairs = {}
    for pair in binary["pairs"]:
        (coefficient,) = pair["coefficients"]
        if coefficient["family"] != "k_ij":
            raise ValueError("Unexpected interaction record in the Engine's parameters")
        key = frozenset(cas[pair["component_id_" + side]] for side in "ab")
        pairs[key] = coefficient["value"]["magnitude"]
    return pure, pairs


def has_parameters(d):
    return capability().usable and d["cas"] in _records()[0]


def get_bip(i, j):
    cas = frozenset(store.compound_data(k)["cas"] for k in (i, j))
    value = _records()[1].get(cas)
    return None if value is None else {"kij": value, "source": PAIR_PACKET}


@cache
def sources():
    """Describe the bundled packets by citation and fingerprint."""
    import tomllib

    from epcsaft import installed_packet_root

    root = installed_packet_root()
    index = json.loads((root.parent / "bundled-packets.json").read_text("utf-8"))
    result = {}
    for packet in packet_ids():
        meta = tomllib.loads((root / packet / "packet.toml").read_text("utf-8"))
        entry = index["packets"][packet]
        result[packet] = dict(
            title=meta["sources"][0]["citation"],
            license=entry["license"],
            url=next(s["url"] for s in meta["sources"] if "url" in s),
            fingerprint=entry["packet_fingerprint"],
        )
    return result


@cache
def engine_identity():
    """Name the installed build without exposing local paths."""
    import epcsaft

    try:
        source, digest = epcsaft.provenance()
    except Exception as exc:
        # Results stay usable. The gap in their identity is stated.
        return f"epcsaft {epcsaft.__version__} (build unknown: {type(exc).__name__})"
    if isinstance(digest, bool):  # An editable checkout reports its commit.
        build = f"commit {source}" + ("" if digest else " with local changes")
    else:
        name = re.split(r"[/\\]", str(source))[-1]
        build = f"{name}, SHA-256 {digest}"
    return f"epcsaft {epcsaft.__version__} ({build})"


def package(spec, bips, bounds):
    """Collect packet names, interactions and thermochemistry, but no EOS parameters."""
    components = {}
    for key in spec.components:
        d = store.compound_data(key)
        packet, packet_id = _records()[0][d["cas"]]
        components[key] = dict(
            packet=packet,
            packet_id=packet_id,
            mw=d["mw"]["value"],
            tc=d["tc"]["value"],
            pc=d["pc"]["value"],
            psat={k: d["psat"][k] for k in "ABC"} if "psat" in d else None,
            cp_ig=d["cp_ig"]["a"],
            t_range=tuple(d["cp_ig"]["t_range"]),
            hf=d["hf_vap"]["value"],
            sf=d["sf_vap"]["value"],
        )
    return dict(
        components=components,
        kij={row.pair: row.cells["kij"].value for row in bips},
        phases=[p for p in ("Liq", "Vap") if p[0] in spec.phases],
        state=spec.state,
        bounds=bounds,
    )


def _databank_specs(document):
    from .contracts import PackageSpec

    for name, block in document.property_packages.items():
        spec = block.config.get("$databank")
        if spec is not None and spec.get("method") == "epc_saft":
            yield name, PackageSpec.model_validate(spec)


def provenance(document):
    """Return the Engine build and the packets used by each ePC-SAFT package."""
    from .validate import validate_package

    result = {}
    for name, spec in _databank_specs(document):
        used = {_records()[0][store.compound_data(k)["cas"]][0] for k in spec.components}
        used.update(
            row.source
            for row in validate_package(spec).bips
            if row.cells["kij"].origin == "databank"
        )
        result[name] = dict(
            engine=engine_identity(),
            sources=[
                dict(id=k, title=v["title"], fingerprint=v["fingerprint"])
                for k, v in sources().items()
                if k in used
            ],
        )
    return result


def property_engines(document):
    return {name: engine_identity() for name, _ in _databank_specs(document)}


def register_library():
    """Let PyNumero find the Engine's functions.

    The solver library reads AMPLFUNC once per process, and a function missing
    then ends the process later. IDAES registers its own libraries on import.
    """
    if not capability().usable:
        return
    from epcsaft.idaes import asl_library
    from pyomo.solvers.amplfunc_merge import amplfunc_merge

    os.environ["AMPLFUNC"] = amplfunc_merge(os.environ, str(asl_library()))


_FAILURE = re.compile(
    r"epcsaft_property:(?:branch_mismatch:requested=(?P<phase>\d):returned=\d"
    r":T=(?P<T>[^:]+):P=(?P<P>[^:\s]+)|OutsideInterval"
    r"|unavailable_derivative[^\n]*thermochemistry interval)"
)


def uses_engine(model):
    # Building an ePC-SAFT package loads this module.
    package = sys.modules.get(f"{__package__}.epcsaft_package")
    return package is not None and package.uses_engine(model)


def evaluation_error(model, derivatives=False):
    """Explain why the Engine cannot evaluate the model at its current values."""
    if not uses_engine(model):
        return None
    from .epcsaft_package import engine_failure

    failure = engine_failure(model, derivatives)
    return failure and _explain(failure)


def _at_heat_capacity_limit(model):
    """Whether a solver stopped with a stream at the end of its valid range."""
    from idaes.models.properties.modular_properties.base.generic_property import (
        GenericStateBlockData,
    )
    from pyomo.environ import Block, value

    for state in model.component_data_objects(Block, active=True):
        if not isinstance(state, GenericStateBlockData) or not _engine_model(state):
            continue
        T = value(state.temperature, exception=False)
        ranges = [
            store.compound_data(j)["cp_ig"]["t_range"]
            for j in state.params.component_list
        ]
        # Ipopt relaxes a bound by 1e-8 of its value, so it can stop on either side.
        if T is not None and any(
            T <= lo * (1 + 1e-6) or T >= hi * (1 - 1e-6) for lo, hi in ranges
        ):
            return True
    return False


def solve_error(log, model=None, raised=""):
    """Explain a solve that stopped on an Engine evaluation.

    An initializer that evaluates a property itself raises the Engine's message.

    Ipopt recovers from failed trial points, and its own conclusion then stands.
    The Engine is the cause if the last step failed, or if the solver stopped at
    the limit that it had tried to cross.
    """
    if _FAILURE.search(raised):
        return _explain(raised)
    last_run = log[log.rfind("This program contains Ipopt") + 1 :]
    failure = None
    for failure in _FAILURE.finditer(last_run):
        pass
    if failure is None:
        return None
    ending = last_run[failure.end() :].partition("EXIT:")[2]
    if ending and "Invalid number" not in ending:
        if (
            failure["phase"] is not None
            or model is None
            or not _at_heat_capacity_limit(model)
        ):
            return None
    return _explain(failure[0])


def _explain(text):
    failure = _FAILURE.search(text)
    if failure is None:
        return f"The ePC-SAFT Engine could not evaluate a stream. {text}"
    if failure["phase"] is None:
        return "A stream temperature left the heat capacity range."
    phase = {"1": "vapor", "2": "liquid"}.get(failure["phase"], "phase")
    return (
        f"The Engine found no distinct {phase} at {float(failure['T']):.2f} K and "
        f"{float(failure['P']):.0f} Pa. Check the stream conditions, and for a component "
        "above its critical temperature."
    )


def _engine_model(state):
    phases = getattr(state.params.config, "phases", None) or {}
    for phase in phases.values():
        options = phase.get("equation_of_state_options") or {}
        if "parent_model" in options:
            return options["parent_model"]


def _discover(mixture, T, P, z):
    """Find the stable phases natively as (kind, amount, composition, density)."""
    from epcsaft import equilibrium as eq

    total = sum(z)
    feed = {j: max(v, 0.0) / total for j, v in zip(mixture.component_ids, z)}
    result = eq.solve_equilibrium(
        mixture, eq.Problem(T=T, P=P, feed=eq.Amounts(feed), phases=eq.Discover())
    )
    if not result.success:
        raise RuntimeError(result.message)
    found = []
    n = len(feed)
    for k, phase in enumerate(result.discovery.declaration.phases):
        x = list(result.mole_fractions[k * n : (k + 1) * n])
        # The declared kind of a fluid with a single density root is arbitrary.
        # The state reports such a root as unspecified.
        kind = "vapor" if phase.kind.name == "Vapor" else "liquid"
        branch = mixture.state(T=T, P=P, x=x, phase=kind).returned_density_branch
        found.append((branch.name, result.amounts[k], x, result.molar_densities[k]))
    return sorted(found, key=lambda item: item[3])


def _check_state(state, mixture):
    from pyomo.environ import value

    T, P = value(state.temperature), value(state.pressure)
    ids = mixture.component_ids
    names = {j: (store.compound_data(j) or {}).get("name", j) for j in ids}
    z = [value(state.mole_frac_comp[j]) for j in ids]
    two_phase = len(state.params.phase_list) == 2
    vapor = value(state.phase_frac["Vap"]) if "Vap" in state.params.phase_list else 0.0
    found = _discover(mixture, T, P, z)
    liquids = sum(kind == "Liquid" for kind, *_ in found)
    if len(found) == 1:
        # A fluid with one density root is neither liquid nor vapor, so either
        # single-phase result matches it.
        reference = {"Liquid": 0.0, "Vapor": 1.0}.get(found[0][0], float(vapor > 0.5))
        text = {"Liquid": "one liquid phase", "Vapor": "one vapor phase"}.get(
            found[0][0], "one phase"
        )
    elif liquids == len(found):
        reference, text = 0.0, f"{liquids} liquid phases"
    else:
        reference, text = found[0][1], "a liquid and a vapor phase"
        if liquids > 1:
            text = f"{liquids} liquid phases and a vapor phase"
    text = f"The Engine finds {text} at {T:.2f} K and {P:.0f} Pa."
    rows = [("Vapor fraction", vapor, reference)]
    if liquids > 1:
        modeled = float("Liq" in state.params.phase_list)
        rows.append(("Liquid phases", modeled, float(liquids)))
    elif two_phase and len(found) == 2 and AGREEMENT < vapor < 1 - AGREEMENT:
        for phase, label, (_, _, x, _) in zip(
            ("Vap", "Liq"), ("Vapor", "Liquid"), found
        ):
            rows.extend(
                (
                    f"{label} mole fraction of {names[j]}",
                    value(state.mole_frac_phase_comp[phase, j]),
                    x[i],
                )
                for i, j in enumerate(ids)
            )
    for quantity, number, expected in rows:
        agrees = abs(number - expected) <= AGREEMENT
        yield dict(
            quantity=quantity,
            value=number,
            reference=expected,
            status="agrees" if agrees else "differs",
            message=None if agrees else text,
        )


def check_states(model):
    """Compare each ePC-SAFT state with a native search for its stable phases."""
    from idaes_studio.recovery.verify import is_solved
    from idaes.models.properties.modular_properties.base.generic_property import (
        GenericStateBlockData,
    )
    from pyomo.environ import Block

    rows = []
    solved = None
    for state in model.component_data_objects(Block, active=True):
        if not isinstance(state, GenericStateBlockData):
            continue
        mixture = _engine_model(state)
        if mixture is None:
            continue
        if solved is None:
            # A state can hold its own equations while the rest of the flowsheet,
            # such as an upstream specification, has moved on.
            solved = is_solved(state.model(), AGREEMENT / 100)
        try:
            if not solved:
                raise RuntimeError("Solve the flowsheet first.")
            checks = list(_check_state(state, mixture))
        except Exception as exc:
            checks = [
                dict(
                    quantity="Vapor fraction",
                    value=None,
                    reference=None,
                    status="undecided",
                    message=str(exc) or type(exc).__name__,
                )
            ]
        rows.extend(
            dict(state=state.name, units="dimensionless", **row) for row in checks
        )
    return rows
