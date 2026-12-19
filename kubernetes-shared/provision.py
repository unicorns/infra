#!/usr/bin/env python3

import argparse
import os
import subprocess
from pathlib import Path

from private_ingress import prepare_private_ingress

from common.utils import get_env_value, run_directory, write_vars

PROJECT = Path(__file__).resolve().parent


def kubeconfig_path(directory: Path):
    configured = get_env_value("KUBE_CONFIG_PATH", "KUBECONFIG")
    if configured:
        path = Path(configured).expanduser().resolve()
        if not path.is_file():
            raise RuntimeError(f"Kubeconfig file does not exist: {path}")
        return str(path)

    kubeconfig = os.environ.get("KUBE_CONFIG")
    if not kubeconfig:
        raise RuntimeError("Set KUBE_CONFIG_PATH, KUBECONFIG, or KUBE_CONFIG.")
    path = directory / "kubeconfig"
    path.write_text(kubeconfig)
    path.chmod(0o600)
    return str(path)


def provision(project: str):
    if not os.environ.get("TF_TOKEN_app_terraform_io"):
        raise RuntimeError("Missing TF_TOKEN_app_terraform_io.")

    directory = run_directory(PROJECT)
    kubeconfig = kubeconfig_path(directory)
    variables = {"kube_config_path": kubeconfig}
    if project in ("all", "system"):
        address = get_env_value("INGRESS_EXTERNAL_IP", "AKS_INGRESS_EXTERNAL_IP")
        if not address:
            raise RuntimeError("Missing INGRESS_EXTERNAL_IP for public ingress.")
        variables["ingress_external_ip"] = address
    write_vars(directory, variables)

    if project in ("all", "private-ingress"):
        write_vars(directory / "private-ingress", prepare_private_ingress(kubeconfig))

    os.environ["PROV_RUN_DIR"] = str(directory)
    os.environ["TERRAGRUNT_DOWNLOAD"] = str(directory / ".terragrunt-cache")
    if project == "all":
        workdir = PROJECT
        terragrunt = ["terragrunt", "run-all"]
        scope = ["--terragrunt-exclude-dir=_*"]
    else:
        workdir = PROJECT / project
        terragrunt = ["terragrunt"]
        scope = []

    subprocess.run([*terragrunt, "init", *scope, "-lockfile=readonly"], cwd=workdir, check=True)
    command = "plan" if os.environ.get("DRY_RUN") else "apply"
    args = [*terragrunt, command, *scope]
    if command == "apply" and os.environ.get("NO_CONFIRM"):
        args.extend(["--terragrunt-non-interactive", "-auto-approve"])
    subprocess.run(args, cwd=workdir, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provision shared Kubernetes services.")
    projects = sorted(
        file.parent.name
        for file in PROJECT.glob("*/terragrunt.hcl")
        if not file.parent.name.startswith("_")
    )
    parser.add_argument("project", choices=["all", *projects])
    provision(parser.parse_args().project)
