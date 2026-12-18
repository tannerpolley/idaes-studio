"""Markdown is a projection of the retained versioned evidence."""

from collections import Counter
from .contracts import BenchmarkRun


def summary(run):
    lines = [
        "# Linux benchmark",
        "",
        "Studio is the reference. Screening targets only. No speed ranking across different work. Times in seconds, signed residuals in SI.",
        "",
        "Screening targets are 0.1 K, 0.1 kPa, 0.001 molar vapor fraction and "
        "0.001 per mole fraction. Flows and duties use 0.1% of the absolute "
        "reference, scaled to inlet flow or total duty at zero.",
        "",
        "Cold time covers worker startup, probe, build, initialization and first solve. "
        "First solve and forced median/range use each engine's solve timer. "
        "Studio times only the final IPOPT primary solve after an untimed rebuild "
        "and, for `column` and `mixer-flash`, untimed initialization. "
        "DWSIM, NeqSim and BioSTEAM time the full flowsheet calculation from reset inputs. "
        "Forced times cover three re-solves after one discarded warmup.",
        "",
        "| Case | Engine | Status / reason | Checks | Cold | Solve | Forced median [range] | Closure mol/s, kg/s, W | Optimization |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    details = []
    for cell in run.cells:
        t, c = cell.timing, cell.closure
        opt = cell.probe and cell.probe.optimization
        times = ["—"] * 3
        if t:
            times = [
                f"{t.cold_ns / 1e9:.6g}",
                f"{t.solve_ns / 1e9:.6g}",
                f"{t.median_ns / 1e9:.6g} [{t.range_ns[0] / 1e9:.6g}, {t.range_ns[1] / 1e9:.6g}]",
            ]
        closure = (
            ", ".join(
                "missing" if v is None else f"{v:.5g}"
                for v in (
                    c.molar_residual_mol_s,
                    c.mass_residual_kg_s,
                    c.energy_residual_W,
                )
            )
            if c
            else "—"
        )
        misses = [k for k, v in cell.checks.items() if v is False]
        row = [
            cell.case,
            cell.engine,
            cell.status + " " + cell.reason,
            ", ".join(misses) if misses else "pass" if cell.checks else "—",
            *times,
            closure,
            f"{opt.capability} ({'tested' if opt.tested else 'untested'})"
            if opt
            else "unknown",
        ]
        lines.append(
            "| "
            + " | ".join(" ".join(x.split()).replace("|", r"\|") for x in row)
            + " |"
        )
        p = cell.parity
        if not p:
            continue
        details.extend(["", f"## {cell.case} · {cell.engine} vs Studio", ""])

        def breakdown(name, fields):
            counts = Counter(f.verdict for f in fields.values())
            details.append(
                f"- {name} — "
                + ", ".join(f"{v} {k}" for k, v in sorted(counts.items()))
            )

        for group, rows in [("Feed", p.feeds), ("Prediction", p.predictions)]:
            for key, stream in rows.items():
                breakdown(f"{group} {key}", stream.fields)
        if p.duties:
            breakdown("Duties", p.duties)
        for position, fields in p.stages.items():
            breakdown(f"Stage {position}", fields)
    return "\n".join(lines + details) + "\n"


def write_report(run, out):
    path = out / "benchmark-run.json"
    path.write_text(run.model_dump_json(indent=2) + "\n")
    (out / "summary.md").write_text(
        summary(BenchmarkRun.model_validate_json(path.read_bytes()))
    )
