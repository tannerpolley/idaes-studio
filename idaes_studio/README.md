# Studio command and runtime reference

See the [installation and development guide](../README.md) to get started.

Use `idaes-studio --help` or the following commands from a project directory.
Every command accepts `--project DIR` (default `.`).

| Command | Purpose |
| --- | --- |
| `idaes-studio init` | Create a project. |
| `idaes-studio serve --port 8000 --no-open` | Serve on 127.0.0.1. The browser opens by default. |
| `idaes-studio connect` | Write Claude Code and Cursor configurations and print Codex and Antigravity snippets. |
| `idaes-studio mcp-stdio` | Bridge a stdio MCP client to the project's HTTP server. |
| `idaes-studio export --path export_flowsheet.py --verify` | Generate a standalone script and check parity. |
| `idaes-studio token` | Print the local bearer token. Keep it private. |

For MCP, run `connect` in the project and review `.mcp.json` and
`.cursor/mcp.json`. A manual stdio client runs `idaes-studio mcp-stdio --project .`
with the project as working directory. HTTP clients use the `mcp_url` in
`.idaes-studio/server.json` and the bearer token from `.idaes-studio/token`
(mode 0600). The built-in chat uses the same local `/mcp` tools. Kernel Python
execution requires explicit `serve --allow-exec`. Project hooks and custom
modules already run Python, so open only trusted projects.

## Runtime and ownership

1. The loopback FastAPI server checks Host, Origin and bearer credentials.
   A single writer serializes patches. Stale edits return `REV_CONFLICT`.
   During a job, writes return `JOB_RUNNING` and cached reads carry
   `stale_while_running=true`.
2. A worker owns the Pyomo model. A private Unix socket carries UTF-8 JSON
   frames with a four-byte big-endian length and a 16 MiB limit. Structural
   edits rebuild the model. Reload swaps workers only after a successful build.
3. A separate solver process group streams progress. Cancellation restores
   the last committed snapshot and preserves the failed or cancelled run record.

Studio atomically replaces `flowsheet.yaml`. The ordered specs, packages,
units, arcs and optimization settings use declarative references and quantities.
Document edits advance `rev`, numerical changes advance `state_seq`, and
layout changes are independent of the model revision. Clients detect event
gaps with `seq` and resync. Studio never writes `custom/*.py` or `hooks.py`.
The kernel owns `snapshots/*.json.gz`. The on-demand export imports project
code and runs without Studio.

## ePC-SAFT property packages

The ePC-SAFT method calculates phase equilibrium, enthalpy, entropy and density
with the Rust [ePC-SAFT Engine](https://github.com/tannerpolley/epcsaft). The
separate `epcsaft-pse` package connects the Engine to IDAES. The PC-SAFT
parameters and the sourced kᵢⱼ come with the Engine. A pair without a sourced
kᵢⱼ uses 0 and shows a warning until you enter a value.

### Install the Engine

No compatible Engine is published yet. The published version 0.2.2 is an older
Engine without bundled parameters, and the current source has the same version
number. Studio therefore tests what the Engine can do and shows its build in
**Compounds & Thermodynamics**. For an installation from Git, this is the commit.
Otherwise it is the wheel name or the version. The SHA-256 digest identifies the
wheel or the installed files.

On Linux, install both packages from source into Studio's Python 3.12
environment. The Engine needs Rust 1.96.1 with Cargo, a C linker and Git. Remove
installed versions first, because pip keeps a package with the same version
number. These are the tested commits.

```sh
rustup toolchain install 1.96.1
python -m pip uninstall -y epcsaft epcsaft-pse
python -m pip install \
  "epcsaft @ git+https://github.com/tannerpolley/epcsaft.git@46d493dc28af8c2c6b6cb1f506fe51f9550a4b32#subdirectory=engine" \
  "epcsaft-pse @ git+https://github.com/tannerpolley/epcsaft-pse.git@15a58de083b5f71079f2d5b6b407cb78a737455d"
```

To see whether Studio can use the installation, run this command. It prints
`None` when everything works, or else the reason.

```sh
python -c "from idaes_studio.databank.epcsaft_store import capability; print(capability().reason)"
```

A project with an ePC-SAFT package cannot start without the Engine. Install the
Engine, or change `method` in `flowsheet.yaml`. An exported script needs the
Engine and `epcsaft-pse`, but not Studio.

### Use it in your flowsheet

The [1-propanol–benzene example](examples/epcsaft_flash/README.md) lists its
inputs, commands and expected results. In your own flowsheet, edit the package
that your equipment already uses.

1. Open **Compounds & Thermodynamics** and select **Edit** next to the package.
2. Select **ePC-SAFT**.
3. Remove the compounds without ePC-SAFT parameters. To replace them, select
   **Only compounds with ePC-SAFT parameters**, then search for compounds and add
   them.
4. Review kᵢⱼ and its source for each pair.
5. If you changed compounds, review the specifications that the editor lists.
   **Apply** removes every specification, bound and initial guess of a removed
   compound in equipment that uses this package. **Undo** restores them.
6. Select **Apply**.
7. If you changed compounds, specify the composition of each feed again until
   **Degrees of Freedom** is 0. Studio does not rescale the remaining mole
   fractions, so check that they add up to 1.
8. Select **Run**.

Steps 5 to 7 apply to every property method. Studio refuses the change and names
the entry if optimization, initialization, costing, dynamics or equipment
settings still use the compound, or if a stream leads to equipment with another
package.

### Check a solution

**Check against Engine** searches for the stable phases of each solved stream
with a separate calculation in the Engine. It compares the vapor fraction and,
in a stream with vapor and liquid, the mole fractions of both phases. If the
Engine finds more than one liquid, it compares the number of liquid phases.
Values that differ by at most 1e-4 agree. States of an unsolved flowsheet are
undecided. The check does not compare duty, enthalpy or density.

### Limits

- Compounds are neutral. Electrolytes are not supported.
- A package has one vapor, one liquid or both. It does not model two liquids.
- State variables are FTPx or FcTP. Tray columns are not supported.
- With both phases, the Engine must find a vapor and a liquid in every stream.
  This fails for a compound above its critical temperature. It also fails for
  cold liquid under pressure, such as the example feeds at 10 bar. A liquid-only
  package can heat these feeds, but a flash needs both phases.
- A pure compound cannot boil or condense in a package with both phases,
  because temperature and pressure do not fix the vapor fraction.
- Close to an azeotrope a stream boils over a very small temperature range. The
  smoothed equations move its equilibrium temperature by up to 0.0005 K. If the
  range is not much wider, **Run** and an exported script can converge to a wrong
  vapor fraction and duty. For example, 1-propanol and toluene with a 1-propanol
  mole fraction of 0.7 at 1 atm boil over 0.0005 K. In the middle of this range,
  at 368.95624 K, Studio gives a vapor fraction of 1.00 and a duty of 48.8 kW. The
  Engine alone gives about 0.6 and 34 kW. **Check against Engine** in Studio
  reports the heated streams as different.
- A liquid stream needs a boiling range of at least 0.0001 times its distance
  below the bubble point. With less, a solve can fail. The second feed of the
  example has 0.019 K at 3 bar and needs 0.007 K.
- A first solve cannot initialize some compounds in traces, such as a mole
  fraction of 1e-9. Use **Recover & Solve** for the first solve.
- Temperatures must stay within the heat capacity data of every compound. The
  solve fails outside this range.
- **Run** starts from the last solution. If that fails, it initializes the
  flowsheet and solves once more. The run record then lists `reinitialize`.

### Tests

Tests that need the Engine have the `epcsaft` marker and are skipped without
it. To make a missing Engine an error, run:

```sh
IDAES_STUDIO_REQUIRE_EPCSAFT=1 python -m pytest -m epcsaft
```

## Development

Run `python -m idaes_studio.contracts --out contracts.schema.json` for the
TypeScript generator. Use the named unions in `$defs` and the `op` and `type`
tags. The MCP adapter can obtain compact input schemas via
`tool_input_schema(tool_name)` and validate with `TOOL_MODELS`. Run
`python -m pytest idaes_studio/tests/test_contracts.py` to check the wire formats.

The lazy command targets are `server.serve`, `server.get_token`,
`workspace.init_project`, `workspace.export_python`, `mcp.connect` and
`mcp.mcp_stdio`. Each receives `project_dir` as a Python path. The Python
entry point is `idaes_studio.launch(project_dir, open_browser=False)`.
