"""Automated integrity and security verification for the Lumi plaintext repository."""
from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

VALID_SCHEMA_TYPES = {
    "string", "int", "float", "bool", "list", "object", "dict", "text", "template_list",
}

SENSITIVE_CONFIG_KEY_RE = re.compile(
    r"("
    r"api.?keys?|secret|password|passwd|credential|cookie|"
    r"sessdata|bili_jct|buvid3|buvid4|dede_user_id|csrf|"
    r"access.?token|refresh.?token|authorization|private.?key|"
    r"voice.?id|webui.?token|jwt_secret|ws_reverse_token|"
    r"weixin_oc_token|weixin_oc_sync_buf|weixin_oc_context_tokens|"
    r"oauth_access_token|oauth_refresh_token|oauth_account_id|oauth_expires_at|"
    r"sync_buf|^token$|^auth$|^key$|^seed$|^totp$"
    r")",
    re.I,
)

SECRET_PATTERNS = [
    ("OpenAI/API key", re.compile(r"sk-[A-Za-z0-9_-]{20,}")),
    ("GitHub token", re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}")),
    ("JWT token", re.compile(r"eyJ[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{15,}")),
    ("Private key PEM", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def is_empty_value(val: object) -> bool:
    return val in ("", None, [], {})


def check_config_sensitive_fields(val: object, path: str, errors: list[str]) -> None:
    if isinstance(val, dict):
        for k, x in val.items():
            cur = f"{path}.{k}"
            if SENSITIVE_CONFIG_KEY_RE.search(k):
                if isinstance(x, (str, list, dict)) and not is_empty_value(x):
                    errors.append(f"Non-empty sensitive config field: {cur}")
            else:
                check_config_sensitive_fields(x, cur, errors)
    elif isinstance(val, list):
        for idx, x in enumerate(val):
            check_config_sensitive_fields(x, f"{path}[{idx}]", errors)


def strip_jsonc_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return text


def check_schema_dict(obj: dict, rel: str, errors: list[str], prefix: str = "") -> None:
    for k, v in obj.items():
        cur = f"{prefix}.{k}" if prefix else k
        if not isinstance(v, dict):
            continue
        if len(v) == 0:
            errors.append(f"Empty schema definition in {rel}: {cur}")
            continue
        t = v.get("type")
        if t == "REDACTED":
            errors.append(f"Corrupted schema type=REDACTED in {rel}: {cur}")
        elif isinstance(t, str) and t not in VALID_SCHEMA_TYPES:
            errors.append(f"Unexpected schema type={t!r} in {rel}: {cur}")
        if isinstance(v.get("items"), dict):
            check_schema_dict(v["items"], rel, errors, cur + ".items")


def main() -> int:
    errors: list[str] = []
    stats = {
        "py_files": 0,
        "json_files": 0,
        "schemas": 0,
        "configs": 0,
        "text_files_scanned": 0,
    }

    # Load local server IP/paths if .local/server.json exists, to make sure none leaked into tracked files
    forbidden_literals: list[tuple[str, str]] = []
    local_cfg_path = REPO_ROOT / ".local" / "server.json"
    if local_cfg_path.is_file():
        lcfg = json.loads(local_cfg_path.read_text(encoding="utf-8-sig"))
        if lcfg.get("host") and lcfg["host"] != "YOUR_SERVER_IP":
            forbidden_literals.append(("Hardcoded server IP", str(lcfg["host"])))
        if lcfg.get("private_key_path"):
            forbidden_literals.append(("Hardcoded private key path", str(lcfg["private_key_path"])))
            parent_dir = str(Path(lcfg["private_key_path"]).parent)
            if len(parent_dir) > 10:
                forbidden_literals.append(("Hardcoded external work dir", parent_dir))

    # 1. Python AST & compile check
    for folder in ("plugins", "deploy", "scripts"):
        base = REPO_ROOT / folder
        if not base.exists():
            continue
        for py in sorted(base.rglob("*.py")):
            if "__pycache__" in py.parts:
                continue
            stats["py_files"] += 1
            rel = str(py.relative_to(REPO_ROOT)).replace("\\", "/")
            try:
                src = py.read_text(encoding="utf-8-sig")
                tree = ast.parse(src, filename=rel)
                compile(tree, rel, "exec")
            except Exception as exc:
                errors.append(f"Python syntax error in {rel}: {exc}")

    # 2. JSON validity & _conf_schema.json integrity
    for folder in ("plugins", "config-templates", "deploy", "scripts"):
        base = REPO_ROOT / folder
        if not base.exists():
            continue
        for jf in sorted(base.rglob("*.json")):
            if "__pycache__" in jf.parts or "runtime" in jf.parts:
                continue
            stats["json_files"] += 1
            rel = str(jf.relative_to(REPO_ROOT)).replace("\\", "/")
            try:
                raw_json = jf.read_text(encoding="utf-8-sig")
                if jf.name.startswith("tsconfig"):
                    raw_json = strip_jsonc_comments(raw_json)
                data = json.loads(raw_json)
            except Exception as exc:
                errors.append(f"Invalid JSON in {rel}: {exc}")
                continue
            if jf.name == "_conf_schema.json" and isinstance(data, dict):
                stats["schemas"] += 1
                check_schema_dict(data, rel, errors)
            if folder == "config-templates" and jf.name != "personas.json":
                stats["configs"] += 1
                check_config_sensitive_fields(data, rel, errors)

    # 3. Zero unintended REDACTED in plugins/ and config-templates/
    for folder in ("plugins", "config-templates"):
        base = REPO_ROOT / folder
        if not base.exists():
            continue
        for f in sorted(base.rglob("*")):
            if not f.is_file() or "__pycache__" in f.parts:
                continue
            try:
                txt = f.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            rel = str(f.relative_to(REPO_ROOT)).replace("\\", "/")
            # Ignore legitimate log-masking token "[REDACTED]" in plugin source code
            cleaned_txt = txt.replace("[REDACTED]", "")
            if "REDACTED" in cleaned_txt:
                errors.append(f"Unexpected 'REDACTED' found in {rel} (count={cleaned_txt.count('REDACTED')})")

    # 4. Secret regex & forbidden local literal scan across all tracked content
    tracked_roots = [
        REPO_ROOT / "plugins",
        REPO_ROOT / "config-templates",
        REPO_ROOT / "deploy",
        REPO_ROOT / "scripts",
        REPO_ROOT / "docs",
    ]
    tracked_files = list(REPO_ROOT.glob("*.md"))
    for tr in tracked_roots:
        if tr.exists():
            tracked_files.extend(p for p in tr.rglob("*") if p.is_file() and "__pycache__" not in p.parts and "runtime" not in p.parts)

    for f in sorted(set(tracked_files)):
        if f.name == "MIGRATION_NOTES.md":
            continue  # Temporary handover note; will be removed before/after final sync
        try:
            txt = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        stats["text_files_scanned"] += 1
        rel = str(f.relative_to(REPO_ROOT)).replace("\\", "/")
        for label, pat in SECRET_PATTERNS:
            if pat.search(txt):
                # Ignore regex definitions inside export_snapshot.py / verify_snapshot.py themselves
                if rel in ("scripts/export_snapshot.py", "scripts/verify_snapshot.py"):
                    continue
                errors.append(f"Potential {label} detected in {rel}")
        for label, lit in forbidden_literals:
            if lit in txt:
                errors.append(f"{label} leaked into {rel}")

    # 5. Dry-run deploy/prepare.py in an isolated temp directory if deploy/prepare.py exists
    prepare_py = REPO_ROOT / "deploy" / "prepare.py"
    if prepare_py.is_file() and (REPO_ROOT / "plugins").is_dir() and (REPO_ROOT / "config-templates").is_dir():
        with tempfile.TemporaryDirectory(prefix="lumi-prepare-check-") as td:
            res = subprocess.run(
                [sys.executable, str(prepare_py), "--runtime-dir", str(Path(td) / "runtime")],
                cwd=str(REPO_ROOT / "deploy"),
                capture_output=True,
                text=True,
            )
            if res.returncode != 0:
                errors.append(f"deploy/prepare.py dry-run failed: {res.stdout}\n{res.stderr}")

    print(
        f"Verification summary: py={stats['py_files']}, json={stats['json_files']}, "
        f"schemas={stats['schemas']}, configs={stats['configs']}, scanned={stats['text_files_scanned']}"
    )
    if errors:
        print(f"FAILED with {len(errors)} error(s):", file=sys.stderr)
        for err in errors:
            print("  -", err, file=sys.stderr)
        return 1

    print("ALL_CHECKS_PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
