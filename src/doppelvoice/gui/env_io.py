"""读写 .env 文件（保留注释和未触碰的 key）。"""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from doppelvoice.config import AppConfig, Credentials, PROJECT_ROOT, PROVIDERS


def env_path() -> Path:
    return PROJECT_ROOT / ".env"


def _dequote(value: str) -> str:
    """只剥离一对**匹配的**首尾引号，保留内部空格。

    之前的 `.strip().strip('"').strip("'")` 三连会：
      - 把不匹配的引号也吃掉（`"'weird'"` 会变 `weird`，dotenv 是 `'weird'`）
      - 内部 padding 被外层 strip 暴露后再次脱掉（`"  spaced  "` 变 `  spaced  `
        而 dotenv 给 `spaced`）
    现在严格遵守 python-dotenv 行为：只匹配成对引号，否则原样返回。
    """
    s = value.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ("'", '"'):
        return s[1:-1]
    return s


def read_env() -> dict[str, str]:
    p = env_path()
    if not p.exists():
        return {}
    out: dict[str, str] = {}
    for line in p.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        out[k.strip()] = _dequote(v)
    return out


def write_env(updates: dict[str, str], *, preserve_unknown: bool = True) -> None:
    """把 updates 合并写回 .env。
    - preserve_unknown=True 时保留 .env 里我们没改的那些行（包括注释）
    """
    if any(any(ch in value for ch in '\r\n\0') or '${' in value for value in updates.values()):
        raise ValueError('配置值中不能包含换行、空字符或变量引用')
    p = env_path()
    existing_lines: list[str] = []
    seen_keys: set[str] = set()

    if preserve_unknown and p.exists():
        for line in p.read_text(encoding="utf-8-sig").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                existing_lines.append(line)
                continue
            if "=" in stripped:
                k = stripped.split("=", 1)[0].strip()
                if k in updates:
                    # 用新值替换
                    new_val = updates[k]
                    existing_lines.append(f"{k}={new_val}")
                    seen_keys.add(k)
                else:
                    existing_lines.append(line)

    # 追加新增 key
    for k, v in updates.items():
        if k not in seen_keys:
            existing_lines.append(f"{k}={v}")

    # 原子写：先写同目录临时文件再 os.replace —— 防止崩溃中途截断密钥
    payload = "\n".join(existing_lines) + "\n"
    tmp_fd, tmp_path = tempfile.mkstemp(
        prefix=".env.", suffix=".tmp", dir=str(p.parent)
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8-sig", newline="") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, p)
        # 尽量收紧权限（POSIX 有效；Windows 上 chmod 行为受限，不强求）
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def has_credentials(cred: Credentials | None = None) -> bool:
    """运行中使用配置快照，避免每轮热键检测读盘；无参时只检查 .env。"""
    if cred is None:
        env = read_env()
        if env.get('TRANSLATION_PROVIDER', '').lower() == 'qwen':
            return Credentials(provider='qwen', api_key=env.get('DASHSCOPE_API_KEY', ''),
                               workspace=env.get('DASHSCOPE_WORKSPACE', ''),
                               region=env.get('QWEN_REGION', 'cn-beijing')).ready
        mode = env.get('DOUBAO_AUTH_MODE', '')
        cred = Credentials(api_key='' if mode == 'legacy' else env.get("DOUBAO_API_KEY", ""),
                           app_key='' if mode == 'api' else env.get("DOUBAO_APP_KEY", ""),
                           access_key='' if mode == 'api' else env.get("DOUBAO_ACCESS_KEY", ""))
    return cred.ready


def select_provider(cfg: AppConfig, provider: str) -> Credentials:
    if provider == cfg.provider:
        return cfg.credentials
    return Credentials.from_env(provider, allow_missing=True)


def remember_provider(provider: str) -> None:
    if provider not in PROVIDERS:
        raise ValueError('Unknown translation provider')
    write_env({'TRANSLATION_PROVIDER': provider})
    os.environ['TRANSLATION_PROVIDER'] = provider
