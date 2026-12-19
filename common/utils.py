import json
import os
from pathlib import Path


def get_env_value(*names):
    for name in names:
        if value := os.environ.get(name):
            return value

    return None


def run_directory(project: Path):
    directory = Path("/run") / project.name
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    return directory


def write_vars(directory: Path, variables: dict):
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / "terraform.tfvars.json"
    path.write_text(json.dumps(variables))
    return path
