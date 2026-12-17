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
"""Trusted user code is imported only in the project worker, never rewritten."""

from dataclasses import dataclass, fields
from hashlib import sha256
from importlib import import_module
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_file_location
from inspect import iscoroutinefunction, signature
from pathlib import Path
import sys
from types import ModuleType
from typing import Callable

from pyomo.environ import ConcreteModel

from .project import project_path

Hook = Callable[[ConcreteModel], object]


@dataclass(frozen=True)
class Hooks:
    post_build: Hook | None = None
    custom_constraints: Hook | None = None
    custom_scaling: Hook | None = None
    custom_init: Hook | None = None
    objective: Hook | None = None
    build_model: Callable[[], ConcreteModel] | None = None


def code_fingerprint(project_dir) -> str:
    """Include edits, touches, renames, additions and removals of project code."""
    digest = sha256()
    root = Path(project_dir).resolve()
    files = [
        project_path(root, "hooks.py"),
        *sorted(project_path(root, "custom").rglob("*.py")),
    ]
    for path in files:
        if project_path(root, path).is_file():
            digest.update(path.relative_to(root).as_posix().encode())
            digest.update(str(path.stat().st_mtime_ns).encode())
            digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


class _ProjectLoader(SourceFileLoader):
    # A replacement can have the same size and whole-second mtime as stale .pyc.
    def get_code(self, fullname):
        return self.source_to_code(self.get_data(self.path), self.path)


def _load_file(name: str, path: Path) -> ModuleType:
    spec = spec_from_file_location(name, path, loader=_ProjectLoader(name, str(path)))
    module = module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def load_custom_module(name: str, project_dir) -> ModuleType:
    """Bind custom to this worker's project even if another package shadows it."""
    parts = name.split(".")
    if parts[0] != "custom" or any(
        not part.isidentifier() or part.startswith("_") for part in parts
    ):
        raise ValueError(f"Invalid project module {name!r}")
    root = project_path(project_dir, "custom")
    if not root.is_dir():
        raise ModuleNotFoundError(f"No custom directory in {project_dir}")
    if len(parts) > 1:
        target = root.joinpath(*parts[1:])
        if not project_path(root, target.with_suffix(".py")).is_file():
            if not project_path(root, target / "__init__.py").is_file():
                raise ModuleNotFoundError(name)
    if list(getattr(sys.modules.get("custom"), "__path__", [])) != [str(root)]:
        for key in list(sys.modules):
            if key == "custom" or key.startswith("custom."):
                del sys.modules[key]
        init = project_path(root, "__init__.py")
        if init.is_file():
            _load_file("custom", init)
        else:
            package = ModuleType("custom")
            package.__path__ = [str(root)]
            sys.modules["custom"] = package
    if name not in sys.modules and len(parts) == 2:
        path = root / f"{parts[1]}.py"
        if path.is_file():
            module = _load_file(name, path)
            setattr(sys.modules["custom"], parts[1], module)
            return module
    return import_module(name)


def load_hooks(project_dir) -> Hooks:
    path = project_path(project_dir, "hooks.py")
    if not path.exists():
        return Hooks()
    if project_path(project_dir, "custom").is_dir():
        load_custom_module("custom", project_dir)
    module = _load_file("hooks", path)
    hooks = {}
    for field in fields(Hooks):
        if not hasattr(module, field.name):
            continue
        hook = getattr(module, field.name)
        args = () if field.name == "build_model" else (None,)
        try:
            if iscoroutinefunction(hook):
                raise TypeError("Async hooks are unsupported")
            signature(hook).bind(*args)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Expected synchronous {field.name}({'model' if args else ''})"
            ) from exc
        hooks[field.name] = hook
    return Hooks(**hooks)
