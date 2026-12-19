#!/usr/bin/env python3

import argparse
import json
import os
import subprocess
import tempfile
from pathlib import Path

from common.utils import get_env_value, run_directory, write_vars

PROJECT = Path(__file__).resolve().parent

ENV_TF_VARS = {
    "subscription_id": ("ARM_SUBSCRIPTION_ID", "AZURE_SUBSCRIPTION_ID"),
    "app_client_id": ("ARM_CLIENT_ID", "AZURE_CLIENT_ID"),
    "app_tenant_id": ("ARM_TENANT_ID", "AZURE_TENANT_ID"),
    "app_client_secret": ("ARM_CLIENT_SECRET", "AZURE_CLIENT_SECRET"),
    "terraform_cloud_token": ("TF_TOKEN_app_terraform_io",),
}


def admin_ids(*names):
    value = get_env_value(*names)
    if value is None:
        raise RuntimeError(f"Missing required administrator IDs: {names[0]}")
    ids = [item.strip() for item in value.split(",")]
    if not all(ids):
        raise RuntimeError(f"Empty administrator ID in {names[0]}")
    return ids


def get_tf_vars():
    variables = {
        tf_name: value
        for tf_name, env_names in ENV_TF_VARS.items()
        if (value := get_env_value(*env_names))
    }

    missing = [name for name in ENV_TF_VARS if name not in variables]
    if missing:
        required = ["/".join(ENV_TF_VARS[name]) for name in missing]
        raise RuntimeError("Missing required Azure credentials: " + ", ".join(required))

    variables["aks_admin_group_object_ids"] = admin_ids("AZURE_AKS_ADMIN_GROUP_OBJECT_IDS")
    variables["key_vault_admin_object_ids"] = admin_ids(
        "AZURE_KEY_VAULT_ADMIN_OBJECT_IDS", "KEY_VAULT_ADMIN_OBJECT_IDS"
    )
    return variables


def require_output(outputs: dict, name: str):
    output = outputs.get(name)
    if not isinstance(output, dict) or output.get("value") in (None, ""):
        raise RuntimeError(f"Missing required Azure Terraform output: {name}")

    return output["value"]


def write_stack_outputs(outputs: dict, directory: Path):
    client_id = get_env_value("ARM_CLIENT_ID", "AZURE_CLIENT_ID")
    tenant_id = get_env_value("ARM_TENANT_ID", "AZURE_TENANT_ID")
    if not client_id or not tenant_id:
        raise RuntimeError("Missing Azure client or tenant ID for AKS kubeconfig")

    ip = require_output(outputs, "ingress_static_ip")
    kubeconfig = require_output(outputs, "aks_kube_config")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / "unicorns-aks-kubeconfig"
    with tempfile.TemporaryDirectory(dir=directory) as temporary:
        path = Path(temporary) / destination.name
        path.write_text(kubeconfig)
        subprocess.run(
            [
                "kubelogin",
                "convert-kubeconfig",
                "--kubeconfig",
                str(path),
                "--login",
                "spn",
                "--client-id",
                client_id,
                "--tenant-id",
                tenant_id,
            ],
            check=True,
        )
        owner = directory.stat()
        os.chown(path, owner.st_uid, owner.st_gid)
        path.chmod(0o600)
        path.replace(destination)
    (directory / "azure.env").write_text(
        f"INGRESS_EXTERNAL_IP={ip}\nKUBE_CONFIG_PATH={destination}\n"
    )


def parse_outputs(stdout: str):
    # Terraform 1.8 can prefix the JSON object with diagnostics (hashicorp/terraform#35159).
    start = stdout.find("{")
    if start == -1:
        raise RuntimeError("Terraform output is missing its JSON object.")
    try:
        return json.loads(stdout[start:])
    except json.JSONDecodeError as error:
        raise RuntimeError("Terraform output did not contain exactly one JSON object.") from error


def provision():
    variables = get_tf_vars()
    directory = run_directory(PROJECT)
    os.environ["TF_DATA_DIR"] = str(directory / ".terraform")
    var_file = write_vars(directory, variables)
    terraform = ["terraform", f"-chdir={PROJECT}"]
    lock = "-lock-timeout=20m"
    subprocess.run([*terraform, "init", lock, "-lockfile=readonly"], check=True)

    command = "plan" if os.environ.get("DRY_RUN") else "apply"
    args = [*terraform, command, lock, f"-var-file={var_file}"]
    if command == "apply" and os.environ.get("NO_CONFIRM"):
        args.append("-auto-approve")
    subprocess.run(args, check=True)
    output = subprocess.check_output([*terraform, "output", "-json"], text=True)
    write_stack_outputs(parse_outputs(output), PROJECT.parent / "outputs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Provision Azure infrastructure.")
    parser.add_argument("project", choices=["all"])
    parser.parse_args()
    provision()
