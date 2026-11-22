"""Load local server connection settings from .local/server.json (never committed)."""
from __future__ import annotations

import json
import logging
import socket
import sys
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
LOCAL_CONFIG_PATH = REPO_ROOT / ".local" / "server.json"
EXAMPLE_CONFIG_PATH = REPO_ROOT / "scripts" / "server.example.json"


def load_server_config(config_path: Path | None = None) -> dict[str, Any]:
    path = config_path or LOCAL_CONFIG_PATH
    if not path.is_file():
        raise SystemExit(
            f"Missing local server config: {path}\n"
            f"Copy {EXAMPLE_CONFIG_PATH} to {LOCAL_CONFIG_PATH} and fill in your server details."
        )
    cfg = json.loads(path.read_text(encoding="utf-8-sig"))
    for extra in cfg.get("extra_python_paths", []):
        if extra and extra not in sys.path:
            sys.path.insert(0, extra)
    return cfg


def load_private_key(paramiko_mod: Any, key_path: str, passphrase: str | None) -> Any:
    pw = passphrase if passphrase else None
    key_classes = [
        getattr(paramiko_mod, "Ed25519Key", None),
        getattr(paramiko_mod, "RSAKey", None),
        getattr(paramiko_mod, "ECDSAKey", None),
    ]
    last_err: Exception | None = None
    for cls in key_classes:
        if cls is None:
            continue
        try:
            return cls.from_private_key_file(key_path, password=pw)
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"Failed to load SSH private key from {key_path}: {last_err}")


def connect_ssh(
    cfg: dict[str, Any],
    *,
    retries: int = 8,
    connect_timeout: float = 10.0,
    keepalive: int = 15,
    probe_greeting: bool = True,
) -> Any:
    import paramiko

    logging.getLogger("paramiko").setLevel(logging.CRITICAL)
    host = cfg["host"]
    port = int(cfg.get("port", 22))
    username = cfg["username"]
    key_path = cfg["private_key_path"]
    passphrase = cfg.get("private_key_passphrase")
    known_hosts_path = cfg.get("known_hosts_path")

    for attempt in range(1, retries + 1):
        client = None
        sock = None
        try:
            if probe_greeting:
                sock = socket.create_connection((host, port), timeout=min(connect_timeout, 6.0))
                sock.settimeout(5.0)
                greeting = sock.recv(128, socket.MSG_PEEK)
                if not greeting.startswith(b"SSH-"):
                    print(f"SSH greeting unavailable (attempt {attempt}/{retries})", flush=True)
                    sock.close()
                    time.sleep(1)
                    continue
                sock.settimeout(connect_timeout)

            client = paramiko.SSHClient()
            if known_hosts_path:
                client.load_host_keys(str(known_hosts_path))
            else:
                client.load_system_host_keys()

            pkey = load_private_key(paramiko, str(key_path), passphrase)
            client.connect(
                host,
                port=port,
                username=username,
                pkey=pkey,
                sock=sock,
                look_for_keys=False,
                allow_agent=False,
                timeout=connect_timeout,
                banner_timeout=max(connect_timeout, 10.0),
                auth_timeout=max(connect_timeout, 10.0),
            )
            transport = client.get_transport()
            if transport is not None:
                transport.set_keepalive(keepalive)
                raw_sock = transport.sock
                if raw_sock is not None:
                    raw_sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
                    if hasattr(socket, "SIO_KEEPALIVE_VALS"):
                        raw_sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 15000, 5000))
            return client
        except (EOFError, OSError, paramiko.SSHException) as exc:
            print(f"SSH connection retry {attempt}/{retries}: {type(exc).__name__}", flush=True)
            if client is not None:
                client.close()
            elif sock is not None:
                sock.close()
            if attempt == retries:
                raise
            time.sleep(1)
    raise RuntimeError("SSH connection failed after retries")
