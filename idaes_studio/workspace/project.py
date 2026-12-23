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
"""Manage Studio-owned files and keep project code under user control."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

from .schema import FlowsheetDocument, dump_flowsheet, load_flowsheet


def project_path(project_dir, relative) -> Path:
    """Reject escapes and symlinks, including aliases of protected project files."""
    root = Path(project_dir).resolve()
    path = root / relative
    if not path.is_relative_to(root) or ".." in path.parts or path.resolve() != path:
        raise ValueError(f"Unsafe project path {relative!r}")
    return path


def list_project_files(project_dir) -> list[str]:
    """List relative files without following links or exposing private runtime data."""
    root = Path(project_dir).resolve()
    files = []
    for directory, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in {".idaes-studio", ".git", "__pycache__"}]
        for name in names:
            path = Path(directory) / name
            if not path.is_symlink() and path.is_file():
                files.append(path.relative_to(root).as_posix())
    return sorted(files)


def atomic_write_text(path, content: str) -> None:
    """Publish only complete writes. The tempfile shares the destination filesystem."""
    path = Path(path)
    stream = NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        delete=False,
    )
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def save_flowsheet_atomic(project_dir, doc: FlowsheetDocument) -> None:
    atomic_write_text(project_path(project_dir, "flowsheet.yaml"), dump_flowsheet(doc))


def init_project(
    project_dir,
    template: Literal["blank", "hda_membrane", "epcsaft_flash"] = "blank",
    name: str | None = None,
    *,
    force: bool = False,
) -> FlowsheetDocument:
    """Seed a new workspace. Even a forced reset preserves existing Python sources."""
    here = Path(__file__).parent
    if template == "blank":
        source = here / "templates"
    elif template in ("hda_membrane", "epcsaft_flash"):
        source = here.parent / "examples" / template
    else:
        raise ValueError(f"Unknown template {template!r}")
    if template == "epcsaft_flash":
        from idaes_studio.databank.epcsaft_store import capability

        # A project whose package cannot be built does not open.
        if reason := capability().reason:
            raise ValueError(f"This template needs ePC-SAFT. {reason}")
    doc = load_flowsheet(source / "flowsheet.yaml")
    if name is not None:
        doc = FlowsheetDocument.model_validate({**doc.model_dump(), "name": name})
    target = project_path(project_dir, "flowsheet.yaml")
    if target.exists() and not force:
        raise FileExistsError(target)
    for directory in ("custom", "snapshots", ".idaes-studio"):
        project_path(project_dir, directory).mkdir(parents=True, exist_ok=True)
    if template != "blank":
        for relative in list_project_files(source):
            if relative == "flowsheet.yaml":
                continue
            path = project_path(project_dir, relative)
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("xb") as stream:
                    stream.write((source / relative).read_bytes())
    save_flowsheet_atomic(project_dir, doc)
    return doc
