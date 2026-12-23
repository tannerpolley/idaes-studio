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
"""Command line entry point for IDAES Studio."""

from importlib import import_module
from pathlib import Path
import sys

import click

from idaes_studio import DEFAULT_PORT, StudioUnavailable, _entrypoint, launch


@click.group()
def main():
    """Build, inspect and solve an IDAES Studio project."""


project_option = click.option(
    "--project",
    "project_dir",
    type=click.Path(file_okay=False, path_type=Path),
    default=".",
    show_default=True,
    help="Studio project directory.",
)


def _run(component, entrypoint, **kwargs):
    if component == "mcp" and sys.version_info < (3, 11):
        raise click.ClickException("MCP commands require Python 3.11 or newer.")
    if component in {"server", "mcp"} or (
        entrypoint == "export_python" and kwargs.get("verify")
    ):
        try:
            import_module("idaes")
        except ModuleNotFoundError as exc:
            if exc.name != "idaes":
                raise
            raise click.ClickException(
                "This command requires idaes-pse. Run pip install 'idaes-studio[idaes]'."
            ) from exc
    try:
        function = (
            launch
            if component == "server" and entrypoint == "serve"
            else _entrypoint(component, entrypoint)
        )
        return function(**kwargs)
    except StudioUnavailable as exc:
        raise click.ClickException(str(exc)) from exc


@main.command()
@project_option
@click.option(
    "--host", type=click.Choice(["127.0.0.1"]), default="127.0.0.1", show_default=True
)
@click.option(
    "--port", type=click.IntRange(0, 65535), default=DEFAULT_PORT, show_default=True
)
@click.option(
    "--allow-exec", is_flag=True, help="Enable trusted kernel Python execution."
)
@click.option("--open/--no-open", "open_browser", default=True, show_default=True)
def serve(**kwargs):
    """Start Studio on loopback."""
    _run("server", "serve", **kwargs)


@main.command()
@project_option
@click.option(
    "--template",
    type=click.Choice(["blank", "hda_membrane", "epcsaft_flash"]),
    default="blank",
    show_default=True,
)
@click.option("--name", type=str, default=None, help="Optional project display name.")
@click.option("--force", is_flag=True, help="Overwrite an existing flowsheet.yaml.")
def init(**kwargs):
    """Create a Studio project."""
    _run("workspace", "init_project", **kwargs)


@main.command()
@project_option
def connect(project_dir):
    """Configure MCP clients for this project."""
    _run("mcp", "connect", project_dir=project_dir)


@main.command("mcp-stdio")
@project_option
def mcp_stdio(project_dir):
    """Bridge MCP stdio to the local Studio server."""
    _run("mcp", "mcp_stdio", project_dir=project_dir)


@main.command()
@project_option
@click.option(
    "--path",
    type=click.Path(dir_okay=False, path_type=Path),
    default="export_flowsheet.py",
    show_default=True,
)
@click.option("--verify", is_flag=True, help="Check exported model parity.")
def export(**kwargs):
    """Generate a standalone Python flowsheet."""
    _run("workspace", "export_python", **kwargs)


@main.command()
@project_option
def token(project_dir):
    """Print the local project's bearer token."""
    click.echo(_run("server", "get_token", project_dir=project_dir))


@main.command("import-dwsim")
@click.argument("file", type=click.Path(path_type=Path))
@click.option(
    "--project", required=True, type=click.Path(path_type=Path), metavar="NEW_DIR"
)
@click.option(
    "--validate", is_flag=True, help="Solve and verify the standalone export."
)
@click.option(
    "--reference",
    type=click.Path(path_type=Path),
    help="Compare live JSON evidence. Implies --validate.",
)
@click.option(
    "--allow-if97-to-iapws95",
    is_flag=True,
    help="Allow the model change for subcooled pure water.",
)
def import_dwsim_command(file, project, **options):
    """Convert a DWSIM .dwxmz or .dwxml file into an empty Studio project."""
    from idaes_studio.importers.dwsim import import_dwsim

    report = import_dwsim(file, project, **options)
    if report.status in ("rejected", "validation_failed"):
        errors = [
            item.reason for item in report.unsupported if item.severity == "error"
        ]
        raise click.ClickException(errors[0] if errors else report.diagnostics[-1])
    click.echo(f"{report.status}: {project / 'import-report.json'}")


if __name__ == "__main__":
    main()
