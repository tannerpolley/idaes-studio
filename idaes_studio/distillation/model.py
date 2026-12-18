"""Rigorous IDAES tray column with liquid-product specifications."""

from pyomo.common.config import ConfigValue
from pyomo.environ import Constraint
from pyomo.network import Port
from idaes.core import declare_process_block_class
from idaes.models_extra.column_models.tray_column import TrayColumnData

from .initialization import initialize_column


@declare_process_block_class("StudioTrayColumn")
class StudioTrayColumnData(TrayColumnData):
    CONFIG = TrayColumnData.CONFIG()
    CONFIG.declare("product_specs", ConfigValue(default=[]))

    def build(self):
        super().build()
        self.distillate = Port(extends=self.condenser.distillate)
        self.bottoms = Port(extends=self.reboiler.bottoms)
        if hasattr(self.condenser, "vapor_outlet"):
            self.vapor_outlet = Port(extends=self.condenser.vapor_outlet)
        package = self.config.property_package
        if (
            set(package.phase_list) != {"Liq", "Vap"}
            or set(self.feed.vars)
            != {"flow_mol", "mole_frac_comp", "temperature", "pressure"}
            or any(
                (p, i) not in package.get_phase_component_set()
                for p in package.phase_list
                for i in package.component_list
            )
        ):
            raise ValueError("Expected two-phase molar FTPx components in both phases")
        ratios = self.operating_ratios()
        for ratio in ratios.values():
            ratio.setlb(0)

        def equation(col, ratio):
            spec = next(s for s in col.config.product_specs if s["replaces"] == ratio)
            product = getattr(col, spec["product"])
            i = spec["component"]
            x = product.mole_frac_comp[0, i]
            if spec["kind"] == "purity":
                return x == spec["value"]
            return (
                product.flow_mol[0] * x
                == spec["value"] * col.feed.flow_mol[0] * col.feed.mole_frac_comp[0, i]
            )

        self.product_equations = Constraint(
            [s["replaces"] for s in self.config.product_specs], rule=equation
        )

    def operating_ratios(self):
        return dict(
            reflux_ratio=self.condenser.reflux_ratio,
            boilup_ratio=self.reboiler.boilup_ratio,
        )

    def initialize(self, *, fug=None, solver=None, optarg=None, outlvl=0, **kwargs):
        return initialize_column(self, fug, solver, optarg, outlvl)
