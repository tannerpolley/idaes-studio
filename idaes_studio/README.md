# IDAES Studio

Studio is a local flowsheet editor for trusted IDAES projects. This scaffold
provides the CLI and wire contracts. Commands report missing runtime components
until the workspace, server and MCP packages are installed.

## Getting started

Install from the repository root with `python -m pip install -e '.[studio]'`.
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

## Development

Run `python -m idaes.studio.contracts --out contracts.schema.json` for the
TypeScript generator. Use the named unions in `$defs` and the `op` and `type`
tags. The MCP adapter can obtain compact input schemas via
`tool_input_schema(tool_name)` and validate with `TOOL_MODELS`. Run
`python -m pytest idaes/studio/tests/test_contracts.py` to check the wire formats.

The lazy command targets are `server.serve`, `server.get_token`,
`workspace.init_project`, `workspace.export_python`, `mcp.connect` and
`mcp.mcp_stdio`. Each receives `project_dir` as a Python path. The Python
entry point is `idaes.studio.launch(project_dir, open_browser=False)`.
