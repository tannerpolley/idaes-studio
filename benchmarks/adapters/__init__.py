"""Each engine exports get_worker_spec(config) returning available, command,
cwd, env (environment overrides), reason. Commands speak Request/Reply JSONL.
Config keys include DWSIM_HOME, studio_python and benchmark_python.
Keep simulator imports inside worker entry points.
"""

from importlib import import_module
from benchmarks.contracts import ENGINES


def get_adapter(engine):
    if engine not in ENGINES:
        raise ValueError(engine)
    return import_module(f"{__name__}.{engine}")
