"""Scenario generation, native-case reuse, and complete ordered outcomes."""

from collections import Counter
from copy import deepcopy
import numpy as np

from .contracts import Diagnostic, MonteCarloRun, Sweep, TornadoRun
from .finance import ledger
from .schema import CostingSpec


def assumptions(spec):
    paths = [
        "basis.cepci_target",
        "product.sale_price",
        *(f"utilities.{key}.rate" for key in spec["utilities"]),
        *(
            "finance." + name
            for name in (
                "discount_rate",
                "tax_rate",
                "operating_hours",
                "capacity_factor",
                "working_capital_fraction",
                "fixed_om_fraction",
            )
        ),
    ]
    if spec["finance"]["installation"]["kind"] != "package":
        paths.append("finance.installation.factor")
    result = {}
    for path in paths:
        record = spec
        for key in path.split("."):
            record = record.get(key)
        if record:
            result[path] = record
    return result


def scenarios(req, base):
    if isinstance(req, Sweep):
        return [[v] for v in req.values]
    if isinstance(req, TornadoRun):
        rows = []
        for i, factor in enumerate(req.factors):
            if not factor.low <= base[i] <= factor.high or factor.low >= factor.high:
                raise ValueError("Tornado endpoints must bracket the baseline")
            for v in (factor.low, factor.high):
                rows.append([*base[:i], v, *base[i + 1 :]])
        return rows
    rng = np.random.Generator(np.random.PCG64(req.seed))
    columns = []
    for item in req.inputs:
        d = item.distribution
        if d.kind == "uniform":
            col = rng.uniform(d.low, d.high, req.samples)
        elif d.kind == "triangular":
            col = rng.triangular(d.low, d.mode, d.high, req.samples)
        else:
            col = rng.normal(d.mean, d.std, req.samples)
        columns.append(col)
    return np.column_stack(columns).tolist()


def summarize(req, points):
    if isinstance(req, TornadoRun):
        rows = []
        for i in range(len(req.factors)):
            lo, hi = [points[j]["result"]["value"] for j in (2 * i, 2 * i + 1)]
            rows.append(
                dict(
                    driver_index=i,
                    low_index=2 * i,
                    high_index=2 * i + 1,
                    swing=None if None in (lo, hi) else abs(hi - lo),
                )
            )
        return dict(
            rows=sorted(
                rows, key=lambda row: (row["swing"] is None, -(row["swing"] or 0))
            )
        )
    if isinstance(req, MonteCarloRun):
        values = [p["result"]["value"] for p in points if p["status"] == "ok"]
        if not values:
            return dict(seed=req.seed, stats=None, histogram=[])
        a, b, c = np.percentile(values, [10, 50, 90])
        counts, edges = np.histogram(values, bins=req.bins)
        return dict(
            seed=req.seed,
            stats=dict(p10=a, p50=b, p90=c, mean=np.mean(values), std=np.std(values)),
            histogram=[
                dict(left=edges[i], right=edges[i + 1], count=int(count))
                for i, count in enumerate(counts)
            ],
        )
    return {}


def study(req, base, native, fixed, resolve):
    drivers = (
        [req.driver]
        if isinstance(req, Sweep)
        else [
            x.driver
            for x in (req.factors if isinstance(req, TornadoRun) else req.inputs)
        ]
    )
    if len({(d.kind, d.path) for d in drivers}) != len(drivers):
        raise ValueError("Duplicate drivers")
    spec = base["costing"]
    external = assumptions(spec)
    baseline = []
    dependent = []
    for i, driver in enumerate(drivers):
        path = driver.path
        if driver.kind == "spec" and path in fixed:
            baseline.append(fixed[path])
            dependent.append(i)
        elif driver.kind == "assumption" and path in external:
            baseline.append(external[path]["value"])
            if spec["package"] == "watertap" and path in (
                "finance.operating_hours",
                "finance.capacity_factor",
            ):
                dependent.append(i)
        else:
            raise ValueError(f"Unknown or ineligible driver {path}")
    draws = scenarios(req, baseline)

    def key(values):
        return tuple(values[i] for i in dependent)

    cache = {key(baseline): (native, base["diagnostics"])}
    points = []
    template = base["kpis"][req.metric]
    interrupted = base["status"] != "ok"
    for index, values in enumerate(draws):
        diagnostic = None
        amount = {**template, "value": None, "reason": "Not run"}
        status = "not_run"
        if not interrupted:
            try:
                draft = deepcopy(spec)
                records = assumptions(draft)
                changes = {}
                for d, v in zip(drivers, values):
                    if d.kind == "spec":
                        changes[d.path] = v
                    else:
                        records[d.path].update(value=v, provenance="illustrative")
                CostingSpec.model_validate(draft)
                if key(values) not in cache:
                    cache[key(values)] = resolve(draft, changes)
                data, diagnostics = cache[key(values)]
                if data is None:
                    diagnostic = diagnostics[-1]
                    interrupted = diagnostic["code"] in ("timeout", "cancelled")
                    status = "failed"
                    amount["reason"] = diagnostic["message"]
                else:
                    amount = ledger(draft, data)["kpis"][req.metric]
                    status = "undefined" if amount["value"] is None else "ok"
            except (Exception, KeyboardInterrupt) as exc:
                interrupted = isinstance(exc, (TimeoutError, KeyboardInterrupt))
                code = "INVALID_CASE"
                if interrupted:
                    code = "timeout" if isinstance(exc, TimeoutError) else "cancelled"
                message = str(exc) or type(exc).__name__
                status = "failed"
                amount["reason"] = message
                diagnostic = Diagnostic(
                    stage="scenario", code=code, message=message
                ).model_dump()
        amount["provenance"] = sorted(set(template["provenance"]) | {"illustrative"})
        points.append(
            dict(
                index=index,
                values=values,
                status=status,
                result=amount,
                diagnostic=diagnostic,
            )
        )
    counts = Counter(p["status"] for p in points)
    return dict(
        rev=base["rev"],
        state_seq=base["state_seq"],
        metric=req.metric,
        mode="resolve" if dependent else "algebraic",
        drivers=drivers,
        base_values=baseline,
        base=base,
        counts=dict(
            requested=len(points),
            **{k: counts[k] for k in ("ok", "failed", "undefined", "not_run")},
        ),
        points=points,
        **summarize(req, points),
    )
