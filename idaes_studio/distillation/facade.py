"""Revision-consistent snapshot reader and managed two-job warm start."""

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING
from math import isfinite

from .contracts import (
    COLUMN,
    NATIVE,
    ColumnInfo,
    ColumnList,
    FugEstimate,
    Profile,
    WarmStartResult,
    condenser_pair,
    feed_sources,
)


if TYPE_CHECKING:
    from ..workspace.schema import Block


class UnknownColumn(ValueError):
    pass


def _declaration(doc, name):
    from .profiles import column_info

    unit = doc.units.get(name)
    if not unit or unit.type_id not in (COLUMN, NATIVE):
        raise UnknownColumn(f"Unknown tray column {name!r}")
    cfg = unit.config
    package_name = cfg.get("property_package", {}).get("$ref")
    package = doc.property_packages.get(package_name)
    bank = package.config.get("$databank") if package else None
    reason = None
    if not bank:
        reason = "A declarative databank package is required"
    elif unit.type_id != COLUMN:
        reason = "Warm starts require a Studio tray distillation column"
    info = column_info(
        name,
        bank["components"] if bank else [],
        cfg["number_of_trays"],
        cfg["feed_tray_location"],
        *condenser_pair(cfg),
        cfg,
        reason,
    )
    return info, package_name, package


@dataclass
class Snapshot:
    rev: int
    state_seq: int
    info: ColumnInfo
    package_name: str
    package: "Block | None"
    values: dict
    status: str
    source: str | None

    def reconstruct(self):
        """Only fixed constructors and validated databank data enter the server."""
        from idaes.core import FlowsheetBlock
        from idaes.models.properties.modular_properties.base.generic_property import (
            GenericParameterBlock,
        )
        from idaes.models_extra.column_models.condenser import (
            CondenserType,
            TemperatureSpec,
        )
        from pyomo.environ import ConcreteModel, Var
        from ..databank.expand import materialize_config
        from .model import StudioTrayColumn

        package = self.package
        if (
            not package
            or set(package.config) != {"$databank"}
            or package.type_id
            != "idaes.models.properties.modular_properties.base.generic_property:GenericParameterBlock"
        ):
            raise ValueError(
                "Only declarative databank FTPx packages support isolated profiles"
            )
        model = ConcreteModel()
        model.fs = fs = FlowsheetBlock(dynamic=False)
        fs.add_component(
            self.package_name,
            GenericParameterBlock(**materialize_config(package.config["$databank"])),
        )
        info = self.info
        fs.add_component(
            info.unit_id,
            StudioTrayColumn(
                property_package=fs.component(self.package_name),
                number_of_trays=info.number_of_trays,
                feed_tray_location=info.feed_tray_location,
                condenser_type=CondenserType[info.condenser_type],
                condenser_temperature_spec=TemperatureSpec[info.temperature_spec],
                has_pressure_change=info.has_pressure_change,
                has_heat_transfer=info.has_heat_transfer,
                has_liquid_side_draw=info.has_liquid_side_draw,
                has_vapor_side_draw=info.has_vapor_side_draw,
            ),
        )
        col = fs.component(info.unit_id)
        for var in model.component_data_objects(Var):
            old = self.values.get(var.name)
            if (
                not old
                or old["index"] != repr(var.index())
                or old["units"] != str(var.get_units())
                or (old["value"] is not None and not isfinite(old["value"]))
                or (old["value"] is None and self.status == "converged")
            ):
                raise ValueError(f"Incomplete column snapshot at {var.name}")
            var.set_value(old["value"], skip_validation=True)
        return col

    def profile(self):
        if self.status == "unsolved":
            return Profile(
                rev=self.rev,
                state_seq=self.state_seq,
                column=self.info,
                status=self.status,
                stages=[],
                summary=None,
                warnings=[],
            )
        from .profiles import extract_profile

        return extract_profile(
            self.reconstruct(),
            rev=self.rev,
            state_seq=self.state_seq,
            status=self.status,
            info=self.info,
        )

    def fug(self, inputs):
        from .fug import estimate

        if not self.info.fug_available:
            raise ValueError(self.info.fug_unavailable_reason)
        col = self.reconstruct()
        if self.source:
            # A declared Feed's outlet references its defined state. Before
            # initialization the destination still contains package defaults.
            for var in col.feed_tray.properties_in_feed[0].define_state_vars().values():
                for v in var.values():
                    path = v.name.replace(
                        f"{col.name}.feed_tray.properties_in_feed",
                        f"fs.{self.source}.properties",
                    )
                    old = self.values.get(path)
                    if (
                        not old
                        or old["index"] != repr(v.index())
                        or old["units"] != str(v.get_units())
                        or old["value"] is None
                    ):
                        raise ValueError(f"Missing upstream feed state {path}")
                    v.set_value(old["value"])
        return FugEstimate.model_validate(estimate(col, inputs))


class DistillationFacade:
    def __init__(self, service):
        self.service = service

    def _check(self, rev, seq):
        from ..server.supervisor import StudioError

        service = self.service
        if (rev, seq) != (service.rev, service.state_seq):
            raise StudioError("REV_CONFLICT", "Column revision or state has changed")
        if service.active_job or service._writer.locked():
            raise StudioError("JOB_RUNNING", "A Studio operation is running")

    async def columns(self):
        s = self.service
        async with s._write():
            return ColumnList(
                rev=s.rev,
                state_seq=s.state_seq,
                columns=[
                    _declaration(s.document, name)[0]
                    for name, unit in s.document.units.items()
                    if unit.type_id in (COLUMN, NATIVE)
                ],
            )

    async def _snapshot(self, name, inputs=None):
        from ..server.supervisor import StudioError

        s = self.service
        async with s._write():
            info, package_name, package = _declaration(s.document, name)
            if inputs and (inputs.expected_rev, inputs.expected_state_seq) != (
                s.rev,
                s.state_seq,
            ):
                raise StudioError(
                    "REV_CONFLICT", "Column revision or state has changed"
                )
            run = s.latest_run
            status = "unsolved" if s.state_seq == 0 else "unverified"
            # Run records describe the input state. Publication advances it once.
            if (
                run
                and run.rev == s.rev
                and run.state_seq + 1 == s.state_seq
                and run.struct_hash == s._status["struct_hash"]
                and run.status not in ("cancelled", "timeout")
            ):
                status = "converged" if run.status == "converged" else "failed"
            source = None
            for path in feed_sources(s.document, name):
                upstream, _, port = path.partition(".")
                if port == "outlet" and s.document.units[upstream].type_id in (
                    "idaes.models.unit_models:Feed",
                    "idaes.models.unit_models.feed:Feed",
                ):
                    source = upstream
                elif inputs and status != "converged":
                    raise ValueError("Solve the upstream feed before estimating")
            values = await s.supervisor.request("export_values")
            return Snapshot(
                s.rev,
                s.state_seq,
                info,
                package_name,
                package.model_copy(deep=True) if package else None,
                values,
                status,
                source,
            )

    async def profile(self, unit_id):
        snap = await self._snapshot(unit_id)
        return await asyncio.to_thread(snap.profile)

    async def fug(self, unit_id, inputs):
        snap = await self._snapshot(unit_id, inputs)
        return await asyncio.to_thread(snap.fug, inputs)

    async def warm_start(self, unit_id, inputs, actor="human"):
        estimate = await self.fug(unit_id, inputs)
        s = self.service
        self._check(estimate.rev, estimate.state_seq)
        init = await s.initialize_flowsheet(
            strategy="legacy",
            targets=[unit_id],
            options={"fug": estimate.model_dump(mode="json")},
            wait=True,
            actor=actor,
        )
        last = init
        profile = None
        solve_id = None
        if init.status == "converged":
            self._check(estimate.rev, estimate.state_seq + 1)
            last = await s.solve_flowsheet(pipeline="direct", wait=True, actor=actor)
            solve_id = last.job_id
            if last.status != "converged" and s.state_seq == estimate.state_seq + 1:
                # Kernel or refresh errors can leave only the initialized state.
                self._check(estimate.rev, estimate.state_seq + 1)
            else:
                self._check(estimate.rev, estimate.state_seq + 2)
                profile = await self.profile(unit_id)
        status = last.status
        message = last.error.message if last.error else None
        if status == "converged" and (profile is None or profile.status != "converged"):
            status = "failed"
            message = "External closure could not be verified"
        return WarmStartResult(
            initialization_job_id=init.job_id,
            solve_job_id=solve_id,
            estimate=estimate,
            status=status,
            profile=profile,
            message=message,
        )
