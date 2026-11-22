"""Assemble a fresh runtime/ directory from plaintext plugins/ and config-templates/ without overwriting an existing deployment."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import shutil
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare runtime/ for AstrBot + SnowLuma deployment.")
    parser.add_argument(
        "--runtime-dir",
        type=Path,
        default=None,
        help="Target runtime directory (defaults to deploy/runtime)",
    )
    args = parser.parse_args()

    deploy_dir = Path(__file__).resolve().parent
    repo_root = deploy_dir.parent
    runtime = args.runtime_dir.resolve() if args.runtime_dir else (deploy_dir / "runtime")

    if runtime.exists():
        raise SystemExit(f"runtime already exists ({runtime}); refusing overwrite")

    plugins_src = repo_root / "plugins"
    templates_src = repo_root / "config-templates"
    if not plugins_src.is_dir() or not templates_src.is_dir():
        raise SystemExit("Missing plugins/ or config-templates/ in repository root")

    runtime.mkdir(mode=0o700, parents=True)
    astrbot_dst = runtime / "astrbot"
    shutil.copytree(templates_src / "astrbot", astrbot_dst)
    shutil.copytree(plugins_src, astrbot_dst / "plugins")

    snow_cfg_dir = runtime / "snowluma" / "config"
    snow_cfg_dir.mkdir(parents=True)
    snow_cfg = json.loads((templates_src / "snowluma" / "onebot.example.json").read_text(encoding="utf-8"))

    token = secrets.token_urlsafe(32)
    admin_password = secrets.token_urlsafe(24)

    credentials = runtime / "local-credentials.txt"
    credentials.write_text(
        f"AstrBot username: astrbot\nAstrBot initial password: {admin_password}\n",
        encoding="utf-8",
    )
    if os.name != "nt":
        credentials.chmod(0o600)

    for net in snow_cfg.get("networks", {}).values():
        for entry in net:
            entry["accessToken"] = token

    snow_text = json.dumps(snow_cfg, ensure_ascii=False, indent=2) + "\n"
    (snow_cfg_dir / "onebot.example.json").write_text(snow_text, encoding="utf-8")
    # Account file name is an existing deployment identifier, not a login credential.
    (snow_cfg_dir / "onebot_2303810493.json").write_text(snow_text, encoding="utf-8")

    matched = 0
    for p in [astrbot_dst / "cmd_config.json", *sorted((astrbot_dst / "config").glob("abconf*.json"))]:
        data = json.loads(p.read_text(encoding="utf-8"))
        if "dashboard" in data:
            dashboard = data["dashboard"]
            dashboard.update(
                username="astrbot",
                password=hashlib.md5(admin_password.encode()).hexdigest(),
                pbkdf2_password="",
                password_storage_upgraded=False,
                password_change_required=True,
                jwt_secret=secrets.token_urlsafe(48),
            )
        for platform in data.get("platform", []):
            if platform.get("type") == "aiocqhttp":
                platform["ws_reverse_host"] = "0.0.0.0"
                platform["ws_reverse_port"] = 6199
                platform["ws_reverse_token"] = token
                matched += 1
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if not matched:
        raise SystemExit("No OneBot adapter found; configure matching tokens manually")

    print(f"Runtime prepared at {runtime}. Configure API credentials and logins before use.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
