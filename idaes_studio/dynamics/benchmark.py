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
"""Portable heated liquid tank acceptance case from issue #5."""

from ..workspace.schema import FlowsheetDocument, dump_flowsheet


def benchmark_document() -> FlowsheetDocument:
    inlet = {"flow_vol": 0.001, "temperature": 303.15, "pressure": 101325}
    concentrations = {
        "H2O": 55388,
        "NaOH": 100,
        "EthylAcetate": 100,
        "SodiumAcetate": 10,
        "Ethanol": 10,
    }
    specs = [
        *(
            {"target": f"tank.inlet.{key}[0]", "value": value}
            for key, value in inlet.items()
        ),
        *(
            {"target": f"tank.inlet.conc_mol_comp[0,{j}]", "value": value}
            for j, value in concentrations.items()
        ),
        {"target": "tank.heat_duty[0]", "value": 20861.05938},
    ]
    return FlowsheetDocument(
        name="Heated liquid tank",
        property_packages={
            "props": {
                "type_id": "idaes.models.properties.examples.saponification_thermo:SaponificationParameterBlock"
            }
        },
        units={
            "tank": {
                "type_id": "idaes.models.unit_models:Heater",
                "config": {"property_package": {"$ref": "props"}},
            }
        },
        specs=specs,
        dynamic={
            "t_start": 0,
            "initial_time": 0,
            "t_end": 200,
            "time_units": "s",
            "discretization": {
                "method": "dae.finite_difference",
                "nfe": 100,
                "scheme": "BACKWARD",
            },
            "holdups": [
                {
                    "unit": "tank",
                    "phase": "Liq",
                    "volume": {"value": 0.02, "units": "m**3"},
                }
            ],
            "disturbances": [
                {
                    "type": "step",
                    "target": {"unit": "tank", "variable": "inlet.temperature"},
                    "start": 20,
                    "change": {"value": 2, "units": "K"},
                }
            ],
            "controllers": [
                {
                    "id": "pid",
                    "controller_type": "PID",
                    "cv": {"unit": "tank", "variable": "outlet.temperature"},
                    "mv": {"unit": "tank", "variable": "heat_duty"},
                    "setpoint": {"value": 308.15, "units": "K"},
                    "gain_p": {"value": 10000, "units": "W/K"},
                    "gain_i": {"value": 500, "units": "W/(K*s)"},
                    "gain_d": {"value": 5000, "units": "W*s/K"},
                    "mv_bounds": {"lower": 0, "upper": 50000, "units": "W"},
                    "antiwindup": "BACK_CALCULATION",
                    "gain_b": {"value": 0.2, "units": "s**-1"},
                }
            ],
        },
    )


def template_yaml() -> str:
    return dump_flowsheet(benchmark_document())
