"""Constant target-dollar annual ledger, also embedded verbatim in exports."""

import math
from scipy.optimize import brentq


def hours(spec):
    f = spec["finance"]
    return (
        f["operating_hours"]["value"]
        if f.get("operating_hours")
        else 8760 * f["capacity_factor"]["value"]
    )


def discounted(cash, rate):
    return math.fsum(c * math.exp(-t * math.log1p(rate)) for t, c in enumerate(cash))


def irr(cash):
    # Remove zero end years before balancing near -1 to avoid a spurious zero.
    while cash and cash[-1] == 0:
        cash = cash[:-1]
    signs = [v > 0 for v in cash if v]
    changes = sum(a != b for a, b in zip(signs, signs[1:]))
    if changes != 1:
        return None, "Multiple sign changes" if changes else "No sign change"

    def balance(rate):
        # Multiply by the terminal discount denominator for negative rates.
        if rate < 0:
            return math.fsum(c * (1 + rate) ** i for i, c in enumerate(reversed(cash)))
        return discounted(cash, rate)

    lo, hi = math.nextafter(-1.0, 0.0), 1.0
    left = balance(lo)
    while math.isfinite(hi):
        if (left <= 0 <= balance(hi)) or (left >= 0 >= balance(hi)):
            try:
                root = brentq(balance, lo, hi, xtol=1e-15)
            except (ValueError, RuntimeError):
                break
            if abs(balance(root)) <= 1e-10 * sum(map(abs, cash)):
                return root, None
            break
        hi *= 2
    return None, "No verified finite root"


def cash_model(k, w, o, q, f, price, metric):
    n, d = int(f["lifetime_years"]["value"]), int(f["depreciation_years"]["value"])
    r, tax = f["discount_rate"]["value"], f["tax_rate"]["value"]
    crf = r / -math.expm1(-n * math.log1p(r)) if r else 1 / n

    def flows(p):
        margin = p * q - o
        return [-k - w] + [
            margin
            - tax * max(0, margin - (k / d if t <= d else 0))
            + (w if t == n else 0)
            for t in range(1, n + 1)
        ]

    level = (crf * k + o) / q
    if metric == "MPSP":

        def npv(p):
            return discounted(flows(p), r)

        hi = max(level, 1.0)
        while npv(hi) < 0:
            hi *= 2
            if not math.isfinite(hi):
                raise ValueError("No finite selling price")
        level = brentq(npv, 0, hi, xtol=1e-15)
        if abs(npv(level)) > 1e-9 * max(1, k + w, n * o):
            raise ValueError("Unverified selling price balance")
    if price is None:
        return crf * k, level, [], None, None, "Missing sale price"
    cash = flows(price)
    rate, reason = irr(cash)
    return crf * k, level, cash, discounted(cash, r), rate, reason


def provenance(data):
    if not isinstance(data, dict):
        return set()
    return ({data["provenance"]} if "provenance" in data else set()).union(
        *(provenance(v) for v in data.values() if isinstance(v, dict))
    )


def ledger(spec, native, *, failure=None):
    """Native capital and annual package expenses enter in base-year USD."""
    b, f, product = spec["basis"], spec["finance"], spec["product"]
    base, money = "USD_" + str(b["base_year"]), "USD_" + str(b["target_year"])
    unit = product["unit"]
    common = {"library_default", spec["scope"]["provenance"]}
    installed_tags = (
        common
        | provenance(b)
        | provenance(spec["units"])
        | provenance(f["installation"])
    )
    time_tags = provenance(f.get("operating_hours") or f.get("capacity_factor"))
    quantity_tags = common | time_tags | {product["provenance"]}
    fixed_tags = installed_tags | provenance(f["fixed_om_fraction"])
    working_tags = installed_tags | provenance(f["working_capital_fraction"])
    annual_tags = (
        installed_tags
        | provenance(f["discount_rate"])
        | provenance(f["lifetime_years"])
    )
    package_tags = installed_tags | time_tags
    warnings = list(native.get("warnings", []))
    if any(not 50 <= b[x]["value"] <= 1500 for x in ("cepci_base", "cepci_target")):
        warnings.append("Unusual index outside 50–1500. Check the source.")
    escalation = b["cepci_target"]["value"] / b["cepci_base"]["value"]
    if native.get("expenses") and escalation != 1:
        warnings.append(
            "Illustrative CEPCI escalation proxy applied to native operating costs."
        )
        package_tags.add("illustrative")
    operating_tags = fixed_tags | provenance(spec["utilities"])
    if spec["utilities"]:
        operating_tags |= time_tags
    if native.get("expenses"):
        operating_tags |= package_tags
    level_tags = operating_tags | quantity_tags | annual_tags
    cash_tags = (
        working_tags
        | operating_tags
        | quantity_tags
        | provenance(f["tax_rate"])
        | provenance(f["depreciation_years"])
        | provenance(f["lifetime_years"])
    )
    if product["metric"] == "MPSP":
        level_tags |= cash_tags
    cash_tags |= provenance(product.get("sale_price"))

    def amount(value, units, tags, reason=None):
        if value is not None and not math.isfinite(value):
            raise ValueError("Nonfinite ledger value")
        return dict(
            value=value,
            units=units,
            provenance=sorted(tags),
            reason=reason if value is None else None,
        )

    equipment, expenses, flows = [], [], []
    k, w, o, q, annual, level, npv, rate = (None,) * 8
    reason = failure
    if not failure:
        h = hours(spec)
        q = h * native["product"]
        if q <= 0:
            raise ValueError("Production must be positive")
        k = o = 0.0
        for row in native["equipment"]:
            value = row["value"] * escalation
            bought = row["basis"] == "purchased"
            installed = (
                value * f["installation"]["factor"]["value"] if bought else value
            )
            k += installed
            mapping = spec["units"].get(row["unit_id"], spec["units"])
            native_tags = common | provenance(mapping) | provenance(b["cepci_base"])
            purchased_tags = native_tags | provenance(b["cepci_target"])
            equipment.append(
                dict(
                    unit_id=row["unit_id"],
                    label=row["label"],
                    method=row["method"],
                    basis=row["basis"],
                    native=amount(row["value"], base, native_tags),
                    purchased=amount(
                        value if bought else None,
                        money,
                        purchased_tags,
                        "Package does not report purchased cost",
                    ),
                    installed=amount(
                        installed if row["basis"] != "bare_erected" else None,
                        money,
                        purchased_tags | provenance(f["installation"]),
                        "Installation reported at plant level",
                    ),
                )
            )

        def expense(key, label, kind, cost, tags, quantity=None, units=""):
            expenses.append(
                dict(
                    id=key,
                    label=label,
                    kind=kind,
                    annual_quantity=amount(
                        quantity, units, tags, "No physical quantity"
                    ),
                    annual_cost=amount(cost, money + "/year", tags),
                )
            )

        for key, item in spec["utilities"].items():
            quantity = h * native["rates"][key]
            cost = quantity * item["rate"]["value"]
            expense(
                key,
                key.replace("_", " ").title(),
                item["kind"],
                cost,
                common | time_tags | provenance(item),
                quantity,
                item["unit"] + "/year",
            )
            o += cost
        for item in native.get("expenses", []):
            cost = item["value"] * escalation
            expense(item["id"], item["label"], item["kind"], cost, package_tags)
            o += cost
        fixed = f["fixed_om_fraction"]["value"] * k
        expense(
            "fixed_om",
            "Fixed operations and maintenance",
            "fixed_om",
            fixed,
            fixed_tags,
        )
        o += fixed
        w = f["working_capital_fraction"]["value"] * k
        price = product.get("sale_price")
        annual, level, cash, npv, rate, reason = cash_model(
            k, w, o, q, f, price["value"] if price else None, product["metric"]
        )
        flows = [
            dict(year=t, cash=amount(c, money, cash_tags)) for t, c in enumerate(cash)
        ]
    elif native.get("product") is not None:
        q = hours(spec) * native["product"]
    return dict(
        status="failed" if failure else "ok",
        warnings=warnings,
        kpis=dict(
            total_capex=amount(k, money, installed_tags, failure),
            annual_opex=amount(o, money + "/year", operating_tags, failure),
            annualized_capex=amount(annual, money + "/year", annual_tags, failure),
            levelized_cost=amount(level, money + "/" + unit, level_tags, failure),
            npv=amount(npv, money, cash_tags | provenance(f["discount_rate"]), reason),
            irr=amount(rate, "fraction", cash_tags, reason),
        ),
        production=amount(q, unit + "/year", quantity_tags, failure),
        working_capital=amount(w, money, working_tags, failure),
        equipment=equipment,
        expenses=expenses,
        cash_flows=flows,
    )
