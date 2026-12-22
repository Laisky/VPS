"""Production Home renewal: exact scope, no traffic interruption, rollback."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, MagicMock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts/observability"))
import renew_tls as tls


class HomeGatewayRenewTests(unittest.TestCase):
    identity = "a" * 64

    def metadata(self, root, service="observability-gateway", project="vps", running=True):
        return {"Id": self.identity,
                "Config": {"Labels": {"com.docker.compose.project": project,
                                      "com.docker.compose.service": service}, "User": "1000:1000"},
                "State": {"Running": running, "OOMKilled": False},
                "Mounts": [{"Type": "bind", "Source": str(root / "secrets"),
                            "Destination": "/run/observability", "RW": False}]}

    def test_cli_clear_safe_authority_and_active_client_errors(self):
        import io
        for error, expected in (
            (tls.CertificateAuthorityUnavailable("unused detail"), "not currently authorized; no issuance attempted"),
            (tls.ActiveGatewayClients("unused detail"), "active clients; renewal deferred"),
        ):
            with patch.object(tls,"operate",side_effect=error),patch.object(tls.sys,"argv",["renew_tls.py","--role","gateway","--project","vps","--renew"]),patch.object(tls.sys,"stderr",new_callable=io.StringIO) as out:
                self.assertEqual(tls.main(),2)
                self.assertIn(expected,out.getvalue())
                self.assertNotIn("unused detail",out.getvalue())

    def test_production_check_only_validates_live_target_and_authority_no_mutation(self):
        with patch.object(tls.socket,"gethostname",return_value="home2"),patch.object(tls.os,"getuid",return_value=1000),patch.object(
            tls,"private_directory"),patch.object(tls.Path,"exists",return_value=False),patch.object(
            tls,"observation_container",return_value=self.identity),patch.object(tls,"verify_pair"),patch.object(
            tls,"verify_served"),patch.object(tls,"production_gateway_http"),patch.object(
            tls,"production_gateway_authority"),patch.object(tls,"has_validity",return_value=False),patch.object(
            tls,"prepare_transaction") as prepare,patch.object(tls,"restart_observation") as restart:
            self.assertTrue(tls.operate("gateway",False,"vps")["renewal_due"])
            prepare.assert_not_called()
            restart.assert_not_called()

    def test_exact_vps_service_and_refuse_other_target(self):
        root = Path("/synthetic")
        for service, project, running, ok in (
            ("observability-gateway", "vps", True, True),
            ("gateway", "observability-qualification", True, False),
            ("observability-gateway", "vps", False, False),
        ):
            calls = []
            def run(args, **kwargs):
                calls.append(args)
                stdout = (self.identity.encode() if "ps" in args else
                          json.dumps(self.metadata(root, service, project, running)).encode())
                return subprocess.CompletedProcess(args, 0, stdout)
            with patch.object(tls, "ROOT", root), patch.object(tls, "run", side_effect=run):
                if ok:
                    self.assertEqual(tls.observation_container("gateway", "vps"), self.identity)
                else:
                    with self.assertRaises(ValueError):
                        tls.observation_container("gateway", "vps")
                self.assertIn("label=com.docker.compose.service=observability-gateway", calls[0])
        with patch.object(tls, "run", return_value=subprocess.CompletedProcess([], 0, b"")):
            with self.assertRaises(ValueError):
                tls.observation_container("gateway", "vps")
        with patch.object(tls, "run") as run:
            with self.assertRaises(ValueError):
                tls.observation_container("edge", "vps")
            run.assert_not_called()

    def test_generation_refused_before_creating_any_files_when_busy_or_wrong_target(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for failure in ("target", "busy"):
                with patch.object(tls, "ROOT", root), patch.object(tls, "STATE", root), patch.object(
                    tls, "observation_container", side_effect=ValueError("wrong") if failure=="target" else None,
                    return_value=self.identity
                ), patch.object(tls, "production_gateway_authority"), patch.object(tls, "verify_served"), patch.object(tls, "production_gateway_http"), patch.object(
                    tls, "production_gateway_idle", side_effect=ValueError("busy")
                ), patch.object(tls, "obtain_pair") as obtain:
                    with self.assertRaises(ValueError):
                        tls.prepare_transaction("gateway", "vps")
                    obtain.assert_not_called()
                    self.assertEqual(list(root.iterdir()), [])

    def test_existing_certificate_authority_must_explicitly_allow_home_domain(self):
        dns = tls.ROLES["gateway"][1]
        for domains, allowed in (([], False), (["other.example"], False), ([dns], True)):
            value = {"BackendState":"Running","Self":{"DNSName":dns+"."},"CertDomains":domains}
            with patch.object(tls,"run",return_value=subprocess.CompletedProcess([],0,json.dumps(value).encode())):
                if allowed:
                    tls.production_gateway_authority()
                else:
                    with self.assertRaises(ValueError):
                        tls.production_gateway_authority()
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            with patch.object(tls,"ROOT",root),patch.object(tls,"STATE",root),patch.object(
                tls,"observation_container",return_value=self.identity),patch.object(
                tls,"production_gateway_authority",side_effect=ValueError("not authorized")),patch.object(
                tls,"obtain_pair") as obtain:
                with self.assertRaises(ValueError):
                    tls.prepare_transaction("gateway","vps")
                self.assertEqual(list(root.iterdir()),[])
                obtain.assert_not_called()

    def test_actual_network_namespace_active_connection_holds(self):
        calls=[]
        def run(args, **kwargs):
            calls.append(args)
            data=b"12345" if "inspect" in args else (b"ESTABLISHED" if "/usr/bin/nsenter" in args else b"")
            return subprocess.CompletedProcess(args,0,data)
        with patch.object(tls, "observation_container", return_value=self.identity), patch.object(tls, "run",side_effect=run):
            with self.assertRaises(ValueError):
                tls.production_gateway_idle(self.identity, samples=1)
        self.assertTrue(any("/usr/bin/nsenter" in args and "12345" in args and "( sport = :4318 )" in args for args in calls))
        self.assertTrue(any("( sport = :14318 )" in args for args in calls))

    def test_auth_negative_and_positive_are_both_required(self):
        for results in ([401,200],[200,200],[401,403]):
            conn=MagicMock()
            conn.getresponse.side_effect=[MagicMock(status=n) for n in results]
            with patch.object(tls, "observation_container", return_value=self.identity), patch.object(
                tls, "run", return_value=subprocess.CompletedProcess([],0,b'["HOME_TOKEN=fixture"]')
            ), patch.object(tls.ssl,"create_default_context"), patch.object(tls.http.client,"HTTPSConnection", return_value=conn):
                if results==[401,200]:
                    tls.production_gateway_http(self.identity)
                    self.assertNotIn("Authorization",conn.request.call_args_list[0].kwargs["headers"])
                    self.assertEqual(conn.request.call_args_list[1].kwargs["headers"]["Authorization"],"Bearer fixture")
                else:
                    with self.assertRaises(ValueError):
                        tls.production_gateway_http(self.identity)

    def fixture(self,root):
        secrets=root/"secrets";secrets.mkdir(mode=0o700)
        state=root/"state";state.mkdir(mode=0o700)
        gen=state/("generation-"+"a"*32);gen.mkdir(mode=0o700)
        for path,content in ((secrets/"home.crt",b"old cert"),(secrets/"home.key",b"old key"),
                             (gen/"old.crt",b"old cert"),(gen/"old.key",b"old key"),
                             (gen/"new.crt",b"new cert"),(gen/"new.key",b"new key")):
            tls.write_private(path,content)
        v={"version":1,"role":"gateway","project":"vps","generation":gen.name,
           "phase":"prepared","identity":self.identity,
           "old":tls.fingerprints("gateway",gen,"old"),"new":tls.fingerprints("gateway",gen,"new")}
        (state/"pending.json").write_text(json.dumps(v))
        return secrets,state,gen,v

    def test_pending_present_but_busy_or_changed_identity_does_not_write(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);secrets,state,gen,v=self.fixture(root)
            for identity in (self.identity,"b"*64):
                with patch.object(tls,"ROOT",root),patch.object(tls,"STATE",state),patch.object(tls,"verify_pair"),patch.object(
                    tls,"observation_container",return_value=identity),patch.object(
                    tls,"production_gateway_idle",side_effect=ValueError("busy")),patch.object(tls,"restart_observation") as restart:
                    with self.assertRaises(ValueError):
                        tls.complete_transaction("gateway",v,"vps")
                    restart.assert_not_called()
                    self.assertEqual((secrets/"home.crt").read_bytes(),b"old cert")
                    self.assertEqual((secrets/"home.key").read_bytes(),b"old key")
                    self.assertTrue((state/"pending.json").exists())

    def test_failed_production_acceptance_restores_verified_old_pair_and_audit(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);secrets,state,gen,v=self.fixture(root)
            with patch.object(tls,"ROOT",root),patch.object(tls,"STATE",state),patch.object(tls,"verify_pair"),patch.object(
                tls,"observation_container",return_value=self.identity),patch.object(tls,"production_gateway_idle"),patch.object(
                tls,"restart_observation",side_effect=[ValueError("new TLS bad"),None]) as restart:
                with self.assertRaisesRegex(ValueError,"rolled back"):
                    tls.complete_transaction("gateway",v,"vps")
                self.assertEqual(restart.call_count,2)
                self.assertTrue(all(call.args[1]==self.identity for call in restart.call_args_list))
            self.assertEqual((secrets/"home.crt").read_bytes(),b"old cert")
            self.assertEqual((secrets/"home.key").read_bytes(),b"old key")
            self.assertTrue((gen/"rolled-back.json").exists())
            self.assertFalse((state/"pending.json").exists())
            self.assertEqual((gen/"new.key").read_bytes(),b"new key")

    def test_successful_production_acceptance_commits_new_pair(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);secrets,state,gen,v=self.fixture(root)
            with patch.object(tls,"ROOT",root),patch.object(tls,"STATE",state),patch.object(tls,"verify_pair"),patch.object(
                tls,"observation_container",return_value=self.identity),patch.object(tls,"production_gateway_idle"),patch.object(
                tls,"restart_observation") as restart:
                self.assertTrue(tls.complete_transaction("gateway",v,"vps")["passed"])
                restart.assert_called_once()
            self.assertEqual((secrets/"home.crt").read_bytes(),b"new cert")
            self.assertEqual((secrets/"home.key").read_bytes(),b"new key")
            self.assertTrue((gen/"completed.json").exists())
            self.assertFalse((state/"pending.json").exists())


if __name__ == "__main__":
    unittest.main()
