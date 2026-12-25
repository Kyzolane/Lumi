"""Lossless snapshot exporter: pulls plugins, personas, sanitized configs, and runtime manifest from the live Lumi server."""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

from local_config import REPO_ROOT, connect_ssh, load_server_config

REMOTE_EXPORT_SCRIPT = r'''
import datetime, hashlib, json, os, re, shutil, sqlite3, subprocess, sys, tarfile, tempfile
from pathlib import Path

container = json.loads(subprocess.check_output(['docker', 'container', 'inspect', 'astrbot']))[0]
mounts = [m for m in container['Mounts'] if m['Destination'].rstrip('/') == '/AstrBot/data']
if len(mounts) != 1 or mounts[0]['Type'] not in ('bind', 'volume'):
    raise SystemExit('Check AstrBot data mount')
ROOT = Path(mounts[0]['Source']).resolve(strict=True)
if not (ROOT / 'cmd_config.json').is_file() or not (ROOT / 'plugins').is_dir():
    raise SystemExit('Incomplete AstrBot data mount')
TS = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
WORK = Path(tempfile.mkdtemp(prefix=f'lumi-export-{TS}-'))
STAGE = WORK / 'stage'
STAGE.mkdir(mode=0o700)
TAR_PATH = WORK / 'snapshot.tar.gz'

# Explicit credential/session key regex — applied ONLY to real runtime config JSONs, NEVER to plugin source or _conf_schema.json!
SECRET_KEY_RE = re.compile(
    r'('
    r'api.?keys?|secret|password|passwd|credential|cookie|'
    r'sessdata|bili_jct|buvid3|buvid4|dede_user_id|csrf|'
    r'access.?token|refresh.?token|authorization|private.?key|'
    r'voice.?id|webui.?token|jwt_secret|ws_reverse_token|'
    r'weixin_oc_token|weixin_oc_sync_buf|weixin_oc_context_tokens|'
    r'oauth_access_token|oauth_refresh_token|oauth_account_id|oauth_expires_at|'
    r'sync_buf|^token$|^auth$|^key$|^seed$|^totp$'
    r')',
    re.I,
)

SECRET_VALUE_PATTERNS = [
    re.compile(r'sk-[A-Za-z0-9_-]{20,}'),
    re.compile(r'gh[pousr]_[A-Za-z0-9]{20,}'),
    re.compile(r'eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}'),
    re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----'),
]

URL_SECRET_RE = re.compile(
    r'(https?://[^\s"<>]+[?&](?:key|token|api_key|access_token)=)[^&\s"<>]+',
    re.I,
)

# High-entropy / long secret values extracted from runtime configs — used ONLY for leak verification, NEVER for blind global replace.
extracted_secrets = set()
redacted_paths = []
pattern_redacted_paths = []


def record_secret_for_leak_check(val):
    if isinstance(val, str):
        s = val.strip()
        low = s.lower()
        # Only track real-looking secrets (length >= 16, not URLs or known code placeholders)
        if (
            len(s) >= 16
            and not s.startswith(('http://', 'https://', 'ws://', 'wss://', '/'))
            and 'placeholder' not in low
            and 'dummy' not in low
            and 'oauth_plug' not in low
        ):
            extracted_secrets.add(s)
    elif isinstance(val, dict):
        for x in val.values():
            record_secret_for_leak_check(x)
    elif isinstance(val, list):
        for x in val:
            record_secret_for_leak_check(x)


def sanitize_config_value(val, path=''):
    if isinstance(val, dict):
        out = {}
        for k, x in val.items():
            cur_path = f'{path}.{k}' if path else k
            if SECRET_KEY_RE.search(k) and isinstance(x, (str, list, dict)):
                record_secret_for_leak_check(x)
                redacted_paths.append(cur_path)
                if isinstance(x, str):
                    out[k] = ''
                elif isinstance(x, list):
                    out[k] = []
                else:
                    out[k] = {}
            else:
                out[k] = sanitize_config_value(x, cur_path)
        return out
    if isinstance(val, list):
        return [sanitize_config_value(x, f'{path}[{i}]') for i, x in enumerate(val)]
    if isinstance(val, str):
        for pat in SECRET_VALUE_PATTERNS:
            if pat.search(val):
                record_secret_for_leak_check(val)
                pattern_redacted_paths.append(path)
                return ''
        if URL_SECRET_RE.search(val):
            pattern_redacted_paths.append(path)
            return URL_SECRET_RE.sub(r'\1', val)
    return val


def write_json(rel_path, obj):
    dest = STAGE / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


# 1. Export sanitized runtime config files (excluding 3.8 MB plugins.json market cache)
config_sources = [ROOT / 'cmd_config.json', *sorted((ROOT / 'config').glob('*.json'))]
for src in config_sources:
    if not src.is_file():
        continue
    rel = str(src.relative_to(ROOT)).replace('\\', '/')
    data = json.loads(src.read_text(encoding='utf-8-sig'))
    cleaned = sanitize_config_value(data, f'astrbot/{rel}')
    write_json(f'config-templates/astrbot/{rel}', cleaned)

# 2. LLBot uses deployment environment variables. Never export its login directory.

# 3. Export personas (read-only SQLite URI)
conn = sqlite3.connect('file:' + str(ROOT / 'data_v4.db') + '?mode=ro', uri=True)
conn.row_factory = sqlite3.Row
personas_payload = {
    table: [dict(r) for r in conn.execute(f'SELECT * FROM {table}')]
    for table in ['persona_folders', 'personas']
}
conn.close()
write_json('config-templates/astrbot/personas.json', personas_payload)

# 4. Copy ALL plugin source files BYTE-FOR-BYTE (lossless: NEVER touch _conf_schema.json or code)
BLOCKED_DIRS = {
    '.git', '__pycache__', 'node_modules', '.venv', 'venv', 'site-packages',
    'logs', 'log', 'data', 'plugin_data', 'cache', '.cache', 'backups',
    'attachments', 'temp', 'generated', '.pytest_cache', '.mypy_cache',
    'tests', 'test',
}
BLOCKED_SUFFIXES = {'.pyc', '.pyo', '.db', '.db-wal', '.db-shm', '.sqlite', '.sqlite3', '.log', '.pem', '.key'}

plugin_count = 0
plugin_files_copied = 0
for p in sorted((ROOT / 'plugins').rglob('*')):
    rel = p.relative_to(ROOT / 'plugins')
    if p.is_symlink() or not p.is_file():
        continue
    if any(part in BLOCKED_DIRS or part.startswith('.env') for part in rel.parts):
        continue
    if p.suffix.lower() in BLOCKED_SUFFIXES:
        continue
    dest = STAGE / 'plugins' / rel
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(p, dest)
    plugin_files_copied += 1

# 5. Collect pip freeze requirements from astrbot container
pip_raw = subprocess.check_output(['docker', 'exec', 'astrbot', 'python', '-m', 'pip', 'freeze'], text=True)
deps = []
for line in sorted(set(pip_raw.splitlines())):
    line = line.strip()
    if re.fullmatch(r'[A-Za-z0-9_.-]+==[A-Za-z0-9_.+!-]+', line):
        if line.split('==', 1)[0].lower() not in ('astrbot', 'pip', 'uv'):
            deps.append(line)
dep_path = STAGE / 'deploy' / 'requirements-runtime.txt'
dep_path.parent.mkdir(parents=True, exist_ok=True)
dep_path.write_text('\n'.join(deps) + '\n', encoding='utf-8')

# 6. Build snapshot-manifest.json
def parse_simple_yaml(path):
    meta = {}
    if not path.is_file():
        return meta
    for line in path.read_text(encoding='utf-8', errors='replace').splitlines():
        if ':' in line and not line.startswith((' ', '\t', '#')):
            k, v = line.split(':', 1)
            k, v = k.strip(), v.strip().strip('"').strip("'")
            if k in ('name', 'display_name', 'version', 'author', 'repo') and v:
                meta[k] = v
    return meta

manifest = {
    'snapshot_date': datetime.datetime.now().strftime('%Y-%m-%d'),
    'snapshot_timestamp_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'timezone': 'Asia/Shanghai',
    'plugins': [],
    'containers': {},
    'excluded': [
        '聊天记录与记忆数据库 (data_v4.db 除 personas 外)',
        '知识库与运行附件 (knowledge_base, attachments, generated, temp)',
        'AstrBot 插件市场缓存 (plugins.json)',
        'QQ / 微信 / B站 登录态与 Cookie',
        'OAuth 凭据、API 密钥、语音 Voice ID、管理密码与 JWT 密钥',
        '原始日志、历史备份与服务器 SSH 凭据',
    ],
}

for d in sorted((ROOT / 'plugins').iterdir()):
    if not d.is_dir():
        continue
    plugin_count += 1
    rev = subprocess.run(['git', '-C', str(d), 'rev-parse', 'HEAD'], capture_output=True, text=True)
    meta = parse_simple_yaml(d / 'metadata.yaml')
    entry = {
        'directory': d.name,
        'version': meta.get('version'),
        'author': meta.get('author'),
        'repo': meta.get('repo'),
        'upstream_commit': rev.stdout.strip() if rev.returncode == 0 else None,
    }
    manifest['plugins'].append(entry)

ENV_ALLOW = {'TZ', 'NTQQ_MODE', 'NTQQ_PROTOCOL', 'NTQQ_SIGN_CDN', 'WEBUI_PORT'}
for cname in ['astrbot', 'llbot']:
    d = json.loads(subprocess.check_output(['docker', 'inspect', cname]))[0]
    img = json.loads(subprocess.check_output(['docker', 'image', 'inspect', d['Image']]))[0]
    env_map = {}
    for item in d['Config'].get('Env', []):
        if '=' in item:
            ek, ev = item.split('=', 1)
            if ek in ENV_ALLOW:
                env_map[ek] = ev
    manifest['containers'][cname] = {
        'digest': img['RepoDigests'][0] if img.get('RepoDigests') else d['Image'],
        'restart_policy': d['HostConfig']['RestartPolicy'],
        'environment': env_map,
    }

write_json('deploy/snapshot-manifest.json', manifest)
write_json('deploy/redaction-report.json', {
    'snapshot_date': manifest['snapshot_date'],
    'mode': 'surgical_config_only_lossless_plugins',
    'redacted_config_fields': sorted(set(redacted_paths)),
    'pattern_redacted_config_fields': sorted(set(pattern_redacted_paths)),
    'tracked_secret_values_checked': len(extracted_secrets),
    'leak_check_status': 'pending',
    'excluded': manifest['excluded'],
})

# 7. Defense-in-depth leak verification (FAIL loudly instead of corrupting source files!)
leaks = []
for f in STAGE.rglob('*'):
    if not f.is_file():
        continue
    try:
        txt = f.read_text(encoding='utf-8')
    except UnicodeDecodeError:
        continue
    rel = str(f.relative_to(STAGE)).replace('\\', '/')
    for secret_val in extracted_secrets:
        if secret_val in txt:
            leaks.append((rel, f'extracted_secret_len_{len(secret_val)}'))
    for pat in SECRET_VALUE_PATTERNS:
        if pat.search(txt):
            leaks.append((rel, f'pattern:{pat.pattern[:30]}'))

if leaks:
    shutil.rmtree(WORK, ignore_errors=True)
    print('LEAK_CHECK_FAILED', json.dumps(leaks, ensure_ascii=False), file=sys.stderr)
    sys.exit(2)

# Update leak_check_status to passed
rr_path = STAGE / 'deploy' / 'redaction-report.json'
rr = json.loads(rr_path.read_text(encoding='utf-8'))
rr['leak_check_status'] = 'passed_zero_leaks'
rr_path.write_text(json.dumps(rr, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

# 8. Package into temp tarball (readable by ubuntu user for SFTP)
with tarfile.open(TAR_PATH, 'w:gz') as tar:
    tar.add(STAGE, arcname='snapshot')
os.chmod(TAR_PATH, 0o600)
shutil.rmtree(STAGE)
# SFTP runs as the calling SSH user, not root.
if 'SUDO_UID' in os.environ:
    for path in (TAR_PATH, WORK):
        os.chown(path, int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID']))
print(json.dumps({
    'status': 'EXPORT_OK',
    'tar_path': str(TAR_PATH),
    'tar_bytes': TAR_PATH.stat().st_size,
    'plugins': plugin_count,
    'plugin_files': plugin_files_copied,
    'deps': len(deps),
    'redacted_fields': len(set(redacted_paths)),
    'secrets_verified_absent': len(extracted_secrets),
}, ensure_ascii=False))
'''


def safe_replace_dir(src: Path, dst: Path) -> None:
    tmp_old = dst.with_name(dst.name + ".old-swap")
    if tmp_old.exists():
        shutil.rmtree(tmp_old)
    if dst.exists():
        dst.rename(tmp_old)
    try:
        shutil.copytree(src, dst)
    except Exception:
        if dst.exists():
            shutil.rmtree(dst)
        if tmp_old.exists():
            tmp_old.rename(dst)
        raise
    else:
        if tmp_old.exists():
            shutil.rmtree(tmp_old)


def main() -> int:
    parser = argparse.ArgumentParser(description="Export a lossless, sanitized Lumi snapshot from the live server.")
    parser.add_argument("--skip-verify", action="store_true", help="Skip running verify_snapshot.py after export")
    args = parser.parse_args()

    cfg = load_server_config()
    client = connect_ssh(cfg, retries=8)
    remote_tar = None
    local_tmp = Path(tempfile.mkdtemp(prefix="lumi-snapshot-pull-"))
    try:
        print("[1/4] Running read-only lossless export on server...", flush=True)
        stdin, stdout, stderr = client.exec_command("sudo -n python3 -", timeout=180)
        stdin.write(REMOTE_EXPORT_SCRIPT)
        stdin.channel.shutdown_write()
        out_text = stdout.read().decode("utf-8", errors="replace").strip()
        err_text = stderr.read().decode("utf-8", errors="replace").strip()
        rc = stdout.channel.recv_exit_status()
        if rc != 0:
            print(f"Remote export failed (rc={rc}):\nSTDOUT:\n{out_text}\nSTDERR:\n{err_text}", file=sys.stderr)
            return rc

        import json
        info = json.loads(out_text.splitlines()[-1])
        if not re.fullmatch(r"/tmp/lumi-export-[a-zA-Z0-9_-]+/snapshot\.tar\.gz", info["tar_path"]):
            raise RuntimeError("Unexpected remote snapshot path")
        remote_tar = info["tar_path"]
        print(
            f"      Remote export OK: {info['plugins']} plugins ({info['plugin_files']} files), "
            f"{info['deps']} runtime deps, {info['redacted_fields']} config fields redacted, "
            f"{info['secrets_verified_absent']} secret values verified absent.",
            flush=True,
        )

        local_tar = local_tmp / "snapshot.tar.gz"
        print(f"[2/4] Downloading snapshot archive ({info['tar_bytes']} bytes) via SFTP...", flush=True)
        sftp = client.open_sftp()
        try:
            sftp.get(remote_tar, str(local_tar))
        finally:
            sftp.close()
    finally:
        if remote_tar:
            try:
                _, o, _ = client.exec_command(f"rm -f -- {remote_tar} && rmdir -- {remote_tar.rsplit('/', 1)[0]}", timeout=15)
                o.channel.recv_exit_status()
            except Exception:
                pass
        client.close()

    try:
        print("[3/4] Extracting into plugins/, config-templates/, and deploy/...", flush=True)
        extract_dir = local_tmp / "extracted"
        extract_dir.mkdir()
        with tarfile.open(local_tar, "r:gz") as tar:
            tar.extractall(extract_dir, filter="data")
        snap = extract_dir / "snapshot"

        safe_replace_dir(snap / "plugins", REPO_ROOT / "plugins")
        # Preserve the historical, offline SnowLuma template.
        safe_replace_dir(snap / "config-templates" / "astrbot", REPO_ROOT / "config-templates" / "astrbot")
        deploy_dir = REPO_ROOT / "deploy"
        deploy_dir.mkdir(parents=True, exist_ok=True)
        for fname in ("requirements-runtime.txt", "snapshot-manifest.json", "redaction-report.json"):
            shutil.copy2(snap / "deploy" / fname, deploy_dir / fname)
        print("      Updated plaintext repository trees successfully.", flush=True)
    finally:
        shutil.rmtree(local_tmp, ignore_errors=True)

    if not args.skip_verify:
        print("[4/4] Running automated snapshot verification...", flush=True)
        verify_script = REPO_ROOT / "scripts" / "verify_snapshot.py"
        res = subprocess.run([sys.executable, str(verify_script)], cwd=str(REPO_ROOT))
        return res.returncode

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
