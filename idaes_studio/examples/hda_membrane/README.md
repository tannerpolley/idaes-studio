# Hydrodealkylation with hydrogen recovery

Run `python idaes_studio/examples/hda_membrane/reference_flowsheet.py` from
the repository root to regenerate [the numerical record](reference_results.json).
The reference uses IDAES, Pyomo, PyYAML, IPOPT, the IDAES cubic-root library
and PyNumero ASL. It reads the SI specs, arcs, operating limits and study
points from [the workspace](flowsheet.yaml) and constructs the units directly.
It runs independently of the Studio server and MCP.

**Membrane permeances, the local conversion curve and all economic coefficients
are illustrative engineering demonstration parameters.** They have no
plant-specific calibration, vendor guarantee or quotation. The optimization
reports a local solution for this example.

## Process boundary

The 13 units include one feed block for vaporized toluene. Hydrogen enters
directly through the H_FEED port of M101. Makeup maintains 3 mol hydrogen
per mol toluene entering R101. Trace impurities are specified in the YAML.
H101 heats the mixture. The adiabatic reaction in R101 converts toluene and
hydrogen to equimolar benzene and methane. The illustrative conversion is
75% at 800 K and increases by 0.001 per kelvin over 770–835 K. Formation
enthalpies account for the reaction heat.

F101 condenses the aromatics. S101 returns part of the gas through C101.
MEM101 treats the rest. C102 returns its hydrogen-rich permeate to M101
and the retentate goes to FUEL. The gas returns are two separate recycles.
The 13 Pyomo arcs connect compatible ports. Four additional equations in
`post_build` transfer temperature, pressure and both aromatic flows from
F101 liquid to the binary F102 inlet. F102 sends vapor to BENZ and liquid
to TOL_BOT.

## Thermodynamics and transport

The modular packages combine the IDAES HC_PR light gases and BT_PR
aromatics with the FcTP state definition. They use Peng–Robinson fugacity
equilibrium, zero binary interaction parameters, vapor-only methane and
hydrogen, and consistent atomic masses of 12.011 and 1.008 g/mol for
carbon and hydrogen. Pressure and phase choices are demonstration assumptions.
The NIST WebBook Antoine correlations for
[benzene](https://webbook.nist.gov/cgi/cbook.cgi?ID=C71432&Mask=4#Thermo-Phase)
and [toluene](https://webbook.nist.gov/cgi/cbook.cgi?ID=C108883&Mask=4#Thermo-Phase)
use bar and kelvin. The respective fit intervals are 287.70–354.07 K and
308.52–384.66 K. Estimates outside those intervals serve only as starting
values for the PR bubble and dew calculations.

Pyomo interval analysis cannot bound external cubic-root calls. The PR
wrapper exposes the positive reduced-volume denominators and logarithm
arguments through auxiliary variables and exact equations. In F101 the
vapor-only gases have exactly zero incipient-liquid fraction. Fixing those
two entries of `_mole_frac_tdew` in each state replaces their redundant
zero equations and lower bounds. Both default diagnostic assertions pass
without a warning filter. SmoothVLE inlet smoothing leaves a small trace
phase. The record includes the resulting whole-process energy imbalance
in watts and relative to total positive energy input. The mass imbalance
is normalized by total feed mass.

The well-mixed, isothermal membrane uses
`N_j = A permeance_j (P_ret y_ret,j − P_perm y_perm,j)`.
The retentate stays at feed pressure. Permeate pressure is specified.
The heat duty closes the real-gas enthalpy balance. The matched bypass
simulation removes the membrane, its compressor and its recycle, and sends
the purge directly to fuel while holding the reactor feed ratio constant.

## Three demonstrations

1. Check the membrane, then solve the coupled base case and compare hydrogen
   loss against the bypass. The reference reports the largest scaled equation
   violation separately from physical mass and energy closure.
2. Release toluene flow to expose the underconstrained mixer. Fix benzene
   production 20% above base, then replace the purge setting with a 45%
   recycle methane specification. Restore the original specs before Act 3.
3. Maximize annual margin over the six YAML decisions. The objective uses
   millions of USD/year for scaling. The reported dual and centered slope
   are in USD/year per mol/s of additional permitted hydrogen loss. Each
   successive cap uses the previous primal solution. The final deliberately
   infeasible case is separate from the eight feasible Pareto points.

The margin assumes 8,000 operating hours/year. It credits benzene, fuel
methane and fuel hydrogen, deducts fresh toluene and hydrogen, charges for
compression and heating, and annualizes installed membrane area. The example
omits other capital, cooling, taxes and escalation. No price year is implied.

At steady state the fuel carries all generated methane, so its total molar
flow is at least the minimum methane generation G. With L the fuel hydrogen
flow, maximum hydrogen transport is bounded above by Amax × permeance ×
Pmax × L/G. Hence L is at least the minimum purge hydrogen feed divided
by (1 + Amax × permeance × Pmax/G). This proves the 0.040 mol/s cap
infeasible independently of IPOPT's local status.
