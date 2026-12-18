# Linux cross-simulator benchmarks and DWSIM import

This directory holds two tools for issue #7:

- a benchmark suite that solves four fixed steady-state cases in IDAES Studio and four other simulators on Linux and compares every result with Studio's, and
- the evidence behind the offline DWSIM `.dwxmz`/`.dwxml` importer (`idaes-studio import-dwsim`) and its parity validator.

Studio is the reference in every comparison. The suite reports differences; it does not decide which simulator is right. The retained run is in `results/latest/` and was produced at commit `857bb44`.

## Scope and architecture

### Cases

The case inputs are frozen in SI units in `cases.py`.

| Case | Components | Thermodynamics | Flowsheet |
|---|---|---|---|
| `flash` | benzene/toluene 50:50, 40 mol/s, 380 K, 202,650 Pa | Peng–Robinson, kij = 0 | Adiabatic flash to 101,325 Pa |
| `loop` | methane/ethane 80:20, 10 mol/s, 300 K, 101,325 Pa | Peng–Robinson, kij = 0 | Mixer, compressor to 202,650 Pa (isentropic efficiency 0.8), cooler to 310 K, 75/25 split, isenthalpic throttle back to 101,325 Pa, recycle |
| `column` | benzene/toluene 50:50, 40 mol/s, 368 K | Ideal (Raoult) | 10 trays plus total condenser and kettle reboiler (12 positions), feed at position 6, reflux ratio 1.4, boilup ratio 1.3, 101,325 Pa. Studio loads `idaes_studio/tests/distillation/flowsheet.yaml` |
| `mixer-flash` | two benzene/toluene feeds, 20 mol/s each (80:20 at 300 K; 20:80 at 340 K) | Ideal (Raoult) | Adiabatic mixer, heater to 368 K, adiabatic flash, 101,325 Pa |

Each cell also runs case checks: both phases present, recycle and product flows, mixed composition, reflux and boilup ratios recovered from the reported stage traffic, and, for Studio's column only, fixed end temperatures and product flows.

### Engines

| Engine | How it runs | Interpreter |
|---|---|---|
| `studio` | IDAES Studio with IPOPT | `.venv` (the interpreter that launches the runner) |
| `dwsim` | DWSIM v11 `Automation3`, through a small .NET 10 bridge (`dotnet/`) run headless under `xvfb-run` | .NET |
| `neqsim` | NeqSim through JPype (needs Java) | `.venv-benchmarks` |
| `biosteam` | BioSTEAM/ThermoSTEAM | `.venv-benchmarks` |
| `openmodelica` | OpenModelica compiler `omc` | requires `omc` on `PATH` |

Four cases times five engines gives a 20-cell matrix. The runner starts one worker process per cell. Workers exchange versioned JSON lines on stdin/stdout (`probe`, `prepare`, `solve`, `close`; see `contracts.py`) and log to stderr. Each cell runs a probe, a prepare, a first solve and four forced re-solves. A forced re-solve must confirm it recalculated, so a cached no-op fails the cell.

### Status taxonomy

Every cell ends in exactly one status:

| Status | Meaning |
|---|---|
| `solved` | The engine solved the case and returned streams |
| `unsupported` | The engine has no model that matches the specified physics. The reason is recorded and no substitute model is run |
| `unavailable` | The engine or its runtime is not installed |
| `failed` | The worker crashed, broke the protocol or failed a forced recalculation |
| `timed_out` | A request exceeded the 180 s per-request limit |

`python -m benchmarks run` exits non-zero if any cell is `failed` or `timed_out`, or if any case check is false.

### Environment isolation

Studio and the optional simulators use separate interpreters. `.venv` holds Studio, IDAES and IPOPT. `.venv-benchmarks` holds NeqSim, JPype, BioSTEAM and ThermoSTEAM, pinned by `requirements.lock`. The adapter modules import simulator packages only inside their worker entry points, so test collection and the core runner never import `neqsim`, `jpype`, `biosteam`, `thermosteam` or `OMPython`. A unit test (`test_core_imports_and_interpreter_discovery`) enforces this.

## Setup and commands

Run every command from the repository root.

### Interpreters

Create Studio's `.venv` as described in the repository `README.md`. Create the optional-engine interpreter:

```bash
uv venv --python 3.12 .venv-benchmarks
uv pip sync --python .venv-benchmarks/bin/python benchmarks/requirements.lock
```

The retained run used Python 3.12.13 in both interpreters.

### External simulators

- DWSIM v11. Install it to `~/.local/opt/dwsim-11.0.1` or set `DWSIM_HOME`. The bridge also needs the .NET 10 SDK (`dotnet`) and `xvfb-run`. The first use builds the bridge into `$XDG_CACHE_HOME/idaes-studio/dwsim/<key>/` (default `~/.cache`). The key changes with the DWSIM path, the bridge sources and the DWSIM assembly timestamps.
- NeqSim needs a Java runtime. The retained run used OpenJDK 25.0.5.1.
- OpenModelica needs `omc` on `PATH`. Without it, its cells are `unavailable`.

### Environment variables

| Variable | Effect | Default |
|---|---|---|
| `DWSIM_HOME` | DWSIM installation directory | `~/.local/opt/dwsim-11.0.1` |
| `BENCHMARK_PYTHON` | Interpreter for the NeqSim and BioSTEAM workers | `.venv-benchmarks/bin/python` |
| `OMP_NUM_THREADS`, `MKL_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `NUMEXPR_NUM_THREADS` | Thread pinning. Recorded under `manifest.threads` in `benchmark-run.json` | unset |

The retained run set `OMP_NUM_THREADS=1` and `OPENBLAS_NUM_THREADS=1`, left the other two unset, and had 32 CPUs in its affinity mask (AMD Ryzen 9 5900XT).

### Run the benchmark

```bash
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  .venv/bin/python -m benchmarks run --case all --engine all --out benchmarks/results/latest
```

`--case` accepts `all`, `flash`, `loop`, `column` or `mixer-flash`. `--engine` accepts `all`, `studio`, `dwsim`, `neqsim`, `biosteam` or `openmodelica`. Studio results are compared with other engines only when the Studio cell of the same case is in the run.

### Run the independent verification

After a full run, these commands re-probe each engine's property package and re-solve each solved case with tighter solver tolerances. Each writes `verification-<engine>.json` into the run directory, which must already contain `benchmark-run.json`.

```bash
.venv/bin/python -m benchmarks.verify studio benchmarks/results/latest
.venv/bin/python -m benchmarks.verify dwsim benchmarks/results/latest
.venv-benchmarks/bin/python -m benchmarks.verify optional benchmarks/results/latest
```

The verification is untimed and compares each refined solve only with that engine's own baseline. It is a sensitivity check, not a fitted agreement bound.

### Tests

```bash
.venv/bin/python -m pytest -m "unit or component"   # offline; CI-safe
.venv/bin/python -m pytest -m benchmark             # live; runs real solvers and simulators
```

Live DWSIM tests skip when DWSIM v11, the .NET 10 SDK or `xvfb-run` is missing. The tutorial import tests skip when `~/.local/opt/dwsim-11.0.1/samples` is missing. NeqSim and BioSTEAM live tests skip when the benchmark interpreter is missing.

## Retained results

Source: `results/latest/benchmark-run.json` and `summary.md`. Engine versions: Studio 2.15.0.dev0 with Ipopt 3.13.2, DWSIM 11.0.1.0, NeqSim 3.31.0, BioSTEAM 2.56.1. OpenModelica was not installed.

### Matrix

Times are in seconds. Cold time covers worker startup, probe, build, initialization and first solve. First solve and forced median/range use each engine's solve timer. Studio times only the final IPOPT primary solve after an untimed rebuild and, for `column` and `mixer-flash`, untimed initialization. DWSIM, NeqSim and BioSTEAM time the full flowsheet calculation from reset inputs. Forced times cover three re-solves after one discarded warmup. Closure is the signed residual of the engine's own reported streams in mol/s, kg/s and W.

| Case | Engine | Status | Cold | First solve | Forced median | Closure (mol/s, kg/s, W) |
|---|---|---|---|---|---|---|
| flash | studio | solved | 2.13 | 0.0312 | 0.0306 | 9.2e-12, 2.2e-13, -2.2e-7 |
| loop | studio | solved | 2.04 | 0.0226 | 0.0229 | 0, 2.8e-17, -1.2e-10 |
| column | studio | solved | 9.20 | 0.172 | 0.165 | -7.3e-10, -2.2e-10, 0.0038 |
| mixer-flash | studio | solved | 2.85 | 0.0176 | 0.0177 | 5.4e-12, 4.2e-13, 7.6e-7 |
| flash | dwsim | solved | 2.28 | 0.243 | 0.0144 | 0, -1.4e-8, -0.11 |
| loop | dwsim | solved | 2.36 | 0.350 | 0.122 | -1.1e-4, -2.7e-6, -0.054 |
| column | dwsim | solved | 2.36 | 0.448 | 0.113 | 1e-10, 6.1e-8, 5.3e-7 |
| mixer-flash | dwsim | solved | 2.14 | 0.175 | 0.00511 | 0, 6.9e-11, 9.2e-4 |
| flash | neqsim | solved | 1.34 | 0.0517 | 0.00448 | 0, 3.1e-15, 5.8e-4 |
| loop | neqsim | solved | 1.61 | 0.0788 | 0.0213 | -1.2e-6, -2.2e-8, -0.0016 |
| column | neqsim | unsupported: no matched rigorous ideal tray model with both traffic ratios | | | | |
| mixer-flash | neqsim | unsupported: PR does not match the required ideal Raoult VLE | | | | |
| flash | biosteam | unsupported: ideal VLE lacks the specified zero-kij Peng–Robinson flash | | | | |
| loop | biosteam | unsupported: no matched PR compressor and isenthalpic recycle system | | | | |
| column | biosteam | unsupported: no matched rigorous tray model with both traffic ratios | | | | |
| mixer-flash | biosteam | solved | 14.1 | 0.0219 | 0.00157 | 0, 0, 2.3e-10 |
| all four | openmodelica | unavailable: `omc` missing from `PATH` | | | | |

All 11 solved cells passed their case checks. Full-precision values and timing ranges are in `summary.md`.

The timings describe this workload on this machine only. Engines solve the same specification by different methods, with different start points, convergence criteria and amounts of work per solve. Do not read these columns as a speed ranking.

### Optimization capability

The probe records an optimization label for each engine. The run does not test flowsheet optimization in any engine.

| Engine | Label | Evidence recorded |
|---|---|---|
| studio | native (tested) | A one-variable Studio optimize problem, min (x − 2)², converged to x = 2.0 |
| dwsim | native (untested) | DWSIM has flowsheet Optimization Cases; not exercised |
| neqsim | unknown (untested) | ProcessSystem simulation only |
| biosteam | unknown (untested) | System simulation only |
| openmodelica | unknown | Not installed |

### Screening against Studio

Each solved non-Studio cell is compared field by field with the Studio cell of the same case. The screening targets are 0.1 K, 0.1 kPa, 0.001 in molar vapor fraction, 0.001 in each mole fraction, and 0.1 % of the Studio value for flows and duties. A zero flow or duty is scaled to inlet flow or total duty. These targets screen for differences worth explaining. They are not acceptance limits, and meeting them does not show that two engines agree in general.

| Cell | Met | Missed | No Studio counterpart | Zero scale |
|---|---|---|---|---|
| flash/dwsim | 19 | 2 | 7 | 1 |
| loop/dwsim | 51 | 0 | 7 | 0 |
| column/dwsim | 21 | 60 | 2 | 0 |
| mixer-flash/dwsim | 34 | 11 | 0 | 0 |
| flash/neqsim | 15 | 6 | 0 | 1 |
| loop/neqsim | 51 | 0 | 0 | 0 |
| mixer-flash/biosteam | 39 | 6 | 0 | 0 |
| **Total** | **230** | **85** | **16** | **2** |

The 16 fields without a counterpart (`missing` in the JSON) come from objects Studio does not report: DWSIM's intermediate `throttled` stream in `flash`, DWSIM's `tear_out` stream in `loop`, and vapor composition at the total-condenser position of the DWSIM column. The two zero-scale entries (`missing_scale`) are the adiabatic flash duties, which are zero in both engines and have no nonzero scale. Both loop cells met every target. Every other compared cell missed at least one.

### Why the engines differ

The verification probes evaluate each engine's property package at fixed states, outside any flowsheet (`properties` in `verification-*.json`). K is the equilibrium ratio at x = y = (0.5, 0.5), 368 K and 101,325 Pa. Each group of screening misses traces to a property difference below.

**PR flash, DWSIM.** The K values match Studio's to about 1 × 10⁻⁶ relative and the heat of vaporization to 0.006 %. The liquid enthalpy rise from 365 K and 101,325 Pa to 380 K and 202,650 Pa is 2,406.4 J/mol in DWSIM and 2,386.4 J/mol in Studio, 19.9 J/mol (0.84 %) higher. An adiabatic flash of a hot liquid feed releases that sensible heat as vaporization. DWSIM's vapor flow is 0.81 % higher (2.9705 vs 2.9467 mol/s), the field that missed.

**PR flash, NeqSim.** NeqSim's benzene K value is 0.61 % lower than Studio's (1.5188 vs 1.5282). Its toluene K value is 0.07 % lower and its liquid enthalpy rise is within 0.06 %. NeqSim's flash temperature is 365.770 K against Studio's 365.614 K (+0.155 K), and its vapor flow is 1.15 % lower. A separate native NeqSim PH flash with tolerance 1 × 10⁻¹¹ reproduces the flowsheet result to within 2.8 × 10⁻⁹ K and 1.8 × 10⁻⁸ mol/s, so the gap comes from the property values, not from NeqSim's flowsheet convergence. The two engines also use slightly different molar masses (78.114 vs 78.112 g/mol for benzene).

**Ideal mixer-flash and column.** The Raoult property values differ as follows (relative to Studio in parentheses):

| Ideal property | Studio | DWSIM | BioSTEAM |
|---|---|---|---|
| Benzene Psat at 368 K, Pa | 156,573 | 155,993 (−0.37 %) | 156,352 (−0.14 %) |
| Toluene Psat at 368 K, Pa | 63,344 | 63,049 (−0.47 %) | 63,348 (+0.01 %) |
| Lever-rule vapor fraction at 368 K, z = 0.5 | 0.41689 | 0.39690 | 0.41334 |
| Heat of vaporization at 368 K, J/mol | 32,389 | 32,008 (−1.18 %) | 32,024 (−1.13 %) |
| Liquid enthalpy rise, 300 to 340 K, J/mol | 6,059 | 6,245 (+3.07 %) | 6,077 (+0.30 %) |

The lever-rule vapor fractions, computed from each engine's own K values, equal the heated-stream vapor fractions each engine reported in `mixer-flash` and the column feed vapor fractions Studio and DWSIM reported. In `mixer-flash`, the heater duty is 2.16 % lower in DWSIM and 1.05 % lower in BioSTEAM. These duty differences combine the lower vaporized fraction with the different enthalpies in the table. DWSIM's mixed temperature is 0.22 K higher.

The DWSIM column receives a feed that is 0.020 less vaporized. Its distillate is 1.35 % lower (18.842 vs 19.100 mol/s), its condenser duty is 2.23 % smaller in magnitude and its stage temperatures differ by up to 0.22 K. The reboiler duty is within target (0.08 %).

At every column position, each engine satisfies Raoult equilibrium with its own Psat. The largest bubble-point residuals are 1.5 × 10⁻¹⁰ for Studio and 2.3 × 10⁻⁹ for DWSIM.

**Tighter solves do not change the comparison.** Each solved case was re-solved with tighter settings. Studio used IPOPT `tol` 1 × 10⁻⁹ (1 × 10⁻¹¹ for the column) with `bound_push` and `bound_frac` 1 × 10⁻¹⁰. DWSIM tightened its PT and PH flash loop tolerances from 1 × 10⁻⁴ to 1 × 10⁻⁸ and set column and recycle tolerances. NeqSim used a recycle flow tolerance of 1 × 10⁻¹⁰, and BioSTEAM set `H_hat_tol` to 1 × 10⁻¹¹. The largest change in any engine was 6.4 × 10⁻⁴ K (DWSIM flash), 1.5 × 10⁻⁴ mol/s (DWSIM loop) and 0.75 W (DWSIM condenser). These are far smaller than the cross-engine differences above. Each engine's baseline is converged in its own thermodynamic basis, and tighter solving does not close the gaps.

**Studio refinement.** Studio's PR `flash` and `loop` baselines run IPOPT directly, with no separate initialization step. In the refinement, the flash re-solve took 10 IPOPT iterations to reach the tighter tolerance and moved the result by at most 3.7 × 10⁻⁹ K and 1.0 × 10⁻¹⁰ mol/s. The loop re-solve needed no iterations.

## DWSIM importer and parity validator

### Usage

```bash
idaes-studio import-dwsim FILE --project NEW_DIR [--validate] [--reference LIVE.json] [--allow-if97-to-iapws95]
```

- `FILE` is a DWSIM `.dwxmz` archive or `.dwxml` document.
- `NEW_DIR` must be empty or absent and must not be a symlink.
- `--validate` builds and solves the Studio project, requires zero degrees of freedom, exports and verifies a standalone `export_flowsheet.py`, and compares the solution with the values saved in the DWSIM file.
- `--reference LIVE.json` also compares with a live DWSIM solve. It implies `--validate`. The reference must carry the same source SHA-256 and the same stream and duty IDs as the imported file.
- `--allow-if97-to-iapws95` permits mapping DWSIM's Steam Tables (IAPWS-IF97) package to Studio's IAPWS-95, only for subcooled pure liquid water. The model change is recorded as a warning.

To export a live reference:

```bash
.venv/bin/python -m benchmarks.adapters.dwsim INPUT.dwxmz LIVE.json
```

### Trust boundary

The importer is offline and data-only. It parses the file as XML with size, depth, element-count and archive-member limits, rejects DTDs and entity declarations, and never runs DWSIM or any content embedded in the file. The live reference exporter is different: DWSIM automation loads and calculates the flowsheet and may execute content embedded in it. Run it only on files you trust.

### What maps and what is rejected

The importer translates only independent specifications, never saved tear or product results.

- Mapped objects: material and energy streams, Mixer, Heater and Cooler (outlet-temperature mode, 100 % efficiency), Splitter (split ratios), Recycle (as a tear), Vessel (adiabatic vapor–liquid flash with no pressure drop) and DistillationColumn (total condenser, with dimensionless stream-ratio specs at the condenser and reboiler).
- Mapped property packages: Raoult (to `ideal`), Peng–Robinson (to `peng_robinson`, with an explicit kij required for every pair) and Steam Tables (to `iapws95`, only with the flag above).
- Rejected: any other object or property package, embedded scripts, reactions, adjust and spec blocks, dynamic mode, forced phases, calculation or property overrides, implicit or unrecognized interaction parameters, ambiguous or conflicting fields, and non-finite values.

A rejected file still produces `import-report.json` in `NEW_DIR`. The report lists every unsupported item with its location, raw value and reason. No `flowsheet.yaml` is written, so unsupported physics never becomes a Studio model. The command exits non-zero on rejection or validation failure.

### Bundled tutorial results

The live tests check five samples bundled with DWSIM v11. All 8 tests in `idaes_studio/tests/importers/test_dwsim_samples.py` and `benchmarks/tests/test_dwsim_bridge.py::test_live_reference` passed on this branch.

| Tutorial | Result |
|---|---|
| 01 Mixer Basics | Validated, 3 streams. Studio and the live DWSIM reference both give Outlet 150 kg/s at 316.01 ± 0.1 K |
| 02 Heater and Cooler | Validated, 3 streams. Hot-Water 353.15 K and Cooled-Water 298.15 K in Studio and live DWSIM. Studio duties ±230,135 W. Saved and live DWSIM duties ±230,062 W |
| 07 Recycle Loops | Validated, 6 streams, 5 arcs, split fraction 0.7. Studio closes at 1 kg/s product with 3/7 kg/s recycle. See below for the DWSIM references |
| 03 Simple Flash Drum | Rejected: NRTL package. Its parameters (A12 = −57.9601, A21 = 1241.7396, α12 = 0.2937) are retained in the report |
| 10 Benzene Toluene Separation | Rejected: the 30-stage column's bottoms spec is a 50 mol/s product flow, not a supported stream ratio. The spec is retained in the report |

Tutorial 07 shows why saved and live references are kept apart. The saved file reports a product of 1.00324 kg/s for a 1 kg/s fresh feed, a native mass imbalance of −0.00324 kg/s. Against it, Studio's product misses the screening target. A live Automation3 solve of the same file gives 1.000972 kg/s, a residual of −0.000972 kg/s, and Studio's product is within target. The report keeps both comparisons, each with its own reference closure. It does not merge them or hide the DWSIM source imbalance.

## Retained artifacts and limitations

`results/latest/` contains:

- `benchmark-run.json`: the full 20-cell record, with `manifest` (git revision, input SHA-256 hashes, CPU, thread settings, interpreters, Java and .NET versions, DWSIM path, IPOPT version, engine versions, per-cell solver settings), probe, prepare and solve replies, timings, closures, case checks and parity reports.
- `summary.md`: the matrix at full precision with timing ranges, and per-stream screening counts.
- `<case>-<engine>.jsonl`: the raw protocol exchange of each started cell. `<case>-<engine>.log` holds worker stderr where any was written.
- `verification-studio.json`, `verification-dwsim.json`, `verification-optional.json`: the property probes, lever-rule and stage-equilibrium checks, and refinement changes.

Limitations:

- OpenModelica was not installed, so its four cells are `unavailable`. The suite has no OpenModelica results.
- Five cells are `unsupported`. The suite does not approximate them with shortcut or mismatched models.
- Property-package differences remain in the results. The suite does not tune parameters to make engines agree, and the screening counts are reported as measured.
- One machine and one run produced the retained timings. They do not support speed comparisons across engines.
- The importer covers the mappings listed above. Files outside them are rejected, not partially converted.
