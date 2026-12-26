"""配置：.env + 环境变量 + CLI 参数。

设计：
- AudioConfig / TranslationConfig / NetworkConfig 都是 `frozen=True`
  → 单一一份子 config 一旦创建就不能就地修改，避免"Orchestrator 跑着会话时
  SettingsDialog 偷偷改了 chunk_ms"这种数据竞争。
- 想"修改"一个子 config，必须用 `dataclasses.replace(cfg.audio, chunk_ms=80)`
  返回新副本，再把新副本赋回 `app_cfg.audio`。
- AppConfig 本身是可变容器（持有子 config 的引用），上层可以原子地换整个子 config。
- Credentials 也为 frozen，密钥轮换时替换整个对象。
- Orchestrator 在 __init__ 用 `dataclasses.replace(cfg)` 做浅拷贝快照，
  之后 GUI 再换 cfg.audio 不会影响正在跑的会话。
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field, replace
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from doppelvoice.audio.diagnostics import AudioStats

from dotenv import load_dotenv


def _resolve_project_root() -> Path:
    """寻找 .env / logs 等用户级文件的根目录。

    - PyInstaller bundle 模式（`sys.frozen` 为真）：
        ① 优先 `%APPDATA%/Doppelvoice/`（标准 Windows 用户数据目录，
           安装到 Program Files 也能写）
        ② 向后兼容：如果用户已在 .exe 同目录放过 .env，继续用那里
           （v0.2.x 默认行为）
        ③ macOS / Linux frozen：`~/.local/share/doppelvoice/` 或
           `~/Library/Application Support/Doppelvoice/`
    - 开发模式：源码 src/doppelvoice/config.py → parents[2] = 仓库根。
    """
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        # 向后兼容：v0.2.x 用户的 .env 已经在 exe 同目录 → 继续用那里
        if (exe_dir / ".env").exists():
            return exe_dir
        # 平台标准用户数据目录
        if sys.platform == "win32":
            base = Path(os.environ.get("APPDATA", str(Path.home() / "AppData/Roaming")))
        elif sys.platform == "darwin":
            base = Path.home() / "Library/Application Support"
        else:
            base = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local/share")))
        root = base / "Doppelvoice"
        root.mkdir(parents=True, exist_ok=True)
        return root
    return Path(__file__).resolve().parents[2]


PROJECT_ROOT = _resolve_project_root()
QWEN_MODEL = 'qwen3.8-livetranslate-flash-realtime'
QWEN_REGIONS = ('cn-beijing', 'ap-southeast-1')
PROVIDERS = ('doubao', 'qwen')


def valid_workspace(value: str) -> bool:
    """Workspace is exactly one DNS label, never a URL or host suffix."""
    return re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', value) is not None


@dataclass(frozen=True)
class Credentials:
    """API 凭据。frozen 防止 GUI 中途就地修改污染正在跑会话的 snapshot：
    所有覆写必须走 `cfg.credentials = replace(cfg.credentials, app_key=...)`，
    Orchestrator 拍 snapshot 后即与 GUI 后续修改隔离。"""
    app_key: str = field(default="", repr=False)
    access_key: str = field(default="", repr=False)
    resource_id: str = "volc.service_type.10053"
    # 保留旧版三个位置参数的顺序。
    api_key: str = field(default="", repr=False)
    # The provider travels with its own key in every immutable session snapshot.
    provider: str = 'doubao'
    workspace: str = ''
    region: str = 'cn-beijing'
    qwen_model: str = QWEN_MODEL

    @property
    def ready(self) -> bool:
        if self.provider == 'qwen':
            return bool(self.api_key.strip() and valid_workspace(self.workspace) and self.region in QWEN_REGIONS)
        return self.provider == 'doubao' and bool(self.api_key.strip() or
                                                  (self.app_key.strip() and self.access_key.strip()))

    @staticmethod
    def from_env(provider: str | None = None, *, allow_missing: bool = False) -> "Credentials":
        load_dotenv(PROJECT_ROOT / ".env", encoding='utf-8-sig')
        provider = provider or os.getenv('TRANSLATION_PROVIDER', 'doubao').strip().lower()
        if provider not in PROVIDERS:
            raise RuntimeError('TRANSLATION_PROVIDER 仅支持 doubao 或 qwen')
        if provider == 'qwen':
            cred = Credentials(provider='qwen', api_key=os.getenv('DASHSCOPE_API_KEY', '').strip(),
                               workspace=os.getenv('DASHSCOPE_WORKSPACE', '').strip(),
                               region=os.getenv('QWEN_REGION', 'cn-beijing').strip(),
                               qwen_model=os.getenv('QWEN_MODEL', QWEN_MODEL).strip())
            if not allow_missing and not cred.ready:
                raise RuntimeError('请配置千问 DASHSCOPE_API_KEY、DASHSCOPE_WORKSPACE 和正确的 QWEN_REGION')
            return cred
        resource_id = os.getenv("DOUBAO_RESOURCE_ID", "").strip() or "volc.service_type.10053"
        auth = os.getenv('DOUBAO_AUTH_MODE', '').strip()
        api_key = os.getenv("DOUBAO_API_KEY", "").strip()
        if api_key and auth != 'legacy':
            return Credentials(api_key=api_key, resource_id=resource_id)
        app_key = os.getenv("DOUBAO_APP_KEY", "").strip()
        access_key = os.getenv("DOUBAO_ACCESS_KEY", "").strip()
        if auth == 'api':
            app_key = access_key = ''
        if not allow_missing and (not app_key or not access_key):
            raise RuntimeError(
                "缺少豆包同传密钥。请设置 DOUBAO_API_KEY，"
                "或同时设置旧版 DOUBAO_APP_KEY 和 DOUBAO_ACCESS_KEY。"
            )
        return Credentials(app_key=app_key, access_key=access_key, resource_id=resource_id)


@dataclass(frozen=True)
class AudioConfig:
    input_device: Optional[str] = None          # 采集设备名子串匹配，None 用默认
    # 即使未配置豆包密钥、直接创建原声会话，也使用平台对应的虚拟输出。
    output_device: Optional[str] = field(
        default_factory=lambda: "BlackHole 2ch" if sys.platform == "darwin" else "CABLE Input"
    )
    input_sample_rate: int = 16000
    output_sample_rate: int = 48000               # 48kHz fullband opus（官方 demo 用 24000 但听感闷；48kHz 高频保留更好）
    channels: int = 1
    bits: int = 16
    chunk_ms: int = 80                            # 每包音频时长（与 sokuji/豆包参考值一致）
    jitter_buffer_ms: int = 120                   # 播放侧 jitter buffer（越小越快）
    # 0 = 关闭客户端 VAD（推荐，豆包服务端有自己的 VAD）。
    # 之前默认 0.010 会把首字辅音/气声当成静音过滤掉，每句首字延迟 +300-500ms。
    # 仅在嘈杂环境下用户主动调高时启用。
    silence_rms_threshold: float = 0.0
    output_format: str = "ogg_opus"               # 豆包 target_audio.format: 默认 ogg_opus（pcm 实测未响应）
    keepalive_ms: int = 80                        # 无人声时发送静音包维持会话
    output_mode: str = 'meeting'  # meeting / local / both
    monitor_device: str | None = None  # 试听设备须按完整名称匹配，不回落到系统默认
    stats: AudioStats | None = field(default=None, repr=False, compare=False)  # 仅会话快照使用
    restart_buffer_ms: int = 80
    playback_warn_s: float = 3.0
    playback_limit_s: float = 30.0
    playback_grace_s: float = 5.0
    capture_timeout_s: float = 5.0
    # The Mac speech controller enables these only for translated playback.
    level_translation: bool = False
    translation_trim_db: float = 0.0
    doubao_trim_db: int = 0
    qwen_trim_db: int = 0

    def __post_init__(self) -> None:
        if self.output_mode not in ('meeting', 'local', 'both'):
            raise ValueError('Unknown audio output mode')
        if any(not -6 <= value <= 6 for value in (self.doubao_trim_db, self.qwen_trim_db, self.translation_trim_db)):
            raise ValueError('Translation volume adjustment must be within ±6 dB')
        # 防御非法值：frozen 后用 ValueError 失败比下游 PortAudio 报-9997 友好
        if self.input_sample_rate <= 0:
            raise ValueError(f"input_sample_rate must be > 0, got {self.input_sample_rate}")
        if self.output_sample_rate <= 0:
            raise ValueError(f"output_sample_rate must be > 0, got {self.output_sample_rate}")
        if self.chunk_ms <= 0:
            raise ValueError(f"chunk_ms must be > 0, got {self.chunk_ms}")
        if self.jitter_buffer_ms < 0:
            raise ValueError(f"jitter_buffer_ms must be >= 0, got {self.jitter_buffer_ms}")
        if not all(isfinite(v) and v > 0 for v in (self.restart_buffer_ms, self.playback_warn_s,
                self.playback_limit_s, self.playback_grace_s, self.capture_timeout_s)):
            raise ValueError('Audio timing limits must be finite and positive')
        if self.playback_warn_s > self.playback_limit_s or max(
                self.jitter_buffer_ms, self.restart_buffer_ms) > self.playback_limit_s * 1000:
            raise ValueError('Playback thresholds must fit inside the buffer')
        if self.channels not in (1, 2):
            raise ValueError(f"channels must be 1 or 2, got {self.channels}")
        if self.bits not in (16, 24, 32):
            raise ValueError(f"bits must be 16/24/32, got {self.bits}")
        if not 0.0 <= self.silence_rms_threshold <= 1.0:
            raise ValueError(
                f"silence_rms_threshold must be in [0,1], got {self.silence_rms_threshold}"
            )
        if self.output_format not in ("ogg_opus", "pcm"):
            raise ValueError(f"output_format must be ogg_opus or pcm, got {self.output_format!r}")


@dataclass(frozen=True)
class TranslationConfig:
    source_language: str = "zh"
    target_language: str = "en"
    mode: str = "s2s"                             # "s2s" 语音到语音 / "s2t" 语音到文本
    voice_clone: bool = True
    speaker_id: str = ""                          # 豆包 AST proto 字段；空=默认克隆模式
                                                  # 可试 "clone" / "0" / "auto" / UUID 等
    # 关键：影响零样本音色克隆的还原度。
    #   true  → 服务端先降噪再喂模型，输入听起来更干净，但会磨平气声/共鸣等独特音色细节
    #   false → 输入原样喂模型，保留更多说话人特征，克隆更像本人（默认）
    # proto 字段为 optional bool，不显式发送时使用服务端默认值（推测为 true）
    denoise: bool = False


@dataclass(frozen=True)
class NetworkConfig:
    ws_url: str = "wss://openspeech.bytedance.com/api/v4/ast/v2/translate"
    connect_timeout_s: float = 15.0
    session_timeout_s: float = 10.0
    reconnect_base_s: float = 1.0
    reconnect_max_retries: int = 1  # Only before audio upload. Zero disables retry.
    startup_timeout_s: float = 25.0
    send_timeout_s: float = 10.0
    tail_idle_s: float = 20.0
    tail_limit_s: float = 60.0

    def __post_init__(self) -> None:
        if not all(isfinite(v) and v > 0 for v in (self.connect_timeout_s, self.session_timeout_s,
                self.reconnect_base_s, self.startup_timeout_s, self.send_timeout_s, self.tail_idle_s,
                self.tail_limit_s)):
            raise ValueError('Network timing limits must be finite and positive')
        if self.reconnect_max_retries not in (0, 1):
            raise ValueError('Only one pre-upload retry is permitted')


@dataclass
class AppConfig:
    """可变容器：持有 frozen 子 config 的引用。要更改子配置走 replace() 路径。"""
    credentials: Credentials
    audio: AudioConfig = field(default_factory=AudioConfig)
    translation: TranslationConfig = field(default_factory=TranslationConfig)
    network: NetworkConfig = field(default_factory=NetworkConfig)
    log_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "logs")
    log_level: str = "INFO"
    # 隐私敏感：默认关闭，开启后译音原始 ogg / 字幕文本会落盘
    dump_audio_to_disk: bool = False
    log_subtitle_text: bool = False
    hotkeys: bool = True
    warm: bool = True
    show_source: bool = True
    font_size: int = 21

    @property
    def provider(self) -> str:
        return self.credentials.provider

    @property
    def direction(self) -> str:
        source = 'auto' if self.provider == 'qwen' else self.translation.source_language
        return f'{source} → {self.translation.target_language}'

    @property
    def model(self) -> str:
        if self.provider == 'qwen':
            return self.credentials.qwen_model
        return self.credentials.resource_id

    @staticmethod
    def load(*, credentials: Credentials | None = None, allow_missing: bool = False) -> "AppConfig":
        load_dotenv(PROJECT_ROOT / ".env", encoding='utf-8-sig')
        if credentials is None:
            credentials = Credentials.from_env(allow_missing=True) if allow_missing else Credentials.from_env()
        cfg = AppConfig(credentials=credentials)
        # 选择性读环境变量覆盖默认；frozen 子 config 用 replace 重建
        translation_overrides: dict[str, object] = {}
        if src := os.getenv("SOURCE_LANG"):
            translation_overrides["source_language"] = src
        if tgt := os.getenv("TARGET_LANG"):
            translation_overrides["target_language"] = tgt
        if mode := os.getenv("MODE"):
            translation_overrides["mode"] = mode
        if sp := os.getenv("SPEAKER_ID"):
            translation_overrides["speaker_id"] = sp
        if dn := os.getenv("DENOISE"):
            translation_overrides["denoise"] = dn.lower() in ("1", "true", "yes")
        if clone := os.getenv('VOICE_CLONE'):
            translation_overrides['voice_clone'] = clone.lower() in ('1', 'true', 'yes')
        if translation_overrides:
            cfg.translation = replace(cfg.translation, **translation_overrides)

        audio_overrides: dict[str, object] = {}
        if dev_in := os.getenv("INPUT_DEVICE"):
            audio_overrides["input_device"] = dev_in
        if dev_out := os.getenv("OUTPUT_DEVICE"):
            audio_overrides["output_device"] = dev_out
        if monitor := os.getenv('MONITOR_DEVICE'):
            audio_overrides['monitor_device'] = monitor
        if route := os.getenv('OUTPUT_MODE'):
            if route not in ('meeting', 'local', 'both'):
                raise RuntimeError('OUTPUT_MODE 必须为 meeting / local / both')
            audio_overrides['output_mode'] = route
        for key, field_name, low, high in (
            ('DOUBAO_TRIM_DB', 'doubao_trim_db', -6, 6), ('QWEN_TRIM_DB', 'qwen_trim_db', -6, 6),
            ('CHUNK_MS', 'chunk_ms', 10, 1000), ('JITTER_MS', 'jitter_buffer_ms', 0, 5000),
            ('OUTPUT_RATE', 'output_sample_rate', 8000, 192000),
            ('SILENCE_THRESHOLD', 'silence_rms_threshold', 0, 1),
        ):
            if value := os.getenv(key):
                try:
                    number = float(value) if key == 'SILENCE_THRESHOLD' else int(value)
                    if low <= number <= high:
                        audio_overrides[field_name] = number
                except ValueError:
                    pass
        if audio_overrides:
            cfg.audio = replace(cfg.audio, **audio_overrides)

        if level := os.getenv("LOG_LEVEL"):
            cfg.log_level = level
        if os.getenv("DUMP_AUDIO", "").lower() in ("1", "true", "yes"):
            cfg.dump_audio_to_disk = True
        if os.getenv("LOG_SUBTITLE", "").lower() in ("1", "true", "yes"):
            cfg.log_subtitle_text = True
        cfg.hotkeys = os.getenv('GLOBAL_HOTKEYS', '1').lower() in ('1', 'true', 'yes')
        cfg.warm = os.getenv('PREWARM', '1').lower() in ('1', 'true', 'yes')
        cfg.show_source = os.getenv('SHOW_SOURCE', '1').lower() in ('1', 'true', 'yes')
        size = os.getenv('SUBTITLE_SIZE', '21')
        if size in ('18', '21', '24'):
            cfg.font_size = int(size)
        return cfg

    def snapshot(self) -> "AppConfig":
        """浅拷贝整个 AppConfig（子 config 是 frozen，引用即不可变）。
        Orchestrator 在 __init__ 用它隔离自己看到的 cfg 与 GUI 后续的修改。
        """
        return replace(self)
