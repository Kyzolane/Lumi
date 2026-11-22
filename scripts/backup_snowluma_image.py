"""Download and SHA256-verify the archived offline SnowLuma Docker image from the live server into .local/backups/snowluma/."""
from __future__ import annotations

import hashlib
import sys
import time
from pathlib import Path

from local_config import REPO_ROOT, connect_ssh, load_server_config

REMOTE_DIR = "/home/ubuntu/backups/snowluma-archive"
LOCAL_DIR = REPO_ROOT / ".local" / "backups" / "snowluma"
FILES = [
    "SHA256SUMS",
    "snowluma-2.4.0-image-inspect.json",
    "snowluma-2.4.0-9b035551e861.tar.gz",
]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 * 1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_sums(path: Path) -> dict[str, str]:
    sums: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        digest, name = line.split(None, 1)
        sums[name.lstrip("*").strip()] = digest.lower()
    return sums


def stream_download(client: object, remote_path: str, local_tmp: Path, total: int, label: str) -> None:
    existing = local_tmp.stat().st_size if local_tmp.is_file() else 0
    if existing > total:
        local_tmp.unlink()
        existing = 0

    transport = client.get_transport()
    chan = transport.open_session(window_size=16 * 1024 * 1024, max_packet_size=262144)
    if existing > 0:
        print(f"       Resuming {label} from {existing / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MiB...", flush=True)
        chan.exec_command(f"tail -c +{existing + 1} -- {remote_path}")
        mode = "ab"
    else:
        chan.exec_command(f"cat -- {remote_path}")
        mode = "wb"

    done = existing
    downloaded = 0
    start = time.monotonic()
    last_print = start
    with local_tmp.open(mode) as f:
        while True:
            chunk = chan.recv(262144)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            downloaded += len(chunk)
            now = time.monotonic()
            if now - last_print >= 5.0:
                elapsed = max(now - start, 0.001)
                rate = downloaded / (1024 * 1024) / elapsed
                pct = (done / total * 100.0) if total else 100.0
                print(
                    f"       {label}: {done / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MiB ({pct:.1f}%, {rate:.2f} MiB/s)",
                    flush=True,
                )
                last_print = now
    rc = chan.recv_exit_status()
    chan.close()
    if rc != 0:
        raise RuntimeError(f"Remote stream failed for {remote_path} (rc={rc})")
    elapsed = max(time.monotonic() - start, 0.001)
    rate = downloaded / (1024 * 1024) / elapsed
    print(f"       {label}: {done / (1024 * 1024):.1f} MiB done in {elapsed:.1f}s ({rate:.2f} MiB/s)", flush=True)


def main() -> int:
    LOCAL_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_server_config()
    client = connect_ssh(cfg, retries=8)
    try:
        sftp = client.open_sftp()
        sizes = {}
        try:
            for fname in FILES:
                sizes[fname] = sftp.stat(f"{REMOTE_DIR}/{fname}").st_size
        finally:
            sftp.close()

        for fname in FILES:
            remote_path = f"{REMOTE_DIR}/{fname}"
            local_path = LOCAL_DIR / fname
            tmp_path = LOCAL_DIR / f".{fname}.part"
            total = sizes[fname]

            if local_path.is_file() and local_path.stat().st_size == total and fname != "SHA256SUMS":
                sums_file = LOCAL_DIR / "SHA256SUMS"
                if sums_file.is_file():
                    expected = parse_sums(sums_file).get(fname)
                    if expected and sha256_file(local_path) == expected:
                        print(f"[SKIP] {fname} already verified locally ({total} bytes)", flush=True)
                        continue

            print(f"[GET]  {fname} ({total / (1024 * 1024):.1f} MiB)...", flush=True)
            stream_download(client, remote_path, tmp_path, total, fname)
            tmp_path.replace(local_path)
    finally:
        client.close()

    expected_map = parse_sums(LOCAL_DIR / "SHA256SUMS")
    for fname, expected in expected_map.items():
        actual = sha256_file(LOCAL_DIR / fname)
        if actual != expected:
            print(f"SHA256 MISMATCH for {fname}: expected={expected} actual={actual}", file=sys.stderr)
            return 1
        print(f"[OK]   SHA256 verified: {fname} ({actual[:16]}...)", flush=True)

    print(f"SNOWLUMA_LOCAL_BACKUP_VERIFIED at {LOCAL_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
