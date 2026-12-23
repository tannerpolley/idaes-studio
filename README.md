# IDAES Studio

Build, inspect and solve IDAES flowsheets in a local React editor. Studio runs
on loopback and opens a browser by default. Open only trusted projects because
their hooks and custom models can execute Python.

## Install

In a Python 3.10+ environment with IDAES PSE installed, install the built
Studio wheel with `python -m pip install idaes-studio`. To install both
packages together, use `python -m pip install 'idaes-studio[idaes]'`.
MCP and chat require Python 3.11 or newer.
Run `idaes get-extensions` to install solvers and supporting libraries.

```sh
idaes-studio init --project demo --template hda_membrane
idaes-studio serve --project demo
```

### ePC-SAFT properties

Studio can calculate stream properties and phase equilibrium with the ePC-SAFT
Engine. No compatible Engine is published yet, so it must be
[built from source](idaes_studio/README.md#install-the-engine). Then try the
[1-propanol–benzene flash](idaes_studio/examples/epcsaft_flash/README.md).

```sh
idaes-studio init --project flash --template epcsaft_flash
idaes-studio serve --project flash
```

## Local development

From the repository root with Python 3.12, Node 22 and pnpm installed, use
the following commands. If IDAES PSE is already installed, keep that install
and omit the sibling checkout from the pip command.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ../idaes-pse -e '.[dev]'
idaes get-extensions
cd studio-ui
pnpm install
pnpm sync-contracts
pnpm bundle-icons
pnpm typecheck
pnpm test
pnpm build
cd ..
pytest -m "unit or component"
python -m build --wheel
```

Build the UI before serving from source or packaging a wheel. To exercise the
live editor, run `pnpm exec playwright install chromium` and
`pnpm exec playwright test` from `studio-ui` with the environment active.

## Architecture

Vite builds the React editor into the Python package. FastAPI serves the
editor, checks bearer credentials and serializes project edits. A separate
kernel owns the Pyomo model and runs solves in a child process. The editor
and MCP clients share the same project state. See the
[command and runtime reference](idaes_studio/README.md) for details.

## License

[BSD-3-Clause](LICENSE.md). See [copyright notices](COPYRIGHT.md).
