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
"""Public workspace API and lazy CLI targets."""

from .codegen import export_python, generate_python
from .hooks_contract import Hooks, code_fingerprint, load_custom_module, load_hooks
from .project import (
    atomic_write_text,
    init_project,
    list_project_files,
    save_flowsheet_atomic,
)
from .resolver import WorkspaceSecurityError, resolve_config, resolve_ref
from .schema import (
    FlowsheetDocument,
    compute_struct_hash,
    dump_flowsheet,
    load_flowsheet,
)
from .units_parse import parse_units

__all__ = [
    "FlowsheetDocument",
    "Hooks",
    "WorkspaceSecurityError",
    "atomic_write_text",
    "code_fingerprint",
    "compute_struct_hash",
    "dump_flowsheet",
    "export_python",
    "generate_python",
    "init_project",
    "list_project_files",
    "load_custom_module",
    "load_flowsheet",
    "load_hooks",
    "parse_units",
    "resolve_config",
    "resolve_ref",
    "save_flowsheet_atomic",
]
