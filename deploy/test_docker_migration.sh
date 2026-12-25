#!/usr/bin/env bash
# Optional offline integration test. Imports no production settings or accounts.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
image="${LUMI_TEST_IMAGE:-busybox:1.36}"
docker image inspect "$image" >/dev/null
python3 - "$image" <<'PY'
import json, os, secrets, sqlite3, subprocess, sys, tempfile
from pathlib import Path
import lumi

run = lumi.docker
label = "lumi-check-" + secrets.token_hex(6)
names = {k: label + "-" + k for k in lumi.MOUNTS}
created = []
with tempfile.TemporaryDirectory(dir=lumi.DEPLOY, prefix=".lumi-stage-") as tmp:
    base = Path(tmp)
    lumi.DEPLOY = base / "target"
    lumi.DEPLOY.mkdir()
    password = secrets.token_urlsafe(24)
    archive = base / "test.lumi.gpg"
    try:
        for k, dest in lumi.MOUNTS.items():
            root = base / k
            root.mkdir()
            if k == "llbot":
                (root / "auth_token.txt").write_text("synthetic-test")
            else:
                (root / "plugins").mkdir()
                (root / "cmd_config.json").write_text(json.dumps({"platform":[
                    dict(type="aiocqhttp", ws_reverse_host="0.0.0.0", ws_reverse_port=6199,
                         ws_reverse_token="synthetic-test")]}))
                for name in ("livingmemory.db", "data_v4.db"):
                    db = sqlite3.connect(root / name)
                    db.execute("CREATE TABLE demo(id)")
                    db.close()
            cid = run("container", "create", "--network=none", "--name", names[k],
                      "--volume", f"{root}:{dest}", sys.argv[1], "sh", "-c", "echo demo > /tmp/lumi-marker")
            created.append(cid)
            run("container", "start", "-a", cid)
        lumi.backup(names, archive, password)
        lumi.restore(archive, password, False)
        target = lumi.DEPLOY / "runtime"
        meta = json.loads((target / "manifest.json").read_text())
        subprocess.run(["docker", "compose", "--env-file", str(target / "lumi.env"),
                        "-f", "compose.yml", "-f", str(target / "images.json"), "config", "--quiet"], check=True)
        for tag in meta["tags"].values():
            assert run("run", "--rm", "--network=none", "--pull=never", tag, "cat", "/tmp/lumi-marker") == "demo"
        print("DOCKER_MIGRATION_OK")
    finally:
        for cid in created:
            run("container", "rm", cid)
        manifest = lumi.DEPLOY / "runtime/manifest.json"
        if manifest.exists():
            for tag in json.loads(manifest.read_text())["tags"].values():
                run("image", "rm", "--no-prune", tag)
PY
