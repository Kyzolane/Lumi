"""Isolated checks with real GnuPG/SQLite, synthetic data and a fake Docker boundary."""
import json
import ast
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import lumi


class MigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.target = self.base / "new"
        self.target.mkdir()
        self.archive = self.base / "test.lumi.gpg"
        self.secret = "test-only migration passphrase"
        self.names = {s: s for s in lumi.MOUNTS}
        self.roots = {s: self.base / s for s in self.names}
        self.ids = {}
        self.calls = []
        self.running = False
        for root in self.roots.values():
            root.mkdir()
        a, b = self.roots.values()
        (a / "plugins" / "newer-than-git").mkdir(parents=True)
        (a / "bin").mkdir()
        (a / "bin/agy").write_bytes(b"sample")
        (a / "bin/agy").chmod(0o755)
        (a / "bin/link").symlink_to("agy")
        (a / "plugin_data").mkdir()
        (a / "cmd_config.json").write_text(json.dumps({"platform": [
            dict(type="aiocqhttp", ws_reverse_host="0.0.0.0", ws_reverse_port=6199,
                 ws_reverse_token="synthetic-pair")]}))
        (b / "auth_token.txt").write_text("synthetic-login")
        for db in [a / "data_v4.db", a / "plugin_data/livingmemory.db"]:
            conn = sqlite3.connect(db)
            with conn:
                conn.execute("CREATE TABLE sample(value)")
                conn.execute("INSERT INTO sample VALUES ('synthetic-memory')")
            conn.close()
        gpg = self.base / "gpg"
        gpg.mkdir(mode=0o700)
        for ctx in [patch.dict(os.environ, GNUPGHOME=str(gpg)), patch.object(lumi, "DEPLOY", self.target),
                    patch.object(lumi, "RESERVE", 0), patch.object(lumi, "docker", self.fake_docker)]:
            ctx.start()
            self.addCleanup(ctx.stop)

    def fake_docker(self, *args):
        self.calls.append(args[:2])
        op = args[:2]
        key = args[-1]
        if op == ("container", "inspect"):
            return json.dumps([dict(Id=key, Image=key, Config={"Env": []},
                State=dict(Status="running" if self.running else "exited", FinishedAt="t"),
                Mounts=[dict(Type="bind", Source=str(self.roots[key]), Destination=lumi.MOUNTS[key])])])
        if op == ("container", "commit"):
            self.ids[key] = "sha256:" + args[-2]
            return self.ids[key]
        if op == ("image", "inspect"):
            return self.ids[key] if "--format" in args else '[{"Size":100}]'
        if op == ("image", "save"):
            Path(args[3]).write_bytes(b"fake image data")
        elif op == ("image", "load"):
            self.assertEqual(Path(args[3]).read_bytes(), b"fake image data")
        elif op != ("image", "rm"):
            self.fail(op)

    def backup(self):
        lumi.backup(self.names, self.archive, self.secret)

    def test_cold_roundtrip(self):
        self.backup()
        self.assertNotIn(b"synthetic-login", self.archive.read_bytes())
        lumi.restore(self.archive, self.secret, True)
        self.assertNotIn(("image", "load"), self.calls)
        r = self.target / "runtime"
        self.assertFalse(r.exists())
        lumi.restore(self.archive, self.secret, False)
        self.assertEqual(lumi.inventory(self.roots), lumi.inventory({k:r/k for k in self.names}))
        self.assertTrue(os.access(r / "astrbot/bin/agy", os.X_OK))
        self.assertIn("synthetic-pair", (r / "lumi.env").read_text())
        self.assertEqual((r / "lumi.env").stat().st_mode & 0o777, 0o600)
        self.assertTrue((r / "astrbot/plugins/newer-than-git").is_dir())
        with self.assertRaises(ValueError):
            lumi.restore(self.archive, self.secret, False)
        with self.assertRaises(ValueError):
            self.backup()

    def test_online_inspection_only(self):
        self.running = True
        lumi.source(self.names, False)
        with self.assertRaises(ValueError):
            self.backup()
        self.assertEqual(set(self.calls), {("container", "inspect")})

    def test_bad_password_or_damage(self):
        self.backup()
        with self.assertRaises((ValueError, lumi.tarfile.TarError)):
            lumi.restore(self.archive, "deliberately incorrect", False)
        data = self.archive.read_bytes()
        self.archive.write_bytes(data[:-6])
        with self.assertRaises((ValueError, lumi.tarfile.TarError)):
            lumi.restore(self.archive, self.secret, False)
        self.assertFalse((self.target / "runtime").exists())
        self.assertNotIn(("image", "load"), self.calls)

    def test_corrupt_memory(self):
        (self.roots["astrbot"] / "plugin_data/livingmemory.db").write_bytes(b"bad db")
        self.backup()
        with self.assertRaises(sqlite3.DatabaseError):
            lumi.restore(self.archive, self.secret, False)
        self.assertNotIn(("image", "load"), self.calls)

    def test_symlink_escape(self):
        (self.roots["astrbot"] / "bad").symlink_to("../llbot/auth_token.txt")
        with self.assertRaises(ValueError):
            self.backup()
        self.assertFalse(self.archive.exists())

    def test_missing_live_memory_not_masked_by_backup(self):
        a = self.roots["astrbot"]
        (a / "backups").mkdir()
        (a / "plugin_data/livingmemory.db").rename(a / "backups/livingmemory.db")
        with self.assertRaisesRegex(ValueError, "Missing LivingMemory"):
            self.backup()

    def test_changed_container_during_export(self):
        original = lumi.inspect_source
        n = 0
        def inspect(*args):
            nonlocal n
            containers, roots = original(*args)
            n += 1
            containers["astrbot"]["State"]["FinishedAt"] = str(n)
            return containers, roots
        with patch.object(lumi, "inspect_source", inspect), self.assertRaisesRegex(ValueError, "Source changed"):
            self.backup()
        self.assertFalse(self.archive.exists())

    def test_exporter_uses_current_services(self):
        script = Path(__file__).resolve().parents[1] / "scripts/export_snapshot.py"
        code = next(ast.literal_eval(node.value) for node in ast.parse(script.read_text()).body
                    if isinstance(node, ast.Assign) and node.targets[0].id == "REMOTE_EXPORT_SCRIPT")
        compile(code, "<remote>", "exec")
        self.assertNotIn("snowluma-trial", code)
        self.assertIn("['astrbot', 'llbot']", code)

    def test_start_pinned_without_host_override(self):
        self.backup()
        lumi.restore(self.archive, self.secret, False)
        with patch.dict(os.environ, ONEBOT_WS_REVERSE_TOKEN="wrong"), \
                patch("lumi.subprocess.run") as run:
            lumi.start()
            self.assertNotIn("ONEBOT_WS_REVERSE_TOKEN", run.call_args.kwargs["env"])
            self.assertIn("runtime/images.json", run.call_args.args[0])
            self.assertIn("--no-build", run.call_args.args[0])
            self.assertIn("never", run.call_args.args[0])

    def test_clean_prepare(self):
        tool = Path(__file__).with_name("prepare.py")
        r = self.target / "prepared"
        subprocess.run([sys.executable, str(tool), "--runtime-dir", str(r)], check=True,
                       stdout=subprocess.DEVNULL)
        self.assertTrue((r / "llbot").is_dir())
        self.assertFalse((r / "snowluma").exists())
        self.assertEqual((r / "lumi.env").read_text().strip(),
                         "ONEBOT_WS_REVERSE_TOKEN=" + lumi.pairing(r / "astrbot"))


if __name__ == "__main__":
    unittest.main()
