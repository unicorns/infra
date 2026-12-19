import base64
import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from azure import provision as azure_provision

SHARED = Path(__file__).resolve().parents[1] / "kubernetes-shared"
with mock.patch.object(sys, "path", [str(SHARED), *sys.path]):
    import provision as kubernetes_provision


AZURE_ENV = {
    "ARM_SUBSCRIPTION_ID": "subscription",
    "ARM_CLIENT_ID": "client",
    "ARM_TENANT_ID": "tenant",
    "ARM_CLIENT_SECRET": "secret",
    "TF_TOKEN_app_terraform_io": "terraform-token",
    "AZURE_AKS_ADMIN_GROUP_OBJECT_IDS": "aks-first, aks-second",
    "AZURE_KEY_VAULT_ADMIN_OBJECT_IDS": "first, second",
}

KUBERNETES_ENV = {
    "TF_TOKEN_app_terraform_io": "token",
    "KUBE_CONFIG": "kubeconfig",
    "INGRESS_EXTERNAL_IP": "192.0.2.1",
    "PRIVATE_INGRESS_ACME_EMAIL": "ops@example.com",
    "CLOUDFLARE_ZONE_ID": "zone",
    "CLOUDFLARE_API_TOKEN": "test-token",
    "TAILSCALE_CLIENT_ID": "client",
    "TAILSCALE_AUDIENCE": "audience",
}


class AzureProvisionerTests(unittest.TestCase):
    def test_requires_all_azure_credentials(self):
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            self.assertRaisesRegex(RuntimeError, "ARM_SUBSCRIPTION_ID/AZURE_SUBSCRIPTION_ID"),
        ):
            azure_provision.get_tf_vars()

    def test_reads_credentials_and_admin_ids(self):
        with mock.patch.dict(os.environ, AZURE_ENV, clear=True):
            self.assertEqual(
                azure_provision.get_tf_vars(),
                {
                    "subscription_id": "subscription",
                    "app_client_id": "client",
                    "app_tenant_id": "tenant",
                    "app_client_secret": "secret",
                    "terraform_cloud_token": "terraform-token",
                    "aks_admin_group_object_ids": ["aks-first", "aks-second"],
                    "key_vault_admin_object_ids": ["first", "second"],
                },
            )

    def test_rejects_missing_or_empty_admin_ids_before_terraform(self):
        for name in ("AZURE_AKS_ADMIN_GROUP_OBJECT_IDS", "AZURE_KEY_VAULT_ADMIN_OBJECT_IDS"):
            for value in (None, "", " , ", "first, "):
                environment = AZURE_ENV.copy()
                del environment[name]
                if value is not None:
                    environment[name] = value
                with (
                    self.subTest(name=name, value=value),
                    mock.patch.dict(os.environ, environment, clear=True),
                    mock.patch.object(subprocess, "run") as run,
                ):
                    with self.assertRaisesRegex(RuntimeError, name):
                        azure_provision.provision()
                    run.assert_not_called()

    def test_terraform_plan_and_apply(self):
        for flags, expected in [
            ({"DRY_RUN": "1", "NO_CONFIRM": "1"}, ["plan"]),
            ({}, ["apply"]),
            ({"NO_CONFIRM": "1"}, ["apply", "-auto-approve"]),
        ]:
            with (
                self.subTest(flags=flags),
                tempfile.TemporaryDirectory() as directory,
                mock.patch.dict(os.environ, AZURE_ENV | flags, clear=True),
                mock.patch.object(azure_provision, "run_directory", return_value=Path(directory)),
                mock.patch.object(subprocess, "run") as run,
                mock.patch.object(subprocess, "check_output", return_value='{"output": 1}'),
                mock.patch.object(azure_provision, "write_stack_outputs") as write_outputs,
            ):
                azure_provision.provision()
                init, action = run.call_args_list
                self.assertIn("-lockfile=readonly", init.args[0])
                self.assertTrue(init.kwargs["check"])
                args = action.args[0]
                self.assertEqual(
                    args[2:],
                    [
                        expected[0],
                        "-lock-timeout=20m",
                        f"-var-file={directory}/terraform.tfvars.json",
                        *expected[1:],
                    ],
                )
                self.assertTrue(action.kwargs["check"])
                write_outputs.assert_called_once_with(
                    {"output": 1}, azure_provision.PROJECT.parent / "outputs"
                )

    @mock.patch.dict(os.environ, AZURE_ENV, clear=True)
    @mock.patch("subprocess.run")
    def test_writes_downstream_outputs(self, run):
        outputs = {
            "ingress_static_ip": {"value": "192.0.2.1"},
            "aks_kube_config": {"value": "kubeconfig"},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            azure_provision.write_stack_outputs(outputs, root)
            path = root / "unicorns-aks-kubeconfig"
            self.assertEqual(path.read_text(), "kubeconfig")
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(
                (path.stat().st_uid, path.stat().st_gid),
                (root.stat().st_uid, root.stat().st_gid),
            )
            run.assert_called_once()
            args = run.call_args.args[0]
            self.assertEqual(args[:3], ["kubelogin", "convert-kubeconfig", "--kubeconfig"])
            self.assertEqual(
                args[4:], ["--login", "spn", "--client-id", "client", "--tenant-id", "tenant"]
            )
            self.assertTrue(run.call_args.kwargs["check"])
            self.assertEqual(
                (root / "azure.env").read_text().splitlines(),
                ["INGRESS_EXTERNAL_IP=192.0.2.1", f"KUBE_CONFIG_PATH={path}"],
            )

    @mock.patch.dict(os.environ, AZURE_ENV, clear=True)
    @mock.patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "kubelogin"))
    def test_failed_conversion_preserves_the_existing_kubeconfig(self, run):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / "unicorns-aks-kubeconfig"
            path.write_text("previous")
            with self.assertRaises(subprocess.CalledProcessError):
                azure_provision.write_stack_outputs(
                    {
                        "ingress_static_ip": {"value": "192.0.2.1"},
                        "aks_kube_config": {"value": "unconverted"},
                    },
                    root,
                )
            self.assertEqual(path.read_text(), "previous")
            self.assertEqual(list(root.iterdir()), [path])


class KubernetesProvisionerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        for patch in (
            mock.patch.object(kubernetes_provision, "run_directory", return_value=self.directory),
            mock.patch.dict(os.environ, KUBERNETES_ENV, clear=True),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    @mock.patch("subprocess.run")
    def test_plan_all_checks_access_without_applying_the_secret(self, run):
        os.environ.update(DRY_RUN="1", NO_CONFIRM="1")
        kubernetes_provision.provision("all")
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([args[3] for args in commands[:-2]], ["get", "auth", "auth"])
        self.assertEqual(
            commands[-2:],
            [
                [
                    "terragrunt",
                    "run-all",
                    "init",
                    "--terragrunt-exclude-dir=_*",
                    "-lockfile=readonly",
                ],
                ["terragrunt", "run-all", "plan", "--terragrunt-exclude-dir=_*"],
            ],
        )
        self.assertTrue(all(call.kwargs["check"] for call in run.call_args_list))
        self.assertEqual(run.call_args.kwargs["cwd"], SHARED)
        self.assertEqual(os.environ["PROV_RUN_DIR"], str(self.directory))
        self.assertEqual(
            os.environ["TERRAGRUNT_DOWNLOAD"], str(self.directory / ".terragrunt-cache")
        )
        self.assertEqual(
            json.loads((self.directory / "terraform.tfvars.json").read_text()),
            {
                "kube_config_path": str(self.directory / "kubeconfig"),
                "ingress_external_ip": "192.0.2.1",
            },
        )
        self.assertEqual((self.directory / "kubeconfig").read_text(), "kubeconfig")
        private = self.directory / "private-ingress" / "terraform.tfvars.json"
        self.assertEqual(json.loads(private.read_text())["tailscale_audience"], "audience")
        for path in self.directory.rglob("*.json"):
            self.assertNotIn("test-token", path.read_text())

    @mock.patch("subprocess.run")
    def test_targeted_apply_only_prepares_the_selected_project(self, run):
        del os.environ["CLOUDFLARE_API_TOKEN"]
        os.environ["NO_CONFIRM"] = "true"
        kubernetes_provision.provision("system")
        self.assertEqual(
            run.call_args_list,
            [
                mock.call(
                    ["terragrunt", "init", "-lockfile=readonly"], cwd=SHARED / "system", check=True
                ),
                mock.call(
                    ["terragrunt", "apply", "--terragrunt-non-interactive", "-auto-approve"],
                    cwd=SHARED / "system",
                    check=True,
                ),
            ],
        )
        self.assertFalse((self.directory / "private-ingress").exists())

    @mock.patch("subprocess.run")
    def test_missing_public_ip_stops_before_any_changes(self, run):
        del os.environ["INGRESS_EXTERNAL_IP"]
        with self.assertRaisesRegex(RuntimeError, "INGRESS_EXTERNAL_IP"):
            kubernetes_provision.provision("all")
        run.assert_not_called()

    @mock.patch("subprocess.run")
    def test_private_only_applies_namespace_and_secret_without_a_public_ip(self, run):
        del os.environ["INGRESS_EXTERNAL_IP"]
        run.return_value.returncode = 0
        kubernetes_provision.provision("private-ingress")
        namespace, secret, init, apply = run.call_args_list
        self.assertEqual(namespace.args[0][-1], str(SHARED / "private-ingress" / "namespace.yaml"))
        self.assertEqual(json.loads(secret.kwargs["input"])["kind"], "Secret")
        self.assertNotIn("test-token", str(secret.args))
        self.assertEqual(init.kwargs["cwd"], SHARED / "private-ingress")
        self.assertEqual(apply.args[0], ["terragrunt", "apply"])

    @mock.patch("subprocess.run")
    def test_gateway_checksum_tracks_the_applied_token_and_matches_the_plan(self, run):
        run.return_value.returncode = 0
        path = self.directory / "private-ingress" / "terraform.tfvars.json"
        for token in ("first-token", "rotated-token"):
            os.environ["CLOUDFLARE_API_TOKEN"] = token
            os.environ["DRY_RUN"] = "1"
            kubernetes_provision.provision("private-ingress")
            plan = path.read_text()
            del os.environ["DRY_RUN"]
            kubernetes_provision.provision("private-ingress")
            self.assertEqual(path.read_text(), plan)

            secret = json.loads(run.call_args_list[-3].kwargs["input"])
            encoded = secret["data"]["api-token"]
            applied = base64.b64decode(encoded)
            self.assertEqual(applied, token.encode())
            self.assertEqual(
                json.loads(plan)["cloudflare_token_sha256"],
                hashlib.sha256(applied).hexdigest(),
            )
            self.assertNotIn(token, plan)
            self.assertNotIn(encoded, plan)

    @mock.patch("subprocess.run")
    def test_failed_init_prevents_apply(self, run):
        run.side_effect = subprocess.CalledProcessError(1, "terragrunt")
        with self.assertRaises(subprocess.CalledProcessError):
            kubernetes_provision.provision("kube-state-metrics")
        run.assert_called_once_with(
            ["terragrunt", "init", "-lockfile=readonly"],
            cwd=SHARED / "kube-state-metrics",
            check=True,
        )


class TerraformOutputTests(unittest.TestCase):
    def test_accepts_one_json_object_after_diagnostics(self):
        self.assertEqual(azure_provision.parse_outputs('diagnostic\n{"value": 1}\n'), {"value": 1})

    def test_rejects_ambiguous_json_objects(self):
        with self.assertRaisesRegex(RuntimeError, "exactly one JSON object"):
            azure_provision.parse_outputs('{"first": 1}\n{"second": 2}')

    def test_rejects_missing_output(self):
        with self.assertRaisesRegex(RuntimeError, "missing its JSON object"):
            azure_provision.parse_outputs("diagnostics only")


if __name__ == "__main__":
    unittest.main()
