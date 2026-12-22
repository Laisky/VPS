"""Host-local TLS failure controls using synthetic bytes and mocked commands only."""

import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/observability"))
import renew_tls as tls

SENTINEL = "synthetic-private-key-never-output"


class TLSRenewalTests(unittest.TestCase):
    """TLSRenewalTests prevent unsafe installation, broad restart and secret output."""

    def fixture(self, root):
        """fixture creates only private synthetic certificate/key bytes in an isolated root."""
        secrets = root / "secrets"
        secrets.mkdir(mode=0o700)
        state = root / "state"
        state.mkdir(mode=0o700)
        tls.write_private(secrets / "edge.crt", b"old-certificate")
        tls.write_private(secrets / "edge.key", b"old-key")
        tls.write_private(secrets / "ca.crt", b"approved-mounted-ca")
        return state

    def transaction(self, root, state):
        """transaction returns one synthetic verified-generation journal for install/retry tests."""
        generation = state / ("generation-" + "a" * 32)
        generation.mkdir(mode=0o700)
        for name, contents in (
            ("old.crt", b"old-certificate"),
            ("old.key", b"old-key"),
            ("new.crt", b"new-certificate"),
            ("new.key", b"new-key"),
        ):
            tls.write_private(generation / name, contents)
        value = {
            "version": 1,
            "role": "edge",
            "generation": generation.name,
            "phase": "prepared",
            "old": tls.fingerprints("edge", generation, "old"),
            "new": tls.fingerprints("edge", generation, "new"),
        }
        tls.journal(value)
        return value, generation

    def test_check_only_never_invokes_generation_or_docker(self):
        """test_check_only_never_invokes_generation_or_docker enforces a read-only entrypoint."""
        with patch.object(
            tls.socket, "gethostname", return_value="b1.laisky.com"
        ), patch.object(tls.os, "getuid", return_value=1000), patch.object(
            tls, "private_directory"
        ), patch.object(
            tls, "verify_pair"
        ) as verify, patch.object(
            tls.Path, "exists", return_value=False
        ), patch.object(
            tls, "obtain_pair"
        ) as obtain, patch.object(
            tls, "observation_container"
        ) as docker:
            self.assertEqual(tls.operate("edge")["status"], "checked")
            verify.assert_called_once_with(
                "edge", tls.ROOT / "secrets/edge.crt", tls.ROOT / "secrets/edge.key"
            )
            obtain.assert_not_called()
            docker.assert_not_called()

    def test_wrong_host_refuses_all_operations(self):
        """test_wrong_host_refuses_all_operations keeps each certificate on its approved node."""
        with patch.object(
            tls.socket, "gethostname", return_value="home2"
        ), patch.object(tls.os, "getuid", return_value=1000), patch.object(
            tls, "run"
        ) as run:
            with self.assertRaises(ValueError):
                tls.operate("edge", True)
            run.assert_not_called()

    def test_not_due_and_pending_checks_never_generate(self):
        """test_not_due_and_pending_checks_never_generate enforces the 30-day threshold and incomplete-install stop."""
        with patch.object(tls.socket, "gethostname", return_value="b1"), patch.object(
            tls.os, "getuid", return_value=1000
        ), patch.object(tls, "private_directory"), patch.object(
            tls, "verify_pair"
        ), patch.object(
            tls, "lock_state", return_value=contextlib.nullcontext()
        ), patch.object(
            tls.Path, "exists", return_value=False
        ), patch.object(
            tls, "has_validity", return_value=True
        ) as validity, patch.object(
            tls, "prepare_transaction"
        ) as prepare:
            self.assertEqual(tls.operate("edge", True)["status"], "renewal_not_due")
            validity.assert_called_once_with(tls.ROOT / "secrets/edge.crt", 30)
            prepare.assert_not_called()
        with patch.object(tls.socket, "gethostname", return_value="b1"), patch.object(
            tls.os, "getuid", return_value=1000
        ), patch.object(tls, "private_directory"), patch.object(
            tls.Path, "exists", return_value=True
        ), patch.object(
            tls, "verify_pair"
        ) as verify:
            with self.assertRaises(ValueError):
                tls.operate("edge")
            verify.assert_not_called()

    def test_certificate_checks_san_chain_key_and_expiry(self):
        """test_certificate_checks_san_chain_key_and_expiry exercises all required validation commands."""
        dns = tls.ROLES["edge"][1]
        for failure in ("none", "san", "chain", "key", "expiry"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                self.fixture(root)
                calls = []

                def run(args, **kwargs):
                    """run supplies synthetic public command output and targeted validation failure."""
                    calls.append(args)
                    if "-ext" in args:
                        name = "wrong.example" if failure == "san" else dns
                        return subprocess.CompletedProcess(
                            args, 0, ("DNS:" + name).encode()
                        )
                    if "verify" in args:
                        if failure == "chain":
                            raise ValueError(SENTINEL)
                        self.assertIn("-untrusted", args)
                        self.assertIn(
                            args[args.index("-CAfile") + 1],
                            (tls.OS_CA, root / "secrets/ca.crt"),
                        )
                        self.assertIn("-verify_hostname", args)
                        return subprocess.CompletedProcess(args, 0, b"ok")
                    if "pkey" in args:
                        return subprocess.CompletedProcess(
                            args, 0, b"mismatch" if failure == "key" else b"public-key"
                        )
                    if "-checkend" in args:
                        self.assertEqual(args[-1], str(7 * 86400))
                        return subprocess.CompletedProcess(
                            args, 1 if failure == "expiry" else 0, b""
                        )
                    return subprocess.CompletedProcess(args, 0, b"public-key")

                with patch.object(tls, "ROOT", root), patch.object(
                    tls, "run", side_effect=run
                ):
                    if failure == "none":
                        tls.verify_pair(
                            "edge", root / "secrets/edge.crt", root / "secrets/edge.key"
                        )
                        self.assertEqual(len(calls), 6)
                    else:
                        with self.assertRaises(ValueError):
                            tls.verify_pair(
                                "edge",
                                root / "secrets/edge.crt",
                                root / "secrets/edge.key",
                            )

    def test_private_key_permissions_symlink_and_foreign_owner_refused(self):
        """test_private_key_permissions_symlink_and_foreign_owner_refused enforces local key privacy."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            key = root / "secrets/edge.key"
            key.chmod(0o640)
            with self.assertRaises(ValueError):
                tls.private_file(key, key=True)
            key.chmod(0o600)
            with patch.object(
                tls.os, "getuid", return_value=os.getuid() + 1
            ), self.assertRaises(ValueError):
                tls.private_file(key, key=True)
            linked = key.with_name("link.key")
            linked.symlink_to(key)
            with self.assertRaises(OSError):
                tls.private_file(linked, key=True)

    def test_commands_suppress_secret_failure_output(self):
        """test_commands_suppress_secret_failure_output covers timeout and command errors."""
        for outcome in (
            subprocess.CompletedProcess([], 1, SENTINEL, SENTINEL),
            subprocess.TimeoutExpired("fake", 1, output=SENTINEL),
        ):
            kwargs = (
                {"side_effect": outcome}
                if isinstance(outcome, Exception)
                else {"return_value": outcome}
            )
            with patch.object(tls.subprocess, "run", **kwargs), self.assertRaises(
                ValueError
            ) as error:
                tls.run(["fake"])
            self.assertNotIn(SENTINEL, str(error.exception))

    def test_obtain_uses_only_fixed_domain_and_local_files_without_stdout_keys(self):
        """test_obtain_uses_only_fixed_domain_and_local_files_without_stdout_keys validates prepared sudo scope."""
        with tempfile.TemporaryDirectory() as directory:
            generation = Path(directory)
            calls = []

            def run(args, **kwargs):
                """run emulates local output files without generating a real key or using sudo."""
                calls.append(args)
                if "/usr/bin/tailscale" in args:
                    tls.write_private(generation / "new.crt", b"synthetic-cert")
                    tls.write_private(generation / "new.key", b"synthetic-key")
                return subprocess.CompletedProcess(args, 0, b"")

            with patch.object(tls, "run", side_effect=run), patch.object(
                tls, "verify_pair"
            ) as verify:
                tls.obtain_pair("gateway", generation)
                verify.assert_called_once_with(
                    "gateway", generation / "new.crt", generation / "new.key"
                )
            self.assertEqual(calls[0][-1], "home2.snake-carp.ts.net")
            self.assertIn("--min-validity=720h", calls[0])
            self.assertNotIn("-", calls[0])
            self.assertEqual(
                calls[1][0:5],
                [
                    "/usr/bin/sudo",
                    "-n",
                    "/usr/bin/chown",
                    "--no-dereference",
                    "1000:1000",
                ],
            )
            self.assertEqual(
                calls[1][-2:], [generation / "new.crt", generation / "new.key"]
            )
            self.assertEqual((generation / "new.key").stat().st_mode & 0o777, 0o600)

    def test_generation_or_validation_failure_preserves_existing_pair(self):
        """test_generation_or_validation_failure_preserves_existing_pair refuses unverified replacements."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = self.fixture(root)
            with patch.object(tls, "ROOT", root), patch.object(
                tls, "STATE", state
            ), patch.object(tls, "obtain_pair", side_effect=ValueError(SENTINEL)):
                with self.assertRaises(ValueError):
                    tls.prepare_transaction("edge")
            self.assertEqual((root / "secrets/edge.key").read_bytes(), b"old-key")
            self.assertEqual(
                (root / "secrets/edge.crt").read_bytes(), b"old-certificate"
            )
            self.assertFalse((state / "pending.json").exists())
            self.assertEqual(
                next(state.glob("generation-*")).joinpath("old.key").read_bytes(),
                b"old-key",
            )

    def test_partial_install_is_resumable_and_keeps_old_generation(self):
        """test_partial_install_is_resumable_and_keeps_old_generation retries only recognized pair states."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = self.fixture(root)
            with patch.object(tls, "ROOT", root), patch.object(tls, "STATE", state):
                value, generation = self.transaction(root, state)
                original = tls.write_private

                def fail_cert(path, contents, replace=False):
                    """fail_cert simulates a crash after only the new key reached its existing path."""
                    if path == root / "secrets/edge.crt":
                        raise OSError(SENTINEL)
                    original(path, contents, replace)

                with patch.object(tls, "verify_pair"), patch.object(
                    tls, "observation_container", return_value=None
                ), patch.object(tls, "restart_observation") as restart, patch.object(
                    tls, "write_private", side_effect=fail_cert
                ):
                    with self.assertRaises(OSError):
                        tls.complete_transaction("edge", value)
                    restart.assert_not_called()
                self.assertEqual((root / "secrets/edge.key").read_bytes(), b"new-key")
                self.assertEqual(
                    (root / "secrets/edge.crt").read_bytes(), b"old-certificate"
                )
                with patch.object(tls, "verify_pair"), patch.object(
                    tls, "observation_container", return_value=None
                ), patch.object(tls, "restart_observation"):
                    self.assertTrue(tls.complete_transaction("edge", value)["passed"])
                self.assertFalse((state / "pending.json").exists())
                self.assertTrue((generation / "completed.json").exists())
                self.assertEqual((generation / "old.key").read_bytes(), b"old-key")

    def test_unrecognized_change_or_restart_failure_cannot_discard_journal(self):
        """test_unrecognized_change_or_restart_failure_cannot_discard_journal keeps attended recovery evidence."""
        for failure in ("changed", "restart"):
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                state = self.fixture(root)
                with patch.object(tls, "ROOT", root), patch.object(tls, "STATE", state):
                    value, generation = self.transaction(root, state)
                    if failure == "changed":
                        tls.write_private(
                            root / "secrets/edge.key", b"unknown-key", replace=True
                        )
                    with patch.object(tls, "verify_pair"), patch.object(
                        tls, "observation_container", return_value="a" * 64
                    ), patch.object(
                        tls, "restart_observation", side_effect=ValueError(SENTINEL)
                    ):
                        with self.assertRaises(ValueError):
                            tls.complete_transaction("edge", value)
                    self.assertTrue((state / "pending.json").exists())
                    self.assertFalse((generation / "completed.json").exists())

    def test_os_trusted_but_mounted_ca_rejected_pair_never_installs(self):
        """test_os_trusted_but_mounted_ca_rejected_pair_never_installs preserves the client trust invariant."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = self.fixture(root)
            with patch.object(tls, "ROOT", root), patch.object(tls, "STATE", state):
                value, generation = self.transaction(root, state)
                calls = []

                def run(args, **kwargs):
                    """run accepts OS trust but rejects the unchanged client CA without real crypto or keys."""
                    calls.append(args)
                    if "-ext" in args:
                        return subprocess.CompletedProcess(
                            args, 0, b"DNS:b1.snake-carp.ts.net"
                        )
                    if "verify" in args and root / "secrets/ca.crt" in args:
                        raise ValueError(SENTINEL)
                    return subprocess.CompletedProcess(args, 0, b"ok")

                with patch.object(tls, "run", side_effect=run), patch.object(
                    tls, "write_private"
                ) as write, patch.object(
                    tls, "restart_observation"
                ) as restart, self.assertRaises(
                    ValueError
                ):
                    tls.complete_transaction("edge", value)
                write.assert_not_called()
                restart.assert_not_called()
                self.assertEqual(
                    [
                        args[args.index("-CAfile") + 1]
                        for args in calls
                        if "verify" in args
                    ],
                    [tls.OS_CA, root / "secrets/ca.crt"],
                )
                self.assertEqual((root / "secrets/edge.key").read_bytes(), b"old-key")
                self.assertEqual(
                    (root / "secrets/ca.crt").read_bytes(), b"approved-mounted-ca"
                )

    def test_served_address_uses_explicit_tailscale_publications(self):
        with patch.object(tls, "run") as command:
            self.assertEqual(
                tls.served_address("edge", "observability-qualification"),
                "100.122.41.16",
            )
            self.assertEqual(tls.served_address("gateway"), "100.69.166.78")
        command.assert_not_called()
        self.assertEqual(tls.ROLES["edge"][3], 14319)
        self.assertEqual(tls.ROLES["gateway"][3], 14318)

    def test_served_tls_uses_unchanged_mounted_ca(self):
        """test_served_tls_uses_unchanged_mounted_ca mirrors the actual clients' trust source."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            with patch.object(tls, "ROOT", root), patch.object(
                tls, "run", return_value=subprocess.CompletedProcess([], 0, b"leaf-der")
            ), patch.object(tls.ssl, "create_default_context") as create, patch.object(
                tls.socket, "create_connection"
            ), patch.object(
                tls, "served_address", return_value="100.122.41.16"
            ):
                served = (
                    create.return_value.wrap_socket.return_value.__enter__.return_value
                )
                served.getpeercert.return_value = b"leaf-der"
                tls.verify_served("edge", root / "secrets/edge.crt")
                create.assert_called_once_with(cafile=str(root / "secrets/ca.crt"))

    def test_malformed_journal_fingerprints_stop_before_reads_or_writes(self):
        """test_malformed_journal_fingerprints_stop_before_reads_or_writes rejects malformed recovery shape."""
        valid = {
            "version": 1,
            "role": "edge",
            "generation": "generation-" + "a" * 32,
            "phase": "prepared",
            "old": ["b" * 64, "c" * 64],
            "new": ["d" * 64, "e" * 64],
        }
        for name in ("old", "new"):
            for invalid in (
                None,
                SENTINEL,
                [],
                ["a" * 64],
                ["a" * 64] * 3,
                ["bad", "b" * 64],
                [1, "b" * 64],
            ):
                changed = dict(valid)
                changed[name] = invalid
                with patch.object(tls, "verify_pair") as verify, patch.object(
                    tls, "write_private"
                ) as write, self.assertRaises(ValueError) as error:
                    tls.complete_transaction("edge", changed)
                self.assertEqual(
                    str(error.exception), "TLS partial-install fingerprints are invalid"
                )
                verify.assert_not_called()
                write.assert_not_called()

    def test_restart_scope_is_exact_local_observation_service(self):
        """test_restart_scope_is_exact_local_observation_service refuses wrong labels/mounts before restart."""
        identity = "a" * 64
        item = {
            "Id": identity,
            "Config": {
                "User": "1000:1000",
                "Labels": {
                    "com.docker.compose.project": "observability",
                    "com.docker.compose.service": "edge",
                },
            },
            "State": {"Running": True, "OOMKilled": False},
            "Mounts": [
                {
                    "Type": "bind",
                    "Source": str(tls.ROOT / "secrets"),
                    "Destination": "/run/observability",
                    "RW": False,
                }
            ],
        }
        for wrong in (False, True):
            if wrong:
                item["Config"]["Labels"]["com.docker.compose.service"] = "oneapi"
            results = [
                subprocess.CompletedProcess([], 0, identity.encode()),
                subprocess.CompletedProcess([], 0, json.dumps(item).encode()),
            ]
            with patch.object(tls, "run", side_effect=results) as run:
                if wrong:
                    with self.assertRaises(ValueError):
                        tls.observation_container("edge")
                else:
                    self.assertEqual(tls.observation_container("edge"), identity)
                for call in run.call_args_list:
                    self.assertEqual(
                        call.args[0][:3], ["/usr/bin/docker", "--host", tls.SOCKET]
                    )

    def test_main_emits_only_fixed_suppressed_failure(self):
        """test_main_emits_only_fixed_suppressed_failure keeps private exception values out of cron logs."""
        output, errors = io.StringIO(), io.StringIO()
        original_umask = os.umask(0o077)
        try:
            with patch.object(
                sys, "argv", ["renew_tls.py", "--role", "edge", "--renew"]
            ), patch.object(
                tls, "operate", side_effect=ValueError(SENTINEL)
            ), contextlib.redirect_stdout(
                output
            ), contextlib.redirect_stderr(
                errors
            ):
                self.assertEqual(tls.main(), 2)
        finally:
            os.umask(original_umask)
        self.assertNotIn(SENTINEL, output.getvalue() + errors.getvalue())
        self.assertTrue(errors.getvalue().startswith("STOP:"))


class ProjectSelectionTests(unittest.TestCase):
    def test_actual_project_selection_and_wrong_project_rejection(self):
        identity = "a" * 64
        item = {
            "Id": identity,
            "Config": {
                "User": "1000:1000",
                "Labels": {
                    "com.docker.compose.project": "observability-qualification",
                    "com.docker.compose.service": "gateway",
                },
            },
            "State": {"Running": True, "OOMKilled": False},
            "Mounts": [
                {
                    "Type": "bind",
                    "Source": str(tls.ROOT / "secrets"),
                    "Destination": "/run/observability",
                    "RW": False,
                }
            ],
        }
        results = [
            subprocess.CompletedProcess([], 0, identity.encode()),
            subprocess.CompletedProcess([], 0, json.dumps(item).encode()),
        ]
        with patch.object(tls, "run", side_effect=results) as run:
            self.assertEqual(
                tls.observation_container("gateway", "observability-qualification"),
                identity,
            )
            self.assertIn(
                "label=com.docker.compose.project=observability-qualification",
                run.call_args_list[0].args[0],
            )
        with patch.object(tls, "run", side_effect=results), self.assertRaises(
            ValueError
        ):
            tls.observation_container("gateway", "observability")
        with patch.object(tls, "run") as run, self.assertRaises(ValueError):
            tls.observation_container("edge", "vps")
        run.assert_not_called()

    def test_partial_transaction_cannot_switch_project(self):
        value = {
            "version": 1,
            "role": "edge",
            "project": "observability-qualification",
            "generation": "generation-" + "a" * 32,
            "phase": "prepared",
            "old": ["b" * 64, "c" * 64],
            "new": ["d" * 64, "e" * 64],
        }
        with patch.object(tls, "verify_pair") as verify, patch.object(
            tls, "write_private"
        ) as write, self.assertRaises(ValueError):
            tls.complete_transaction("edge", value, "observability")
        verify.assert_not_called()
        write.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
