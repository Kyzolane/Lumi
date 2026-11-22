"""Reconnecting SSH local port-forwarding tunnel backed by .local/server.json."""
from __future__ import annotations

import argparse
import select
import socketserver
import threading
import time
from typing import Any

from local_config import connect_ssh, load_server_config


def run_tunnel(name: str, cfg: dict[str, Any]) -> None:
    tunnels = cfg.get("tunnels", {})
    if name not in tunnels:
        raise SystemExit(f"Unknown tunnel '{name}'. Available: {', '.join(sorted(tunnels))}")
    spec = tunnels[name]
    label = spec.get("label", name)
    local_host = spec.get("local_host", "127.0.0.1")
    local_port = int(spec["local_port"])
    remote_host = spec.get("remote_host", "127.0.0.1")
    remote_port = int(spec["remote_port"])

    import paramiko

    client_box: dict[str, Any] = {"client": None}
    lock = threading.Lock()

    def ensure_connected() -> Any:
        with lock:
            cur = client_box["client"]
            if cur is not None and cur.get_transport() and cur.get_transport().is_active():
                return cur
            if cur is not None:
                cur.close()
                client_box["client"] = None
            new_client = connect_ssh(cfg, retries=1, connect_timeout=30.0, keepalive=15, probe_greeting=False)
            client_box["client"] = new_client
            print(f"[{label}] SSH connected", flush=True)
            return new_client

    def maintain() -> None:
        delay = 5
        while True:
            try:
                ensure_connected()
                delay = 5
            except Exception as exc:
                print(f"[{label}] Reconnect pending: {type(exc).__name__}; retry in {delay}s", flush=True)
                time.sleep(delay)
                delay = min(delay * 2, 60)
                continue
            time.sleep(5)

    class TunnelServer(socketserver.ThreadingTCPServer):
        allow_reuse_address = True
        daemon_threads = True

    class TunnelHandler(socketserver.BaseRequestHandler):
        def handle(self) -> None:
            ch = None
            with lock:
                cur = client_box["client"]
            transport = cur.get_transport() if cur is not None else None
            if transport is None or not transport.is_active():
                return
            try:
                ch = transport.open_channel(
                    "direct-tcpip",
                    (remote_host, remote_port),
                    self.request.getpeername(),
                    timeout=30,
                )
            except (OSError, EOFError, paramiko.SSHException):
                return
            if ch is None:
                return
            try:
                while True:
                    readable, _, _ = select.select([self.request, ch], [], [], 15)
                    if not readable and not transport.is_active():
                        return
                    for src in readable:
                        data = src.recv(65536)
                        if not data:
                            return
                        (ch if src is self.request else self.request).sendall(data)
            except (OSError, EOFError, paramiko.SSHException):
                pass
            finally:
                ch.close()

    with TunnelServer((local_host, local_port), TunnelHandler) as server:
        threading.Thread(target=maintain, daemon=True).start()
        print(
            f"[{label}] Reconnecting tunnel listening on {local_host}:{local_port} -> {remote_host}:{remote_port}",
            flush=True,
        )
        server.serve_forever()


def main() -> int:
    parser = argparse.ArgumentParser(description="Start a reconnecting SSH tunnel for Lumi admin UIs.")
    parser.add_argument("name", help="Tunnel name defined in .local/server.json (e.g. astrbot, snowluma, snowluma_webui)")
    args = parser.parse_args()
    cfg = load_server_config()
    run_tunnel(args.name, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
