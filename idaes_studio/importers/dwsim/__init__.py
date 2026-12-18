"""Offline DWSIM import entry point."""

from hashlib import sha256
from pathlib import Path

from idaes_studio.parity.contracts import ImportReport, UnsupportedItem
from idaes_studio.workspace import atomic_write_text, save_flowsheet_atomic
from .mapper import convert
from .reader import LIMIT, read_xml


def import_dwsim(
    source, project, *, validate=False, reference=None, allow_if97_to_iapws95=False
):
    source, project = Path(source), Path(project)
    report = ImportReport(source_sha256=sha256(b"").hexdigest(), status="rejected")
    safe = False
    try:
        if project.is_symlink() or (
            project.exists() and (not project.is_dir() or any(project.iterdir()))
        ):
            raise ValueError("Expected empty, non-symlink project directory")
        project.mkdir(parents=True, exist_ok=True)
        safe = True
        if not source.is_file():
            raise ValueError("Expected a regular DWSIM file")
        with source.open("rb") as f:
            data = f.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError("Oversized DWSIM file. Source digest unavailable.")
        report.source_sha256 = sha256(data).hexdigest()
        root = read_xml(data, source.suffix)
        doc = convert(root, report, allow_if97_to_iapws95=allow_if97_to_iapws95)
        if doc is not None:
            save_flowsheet_atomic(project, doc)
            report.status = "imported"
            if validate or reference:
                report.status = "validation_failed"
                from .validate import validate as run_validation

                run_validation(project, report, Path(reference) if reference else None)
                report.status = "validated"
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        if report.status == "rejected":
            if report.source_sha256 == sha256(b"").hexdigest():
                report.mappings["source_digest_unavailable"] = True
            report.unsupported.append(
                UnsupportedItem(
                    source_id="",
                    tag="",
                    location="DWSIM_Simulation_Data",
                    raw_value=source.name,
                    reason=message,
                    severity="error",
                )
            )
        report.diagnostics.append(message)
    if safe:
        try:
            atomic_write_text(
                project / "import-report.json", report.model_dump_json(indent=2) + "\n"
            )
        except OSError as exc:
            report.diagnostics.append(str(exc))
            report.status = "rejected"
            safe = False
    if not safe:
        print(report.model_dump_json(indent=2))
    return report
