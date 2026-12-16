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
"""Scientific workflows shared by external clients and the Studio chat."""

GUIDANCE = """Use measured model evidence. Read the current revision before editing,
preview atomic patches with dry_run and checkpoint before changing specifications.
Budget per task: max 3 EO solves and max 2 corrective actions. Never repeat an
identical (rev, failure_fingerprint, action). Stop at the budget and report the
remaining blocker. Keep failed runs. Report units, bounds, scaled residuals and
balance closure. Solver status alone cannot establish feasibility or a cause."""


def build_flowsheet():
    """Construct a dimensionally consistent simulation."""
    return f"""Identify the feed basis, components, phases and units. Use catalog_search
to verify package compatibility and port names. Add packages, units and arcs in
dependency order. Specify independent inputs, check DOF and the DM partition,
then initialize and solve. Verify material and energy balances.
{GUIDANCE}"""


def diagnose_and_repair():
    """Identify a structural or numerical failure before correcting it."""
    return f"""Read the latest solve and run diagnostics. Locate unmatched variables
or conflicting equations via DM. For a square system inspect scaled violations,
active bounds and Jacobian conditioning. Explain the mechanism and predict which
residual will change before each correction. Preserve physical specifications.
{GUIDANCE}"""


def spec_flip():
    """Exchange fixed and calculated quantities without changing DOF."""
    return f"""Record both variables, units, bounds and the initial DOF. Unfix one
input and fix the requested output in the same patch. Verify unchanged DOF
and structural matching before committing. Warm-start and compare the required
input and achieved target to the baseline and operating limits.
{GUIDANCE}"""


def optimize():
    """Convert a feasible simulation into a bounded optimization."""
    return f"""Start from a checked simulation. State objective direction and units,
identify independent decisions and justify physical limits. Set the objective,
decisions, inequalities and optimize mode together. Check primal feasibility,
active constraints and available duals. Compare to baseline and distinguish a
local optimum from a global claim.
{GUIDANCE}"""


PROMPTS = (build_flowsheet, diagnose_and_repair, spec_flip, optimize)
