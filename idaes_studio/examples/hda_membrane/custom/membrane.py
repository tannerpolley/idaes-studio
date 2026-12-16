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
"""Well-mixed, isothermal H2 recovery from a vapor purge."""

from pyomo.common.config import ConfigValue
from pyomo.environ import ComponentMap, Constraint, Param, Var, units as u

from idaes.core import UnitModelBlockData, declare_process_block_class, useDefault
from idaes.core.initialization import BlockTriangularizationInitializer
from idaes.core.scaling import CustomScalerBase
from idaes.core.util.config import is_physical_parameter_block
from idaes.core.util.exceptions import ConfigurationError

STUDIO_META = {
    "label": "Hydrogen recovery membrane",
    "category": "Separations",
    "icon": "idaes/models/unit_models/icons/splitter.svg",
    "anchors": {"inlet": "left", "retentate": "right", "permeate": "top"},
    "notice": "Illustrative permeances only. No plant or vendor data.",
}

# Illustrative mol/(m² s Pa), not measured membrane performance.
PERMEANCE = {"hydrogen": 1.5e-7, "methane": 5e-9, "benzene": 2e-9, "toluene": 1e-9}


class H2MembraneScaler(CustomScalerBase):
    """Nominal scales for a small vapor purge."""

    def variable_scaling_routine(self, model, overwrite=False, submodel_scalers=None):
        submodel_scalers = ComponentMap(submodel_scalers or {})
        self.set_component_scaling_factor(model.area, 0.1, overwrite=overwrite)
        for var in model.heat_duty.values():
            self.set_component_scaling_factor(var, 0.01, overwrite=overwrite)
        for block in (model.feed, model.retentate_state, model.permeate_state):
            if block not in submodel_scalers:
                scaler = block.default_scaler()
                scaler.default_scaling_factors["flow_mol_phase"] = 1
                submodel_scalers[block] = scaler
            self.call_submodel_scaler_method(
                block,
                method="variable_scaling_routine",
                submodel_scalers=submodel_scalers,
                overwrite=overwrite,
            )

    def constraint_scaling_routine(self, model, overwrite=False, submodel_scalers=None):
        for block in (model.feed, model.retentate_state, model.permeate_state):
            self.call_submodel_scaler_method(
                block,
                method="constraint_scaling_routine",
                submodel_scalers=submodel_scalers,
                overwrite=overwrite,
            )
        for con in model.component_data_objects(Constraint, descend_into=False):
            self.scale_constraint_by_nominal_value(con, overwrite=overwrite)


@declare_process_block_class("H2Membrane")
class H2MembraneData(UnitModelBlockData):
    """Solution-diffusion stage with a specified low-side pressure."""

    CONFIG = UnitModelBlockData.CONFIG()
    CONFIG.declare(
        "property_package",
        ConfigValue(default=useDefault, domain=is_physical_parameter_block),
    )
    default_scaler = H2MembraneScaler
    default_initializer = BlockTriangularizationInitializer

    def build(self):
        super().build()
        self._get_property_package()
        package = self.config.property_package
        if (
            self.config.dynamic
            or self.config.has_holdup
            or list(package.phase_list) != ["Vap"]
        ):
            raise ConfigurationError(
                "H2Membrane requires steady vapor-only states without holdup."
            )
        time = self.flowsheet().time
        self.feed = package.build_state_block(time, defined_state=True)
        self.retentate_state = package.build_state_block(time, defined_state=False)
        self.permeate_state = package.build_state_block(time, defined_state=False)
        self.add_port("inlet", self.feed)
        self.add_port("retentate", self.retentate_state)
        self.add_port("permeate", self.permeate_state)
        self.area = Var(initialize=10, bounds=(0, None), units=u.m**2)
        self.permeance = Param(
            package.component_list,
            initialize=PERMEANCE,
            units=u.mol / u.s / u.m**2 / u.Pa,
            mutable=True,
        )
        self.heat_duty = Var(time, initialize=0, units=u.W)

        @self.Expression(time, package.component_list)
        def flux(b, t, j):
            r, p = b.retentate_state[t], b.permeate_state[t]
            return b.permeance[j] * (
                r.pressure * r.mole_frac_comp[j] - p.pressure * p.mole_frac_comp[j]
            )

        @self.Constraint(time, package.component_list)
        def transport(b, t, j):
            return (
                b.permeate_state[t].get_material_flow_terms("Vap", j)
                == b.area * b.flux[t, j]
            )

        @self.Constraint(time, package.component_list)
        def material_balance(b, t, j):
            return b.feed[t].get_material_flow_terms("Vap", j) == (
                b.retentate_state[t].get_material_flow_terms("Vap", j)
                + b.permeate_state[t].get_material_flow_terms("Vap", j)
            )

        @self.Constraint(time)
        def energy_balance(b, t):
            return b.feed[t].get_enthalpy_flow_terms("Vap") + b.heat_duty[t] == (
                b.retentate_state[t].get_enthalpy_flow_terms("Vap")
                + b.permeate_state[t].get_enthalpy_flow_terms("Vap")
            )

        @self.Constraint(time)
        def isobaric(b, t):
            return b.feed[t].pressure == b.retentate_state[t].pressure

        @self.Constraint(time, ["permeate", "retentate"])
        def isothermal(b, t, side):
            return b.feed[t].temperature == getattr(b, side + "_state")[t].temperature
