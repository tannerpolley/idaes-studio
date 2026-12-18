"""Closed, solver-independent costing document."""

from keyword import iskeyword
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    model_serializer,
    model_validator,
)
from ..contracts.kernel_msgs import Contract

PackageId = Literal["idaes_sslw", "watertap", "prommis", "custom"]
Provenance = Literal["illustrative", "user_supplied", "library_default"]
Unit = Literal["kWh", "GJ", "m**3", "kg", "mol", "kmol"]
UtilityKind = Literal["electricity", "steam", "cooling_water", "fuel", "feedstock"]
Text = Annotated[str, Field(pattern=r"\S")]
TargetName = Annotated[
    str,
    Field(
        pattern=r"^[A-Za-z][A-Za-z0-9_]*(\[[A-Za-z0-9_., +\-]+\])?(\.[A-Za-z][A-Za-z0-9_]*(\[[A-Za-z0-9_., +\-]+\])?)*$"
    ),
]


def identifier(name):
    if (
        not name.isascii()
        or not name.isidentifier()
        or name.startswith("_")
        or iskeyword(name)
    ):
        raise ValueError(f"Invalid identifier {name!r}")
    return name


Id = Annotated[str, AfterValidator(identifier)]


class Tagged(Contract):
    provenance: Provenance
    source: Text | None = None

    @model_serializer(mode="wrap")
    def serialize_tag(self, handler):
        fields = handler(self)
        if self.source is None:
            fields.pop("source", None)
        return fields

    @model_validator(mode="after")
    def sourced(self):
        if self.provenance != "illustrative" and not self.source:
            raise ValueError("Nonillustrative inputs require a source")
        return self


class Assumption(Tagged):
    value: StrictFloat = Field(ge=0)


class Scope(Tagged):
    isbl: Text
    osbl: Text


class Basis(Contract):
    base_currency: Literal["USD"]
    base_year: StrictInt = Field(ge=1990, le=2023)
    cepci_base: Assumption
    target_year: StrictInt = Field(gt=0)
    cepci_target: Assumption

    @model_validator(mode="after")
    def indices(self):
        if (
            self.target_year == self.base_year
            and self.cepci_target.value != self.cepci_base.value
        ):
            raise ValueError("Same-year indices must agree")
        for index, year in [
            (self.cepci_base, self.base_year),
            (self.cepci_target, self.target_year),
        ]:
            if index.value <= 0 or (not 50 <= index.value <= 1500 and not index.source):
                raise ValueError(
                    "Positive index required, confirm unusual indices with a source"
                )
            if not 1990 <= year <= 2023:
                if index.provenance == "library_default" or (
                    index.source and str(year) not in index.source
                ):
                    raise ValueError(
                        "Unregistered index must identify its year and origin"
                    )
        return self


class Installation(Contract):
    kind: Literal["lang", "tic", "bare_module", "package"]
    factor: Assumption


class Finance(Contract):
    lifetime_years: Assumption
    discount_rate: Assumption
    tax_rate: Assumption
    operating_hours: Assumption | None = None
    capacity_factor: Assumption | None = None
    installation: Installation
    working_capital_fraction: Assumption
    fixed_om_fraction: Assumption
    depreciation_years: Assumption

    @model_serializer(mode="wrap")
    def serialize_time_basis(self, handler):
        fields = handler(self)
        fields.pop(
            "capacity_factor" if self.operating_hours else "operating_hours", None
        )
        return fields

    @model_validator(mode="after")
    def domain(self):
        n, d = self.lifetime_years.value, self.depreciation_years.value
        if not (n.is_integer() and d.is_integer() and 1 <= d <= n):
            raise ValueError("Require integer years with 1 <= depreciation <= lifetime")
        if self.tax_rate.value >= 1 or self.installation.factor.value < 1:
            raise ValueError(
                "Require tax below one and installation factor at least one"
            )
        if bool(self.operating_hours) == bool(self.capacity_factor):
            raise ValueError(
                "Specify exactly one of operating hours and capacity factor"
            )
        if self.operating_hours and not 0 < self.operating_hours.value <= 8760:
            raise ValueError("Operating hours must be in (0,8760]")
        if self.capacity_factor and not 0 < self.capacity_factor.value <= 1:
            raise ValueError("Capacity factor must be in (0,1]")
        return self


class Reference(Contract):
    target: TargetName


class Quantity(Contract):
    value: StrictFloat
    unit: Text


Kwarg = StrictBool | StrictInt | StrictFloat | Id | Reference | Quantity | list[Text]


class Mapping(Tagged):
    method: Id
    kwargs: dict[Id, Kwarg] = {}


class Term(Reference):
    sign: StrictInt = Field(ge=-1, le=1)

    @model_validator(mode="after")
    def nonzero(self):
        if not self.sign:
            raise ValueError("Sign must be +1 or -1")
        return self


class Utility(Contract):
    kind: UtilityKind
    terms: list[Term] = Field(min_length=1)
    unit: Unit
    rate: Assumption


class Product(Tagged, Reference):
    metric: Literal["LCOW", "LCOE", "MPSP"]
    unit: Unit
    sale_price: Assumption | None = None


class CostingSpec(Contract):
    package: PackageId
    scope: Scope
    basis: Basis
    finance: Finance
    units: dict[Id, Mapping] = Field(min_length=1)
    utilities: dict[Id, Utility]
    product: Product

    @model_validator(mode="after")
    def consistent(self):
        install = self.finance.installation
        native = self.package in ("watertap", "prommis")
        if native != (install.kind == "package") or (
            native and install.factor.value != 1
        ):
            raise ValueError(
                "Package-installed costs require exactly one native installation factor"
            )
        caller_inputs = [
            self.scope,
            self.product,
            self.product.sale_price,
            *self.units.values(),
            *(u.rate for u in self.utilities.values()),
            *(v for _, v in self.finance if isinstance(v, Assumption)),
        ]
        if not native:
            caller_inputs.append(install.factor)
        if any(v and v.provenance == "library_default" for v in caller_inputs):
            raise ValueError(
                "Only registered indices and native installation may use library_default"
            )
        if self.product.unit != {"LCOW": "m**3", "LCOE": "kWh"}.get(
            self.product.metric, self.product.unit
        ):
            raise ValueError("Incompatible product unit")
        targets = [
            t.target.removeprefix("fs.")
            for u in self.utilities.values()
            for t in u.terms
        ]
        if len(set(targets)) != len(targets):
            raise ValueError("Duplicate utility charges")
        for price in [
            self.product.sale_price,
            *(u.rate for u in self.utilities.values()),
        ]:
            if (
                price
                and price.provenance != "illustrative"
                and str(self.basis.target_year) not in price.source
            ):
                raise ValueError("Price source must identify the target year")
        return self
