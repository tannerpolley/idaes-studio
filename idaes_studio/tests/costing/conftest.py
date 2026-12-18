from pathlib import Path
import shutil

import pytest
import yaml


@pytest.fixture
def spec():
    return yaml.safe_load(Path(__file__).with_name("benchmark.yaml").read_text())[
        "costing"
    ]


@pytest.fixture
def hda(studio_dir, tmp_path):
    project = tmp_path / "hda"
    shutil.copytree(studio_dir / "examples/hda_membrane", project)
    with (project / "flowsheet.yaml").open("a") as out:
        out.write("\n" + Path(__file__).with_name("benchmark.yaml").read_text())
    return project
