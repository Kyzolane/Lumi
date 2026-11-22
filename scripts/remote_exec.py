"""Execute a local bash script or inline command on the remote Lumi server via SSH."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from local_config import connect_ssh, load_server_config


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a shell script or command on the Lumi server.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("script", nargs="?", help="Path to a local bash script to execute via bash -s")
    group.add_argument("-c", "--command", help="Inline shell command to execute")
    parser.add_argument("--timeout", type=int, default=120, help="Remote command timeout in seconds")
    parser.add_argument("--retries", type=int, default=8, help="SSH connection retry count")
    args = parser.parse_args()

    cfg = load_server_config()
    if args.script:
        cmd_text = Path(args.script).read_text(encoding="utf-8-sig")
    else:
        cmd_text = args.command

    client = connect_ssh(cfg, retries=args.retries)
    try:
        stdin, stdout, stderr = client.exec_command("bash -s", timeout=args.timeout)
        stdin.write(cmd_text)
        stdin.channel.shutdown_write()
        out_data = stdout.read().decode("utf-8", errors="replace")
        err_data = stderr.read().decode("utf-8", errors="replace")
        rc = stdout.channel.recv_exit_status()
        if out_data:
            sys.stdout.write(out_data)
        if err_data:
            sys.stderr.write(err_data)
        return rc
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
