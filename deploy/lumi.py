"""Private, cold migration for the two Lumi containers. Linux, Python 3.12+."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import getpass
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import platform
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile

DEPLOY = Path(__file__).resolve().parent
MOUNTS = {"astrbot": "/AstrBot/data", "llbot": "/app/llbot/data"}
RESERVE = 15 * 1024**3


def require(ok, message):
    if not ok:
        raise ValueError(message)


def docker(*args, quiet=False):
    return subprocess.run(["docker", *args], check=True, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if quiet else None).stdout.strip()


def inspect_source(names, cold):
    containers = {}
    roots = {}
    for service, name in names.items():
        info = json.loads(docker("container", "inspect", name))[0]
        mounts = info["Mounts"]
        require(len(mounts) == 1 and mounts[0]["Destination"].rstrip("/") == MOUNTS[service],
                f"{service}: unexpected mounts; review extra volumes before migration")
        require(mounts[0]["Type"] in ("bind", "volume"), "Unsupported mount")
        root = Path(mounts[0]["Source"]).resolve(strict=True)
        require(root.is_dir() and root != Path("/"), "Invalid data directory")
        if cold:
            require(info["State"]["Status"] == "exited", "Stop both services yourself before cold backup")
        containers[service] = info
        roots[service] = root
    a, b = roots.values()
    require(not a.is_relative_to(b) and not b.is_relative_to(a), "Overlapping data roots")
    return containers, roots


def pairing(root):
    configs = [root / "cmd_config.json", *sorted((root / "config").glob("abconf*.json"))]
    tokens = set()
    for cfg in configs:
        for entry in json.loads(cfg.read_text(encoding="utf-8-sig")).get("platform", []):
            if entry.get("type") == "aiocqhttp" and entry.get("enable", True):
                require(str(entry.get("ws_reverse_port")) == "6199" and
                        entry.get("ws_reverse_host") == "0.0.0.0", "Check OneBot listener host/port")
                tokens.add(entry.get("ws_reverse_token"))
    require(len(tokens) == 1 and all(tokens), "Need one consistent OneBot pairing token")
    token = tokens.pop()
    require(isinstance(token, str) and not any(c in token for c in "'\r\n\\"),
            "Unsupported token for Compose env file")
    return token


def database_paths(root, name):
    return [p for p in root.rglob(name) if not {"backups", "backup", ".git"} & set(p.relative_to(root).parts)]


def validate(roots, check_db=False):
    a, b = roots.values()
    require((a / "data_v4.db").is_file() and (a / "plugins").is_dir(),
            "Missing AstrBot database or plugins")
    require((b / "auth_token.txt").is_file() and (b / "auth_token.txt").stat().st_size, "Missing LLBot authorization file")
    token = pairing(a)
    memories = database_paths(a, "livingmemory.db")
    require(memories, "Missing LivingMemory database")
    if check_db:
        for path in [a / "data_v4.db", *memories, *database_paths(a, "conversations.db"),
                     *database_paths(a, "livingmemory_graph_documents.db")]:
            require(path.stat().st_size > 0, "Empty SQLite database")
            conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                require(conn.execute("PRAGMA quick_check").fetchall() == [("ok",)], "SQLite quick_check failed")
            finally:
                conn.close()
    return token


def space(parent, size):
    require(shutil.disk_usage(parent).free >= size + RESERVE,
            "Insufficient free space including 15 GiB reserve")


def fingerprint(containers):
    return [(x["Id"], x["State"]["FinishedAt"]) for x in containers.values()]


def source(names, cold):
    containers, roots = inspect_source(names, cold)
    token = validate(roots)
    env = dict(v.split("=", 1) for v in containers["llbot"]["Config"]["Env"] if "=" in v)
    require(env.get("ONEBOT_WS_REVERSE_TOKEN", token) == token, "OneBot tokens disagree")
    account = env.get("NTQQ_ACCOUNT", "")
    require(re.fullmatch(r"[0-9]*", account), "Unsupported QQ account configuration")
    return containers, roots, account


@contextmanager
def crypt(path, password, decrypt=False):
    """Stream tar through GnuPG. Passphrase never appears in argv, env or a file."""
    read_fd, write_fd = os.pipe()
    with os.fdopen(write_fd, "wb") as fd:
        fd.write(password.encode() + b"\n")
    cmd = ["gpg", "--batch", "--pinentry-mode", "loopback", "--passphrase-fd", str(read_fd),
           "--no-symkey-cache", "--output", "-" if decrypt else str(path)]
    cmd += (["--decrypt", str(path)] if decrypt else
            ["--s2k-count", "65011712", "--compress-algo", "none", "--cipher-algo", "AES256", "--symmetric"])
    try:
        proc = subprocess.Popen(cmd, pass_fds=(read_fd,), stdin=None if decrypt else subprocess.PIPE,
                                stdout=subprocess.PIPE if decrypt else None)
    finally:
        os.close(read_fd)
    with proc:
        stream = proc.stdout if decrypt else proc.stdin
        try:
            yield stream
            if decrypt:
                # Check the entire encrypted message, including its integrity trailer.
                with open(os.devnull, "wb") as sink:
                    shutil.copyfileobj(stream, sink)
        finally:
            stream.close()
        require(proc.wait() == 0, "GnuPG integrity or passphrase check failed")


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(roots):
    files = {}
    for prefix, root in roots.items():
        for p in root.rglob("*"):
            key = prefix + "/" + p.relative_to(root).as_posix()
            if p.is_symlink():
                require(not os.path.isabs(os.readlink(p)) and p.resolve().is_relative_to(root),
                        "Non-portable symbolic link in data; review before backup")
                files[key] = "link:" + os.readlink(p)
            elif p.is_file():
                files[key] = digest(p)
            else:
                require(p.is_dir(), "Special file in data; review before backup")
    return files


def pack(target, roots, images, metadata, password):
    manifest = dict(metadata, version=1, machine=platform.machine(),
                    files=inventory(roots), images_sha256=digest(images))
    raw = json.dumps(manifest, sort_keys=True).encode()
    with crypt(target, password) as stream, tarfile.open(fileobj=stream, mode="w|") as tar:
        tar.dereference = False
        item = tarfile.TarInfo("manifest.json")
        item.size = len(raw)
        tar.addfile(item, io.BytesIO(raw))
        tar.add(images, arcname="images.tar")
        for prefix, root in roots.items():
            tar.inodes.clear()  # Never create a hardlink between services.
            tar.add(root, arcname=prefix)


def unpack(archive, stage, password):
    roots = {k: stage / k for k in MOUNTS}
    seen = set()
    with crypt(archive, password, True) as stream, tarfile.open(fileobj=stream, mode="r|") as tar:
        for item in tar:
            path = PurePosixPath(item.name)
            require(path.parts and not path.is_absolute() and ".." not in path.parts
                    and path not in seen, "Unsafe or duplicate archive path")
            seen.add(path)
            if len(path.parts) == 1 and path.parts[0] in roots:
                require(item.isdir(), "Expected a directory for each service")
            is_meta = item.name in ("manifest.json", "images.tar")
            require((is_meta and item.isfile()) or path.parts[0] in roots, "Unexpected archive entry")
            require(item.isdir() or item.isfile() or item.issym() or item.islnk(), "Special file rejected")
            if item.islnk() or item.issym():
                parent = (stage / path).parent if item.issym() else stage
                require(not os.path.isabs(item.linkname) and
                        (parent / item.linkname).resolve().is_relative_to(roots[path.parts[0]]),
                        "Link escapes service data")
            require(not any((stage / p).is_symlink() for p in path.parents), "Symlink ancestor rejected")
            # data_filter blocks traversal. Preserve container uid/gid for trusted own backups.
            def safe(member, directory):
                clean = tarfile.data_filter(member, directory)
                return clean.replace(uid=member.uid, gid=member.gid, uname=None, gname=None,
                                     mode=member.mode & 0o777 if not member.issym() else None)
            tar.extract(item, stage, filter=safe, numeric_owner=True)
    meta = json.loads((stage / "manifest.json").read_bytes())
    require(meta["version"] == 1 and meta["machine"] == platform.machine(), "Wrong format or architecture")
    require(meta["files"] == inventory(roots) and meta["images_sha256"] == digest(stage / "images.tar"),
            "Manifest checksum mismatch")
    validate(roots, check_db=True)
    return meta


def backup(names, dest, password):
    require(not os.path.lexists(dest), "Destination already exists")
    containers, roots, account = source(names, True)
    require(not any(dest.is_relative_to(root) for root in roots.values()), "Backup inside source")
    if (DEPLOY.parent / ".git").exists():
        require(not dest.is_relative_to(DEPLOY.parent), "Choose a private destination outside the repository")
    estimates = [json.loads(docker("image", "inspect", c["Image"]))[0]["Size"]
                 for c in containers.values()]
    data_size = sum(p.stat().st_size for root in roots.values()
                    for p in root.rglob("*") if not p.is_symlink() and p.is_file())
    space(dest.parent, data_size + 3 * sum(estimates))
    uid = secrets.token_hex(12)
    tags = {s: f"lumi-local/migration-{s}:{uid}" for s in MOUNTS}
    ids = {}
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix=".lumi-stage-") as td:
        stage = Path(td)
        try:
            for service, c in containers.items():
                ids[service] = docker("container", "commit", "--pause=false", c["Id"], tags[service])
            images = stage / "images.tar"
            docker("image", "save", "-o", str(images), *tags.values())
            space(stage, data_size + images.stat().st_size)
            partial = stage / "archive"
            pack(partial, roots, images, dict(tags=tags, ids=ids, account=account), password)
            after, _ = inspect_source(names, True)
            require(fingerprint(containers) == fingerprint(after), "Source changed during backup")
            os.link(partial, dest)  # Atomic publication. Never replace a previous backup.
        finally:
            # Only remove our random migration tags, never any original image or parent.
            for service, image_id in ids.items():
                tag = tags[service]
                try:
                    if docker("image", "inspect", "--format", "{{.Id}}", tag) == image_id:
                        docker("image", "rm", "--no-prune", tag)
                except subprocess.CalledProcessError:
                    print(f"Review leftover private migration tag: {tag}", file=sys.stderr)


def write_env(stage, meta):
    token = pairing(stage / "astrbot")
    require(re.fullmatch(r"[0-9]*", meta["account"]), "Invalid account")
    lines = [f"ONEBOT_WS_REVERSE_TOKEN='{token}'", "NTQQ_ACCOUNT=" + meta["account"]]
    services = {}
    for key in MOUNTS:
        tag = meta["tags"][key]
        require(re.fullmatch(rf"lumi-local/migration-{key}:[0-9a-f]{{24}}", tag), "Invalid migration tag")
        services[key] = {"image": tag, "pull_policy": "never"}
    (stage / "images.json").write_text(json.dumps({"services": services}), encoding="utf-8")
    path = stage / "lumi.env"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.chmod(0o600)


def restore(archive, password, verify_only):
    target = DEPLOY / "runtime"
    require(verify_only or not os.path.lexists(target), "Existing runtime; use an empty deployment directory")
    space(DEPLOY, archive.stat().st_size * (1 if verify_only else 2))
    with tempfile.TemporaryDirectory(dir=DEPLOY, prefix=".lumi-stage-") as td:
        stage = Path(td) / "runtime"
        stage.mkdir(mode=0o700)
        meta = unpack(archive, stage, password)
        write_env(stage, meta)
        if verify_only:
            return
        docker("image", "load", "-i", str(stage / "images.tar"))
        for key in MOUNTS:
            actual = docker("image", "inspect", "--format", "{{.Id}}", meta["tags"][key])
            require(actual == meta["ids"][key], "Restored Docker image ID mismatch")
        (stage / "images.tar").unlink()
        require(not os.path.lexists(target), "Deployment directory changed")
        stage.rename(target)


def start():
    runtime = DEPLOY / "runtime"
    meta = json.loads((runtime / "manifest.json").read_text())
    for key in MOUNTS:
        require(docker("image", "inspect", "--format", "{{.Id}}", meta["tags"][key]) == meta["ids"][key],
                "Missing or changed private image")
    expected = {key: {"image": meta["tags"][key], "pull_policy": "never"} for key in MOUNTS}
    require(json.loads((runtime / "images.json").read_text()) == {"services": expected},
            "Unexpected image override file")
    env = os.environ.copy()
    for key in ("NTQQ_ACCOUNT", "ONEBOT_WS_REVERSE_TOKEN",
                "COMPOSE_PROFILES", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME"):
        env.pop(key, None)
    subprocess.run(["docker", "compose", "-p", "lumi-portable", "--env-file", "runtime/lumi.env",
                    "-f", "compose.yml", "-f", "runtime/images.json", "up", "--no-build",
                    "--pull", "never", "-d", "astrbot", "llbot"],
                   cwd=DEPLOY, env=env, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("doctor", "backup", "verify", "restore", "start"):
        cmd = commands.add_parser(action)
        if action in ("doctor", "backup"):
            for service in MOUNTS:
                cmd.add_argument("--" + service, default=service)
        if action in ("backup", "verify", "restore"):
            cmd.add_argument("archive", type=Path)
    args = parser.parse_args()
    require(sys.platform == "linux" and sys.version_info >= (3, 12), "Use Linux with Python 3.12+")
    os.umask(0o077)
    if args.action == "start":
        start()
        return
    require(shutil.which("gpg"), "Install GnuPG")
    if args.action in ("doctor", "backup"):
        names = {k: getattr(args, k) for k in MOUNTS}
        if args.action == "doctor":
            containers, roots, _ = source(names, False)
            print("Mounts, OneBot pairing, LLBot auth file and memory paths OK.")
            for name, c in containers.items():
                print(name, c["State"]["Status"])
            root = roots["astrbot"]
            print("Plugin directories:", sum(p.is_dir() for p in (root / "plugins").iterdir()))
            print("AGY executable:", os.access(root / "bin/agy", os.X_OK))
            print("Active memory databases:", len(database_paths(root, "livingmemory.db")))
            print("Validate portability of links and file types...")
            inventory(roots)
            print("File scan OK. No container was stopped.")
            return
    archive = args.archive.absolute()
    require(archive.name.endswith(".lumi.gpg") and not archive.is_symlink(), "Use a regular .lumi.gpg file")
    archive = archive.resolve()
    require(sys.stdin.isatty(), "Use an interactive terminal for the passphrase")
    password = getpass.getpass("Private migration passphrase: ")
    require(password and len(password.encode()) <= 1024, "Empty or too long passphrase")
    if args.action == "backup":
        require(len(password) >= 16 and password == getpass.getpass("Repeat passphrase: "),
                "Use a matching, unique passphrase of at least 16 characters")
        backup(names, archive, password)
        print("Encrypted cold backup created. Run verify before decommissioning the source.")
    else:
        restore(archive, password, args.action == "verify")
        print("Verified." if args.action == "verify" else "Restored. No containers started.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, sqlite3.Error, subprocess.CalledProcessError, tarfile.TarError) as exc:
        # Avoid dumping container inspect output, paths inside private data, or secrets.
        print(str(exc) if type(exc) is ValueError else f"Operation failed ({type(exc).__name__}).",
              file=sys.stderr)
        sys.exit(1)
