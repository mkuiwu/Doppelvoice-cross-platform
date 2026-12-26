"""本地运行账本：只保存运行元数据，不保存录音、字幕或密钥。"""
from __future__ import annotations

import json
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from doppelvoice.config import PROJECT_ROOT
from doppelvoice.engine.usage import TokenUsage
from doppelvoice.utils.log import safe_error_message

PROVIDER_FILTERS = {'all': '全部服务商', 'doubao': '豆包', 'qwen': '千问', 'local': '本地'}
_REGION_NAMES = {'cn-beijing': '北京', 'ap-southeast-1': '新加坡'}
_LOCAL_MODES = {'raw', 'preview', 'selfcheck', 'tone'}


@dataclass(frozen=True)
class RunRecord:
    """一次用户可见运行的摘要。时间使用本地 ISO 字符串，便于人工检查。"""

    started_at: str
    mode: str
    status: str
    recorded_seconds: float = 0.0
    output_seconds: float = 0.0
    raw_seconds: float = 0.0
    input_audio_tokens: float = 0.0
    output_text_tokens: float = 0.0
    output_audio_tokens: float = 0.0
    cost: float = 0.0
    estimated_cost: float = 0.0
    reported: bool = False
    sent_bytes: int = 0
    received_bytes: int = 0
    input_device: str = ""
    output_device: str = ""
    error: str = ""
    provider: str = "doubao"
    model: str = ""
    region: str = ""
    currency: str = "CNY"
    direction: str = ''
    first_audio_ms: int | None = None

    def __post_init__(self) -> None:
        # 兼容旧账本；本地操作不归到当前选中的云服务商。
        if self.mode in _LOCAL_MODES:
            object.__setattr__(self, 'provider', 'local')
            object.__setattr__(self, 'model', '')
            object.__setattr__(self, 'region', '')

    @property
    def provider_name(self) -> str:
        return PROVIDER_FILTERS.get(self.provider, self.provider)

    @property
    def service_label(self) -> str:
        region = _REGION_NAMES.get(self.region, self.region)
        latency = f'首段译音 {self.first_audio_ms} ms' if self.first_audio_ms is not None else ''
        return ' · '.join(filter(None, (self.provider_name, self.model, region, self.direction, latency)))

    @property
    def received_audio(self) -> bool:
        # 旧版只有译音写入播放队列后才会报告溢出，有些记录没有时长。
        return self.mode == 'translation' and bool(
            self.received_bytes or self.output_seconds or self.first_audio_ms is not None
            or '译音播放缓存溢出' in str(self.error) or '译音播放缓存超过' in str(self.error))

    @property
    def failure_label(self) -> str:
        """按现有错误文本判断阶段；不改旧账本的状态或计费依据。"""
        if self.status != 'error' or self.mode not in ('translation', 'captions', 'check'):
            return ''
        error = str(self.error)
        # “等待译音播放完成超时”发生在本机，不能归到等待云端译音。
        if self.mode == 'translation' and any(s in error for s in ('译音播放', '播放设备', '输出设备')):
            return '播放失败'
        suffix = '超时' if '超时' in error or '超过总时限' in error else '失败'
        for stage, markers in (
            ('采集', ('采集', '麦克风', '输入设备', '录制授权', '录制权限')),
            ('解码', ('译音解码',)),
            # “音频已发送，等待翻译结果超时”不能判为发送失败。
            ('译音', ('等待译音',)),
            ('译文', ('等待译文', '等待字幕')),
            ('结果', ('等待翻译结果', '等待结果')),
            ('收尾', ('等待会话结束', '收尾')),
            ('握手', ('握手', 'SESSION_FAILED', '千问未确认')),
            ('发送', ('发送', '上传')),
            ('接收', ('会话接收',)),
            ('连接', ('连接',)),
            ('鉴权', ('鉴权',)),
            ('云端', ('同传错误', '服务返回错误', '服务暂时不可用', 'HTTP ', '会话提前结束', '会话错误',
                    '语音识别失败', '翻译未完成', '返回无效事件')),
        ):
            if any(marker in error for marker in markers):
                return stage + suffix
        return '会话超时' if '超时' in error else ''

    @property
    def failure_message(self) -> str:
        reason = safe_error_message(RuntimeError(self.error)) if self.error else ''
        label = self.failure_label
        if label == '播放失败' and self.received_audio:
            return '译音已返回，但本地播放失败，仍可能计费。' + reason
        if not label or label in reason:
            return reason
        return f'{label} · {reason}'

    @property
    def cost_unknown(self) -> bool:
        return self.mode in ('translation', 'captions') and not (self.reported or self.estimated_cost or self.cost)

    @property
    def cost_label(self) -> str:
        if self.cost_unknown:
            return '—'
        prefix = '¥' if self.currency == 'CNY' else f'{self.currency} '
        return f'{prefix}{self.cost:.5f}'

    @property
    def cost_source(self) -> str:
        if self.provider == 'local':
            return '本地'
        if self.mode == 'check':
            return '仅鉴权'
        if self.estimated_cost:
            return '回报+估算' if self.reported else '按时长估算'
        return '按回报折算' if self.reported else '未回报'

    @property
    def tokens(self) -> TokenUsage:
        return TokenUsage(self.input_audio_tokens, self.output_text_tokens, self.output_audio_tokens)

    @property
    def confirmed_cost(self) -> float:
        return max(0.0, self.cost - self.estimated_cost)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "RunRecord":
        fields = cls.__dataclass_fields__
        return cls(**{name: value[name] for name in fields if name in value})


def _now() -> datetime:
    return datetime.now().astimezone()


def format_duration(seconds: float) -> str:
    seconds = max(0, int(round(seconds)))
    if seconds < 60:
        return f"{seconds}s"
    minutes, remainder = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {remainder:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class UsageLedger:
    """线程安全的 JSON 账本；坏文件会被隔离，不能影响语音主流程。"""

    def __init__(self, path: Path | None = None, *, max_records: int | None = None):
        self.path = Path(path or (PROJECT_ROOT / "logs" / "usage.json"))
        self.max_records = max_records
        self._lock = threading.RLock()
        self._records: list[RunRecord] = []
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            rows = raw.get("records", raw) if isinstance(raw, dict) else raw
            if isinstance(rows, list):
                self._records = [RunRecord.from_dict(row) for row in rows if isinstance(row, dict)]
                if self.max_records:
                    self._records = self._records[-self.max_records :]
        except (FileNotFoundError, OSError, ValueError, TypeError, KeyError):
            self._records = []

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps({"version": 1, "records": [r.to_dict() for r in self._records]},
                                  ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def record(self, entry: RunRecord) -> None:
        with self._lock:
            self._records.append(entry)
            if self.max_records:
                self._records = self._records[-self.max_records :]
            try:
                self._save()
            except OSError:
                # 账本不可写不应阻断音频；本次记录仍保留在内存中。
                return

    def records(self, period: str = "all", provider: str = "all") -> list[RunRecord]:
        with self._lock:
            rows = list(self._records)
        if provider != 'all':
            rows = [r for r in rows if r.provider == provider]
        if period == "all":
            return rows
        now = _now()
        if period == "today":
            start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == 'last7':
            start = (now - timedelta(days=6)).replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == "week":
            start = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        elif period == "month":
            start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            return rows
        result: list[RunRecord] = []
        for row in rows:
            try:
                if datetime.fromisoformat(row.started_at).astimezone() >= start:
                    result.append(row)
            except ValueError:
                continue
        return result

    def summary(self, period: str = "all", provider: str = "all", *, currency: str = "CNY") -> dict[str, float | int]:
        rows = self.records(period, provider)
        translation = [r for r in rows if r.mode == "translation"]
        captions = [r for r in rows if r.mode == 'captions']
        amounts = [r for r in rows if r.currency == currency]
        return {
            "runs": len(rows),
            "success": sum(r.status == "success" for r in rows),
            "failed": sum(r.status in ("error", "no_output") for r in rows),
            "cancelled": sum(r.status == "cancelled" for r in rows),
            "translation_runs": len(translation),
            "translation_seconds": sum(r.recorded_seconds for r in translation),
            "caption_runs": len(captions),
            "caption_seconds": sum(r.recorded_seconds for r in captions),
            "caption_cost": sum(r.cost for r in captions if r.currency == currency),
            "output_seconds": sum(r.output_seconds for r in translation),
            "raw_seconds": sum(r.raw_seconds for r in rows if r.mode == "raw"),
            "cost": sum(r.cost for r in amounts),
            "confirmed_cost": sum(r.confirmed_cost for r in amounts),
            "estimated_cost": sum(r.estimated_cost for r in amounts),
            "unknown_runs": sum(r.cost_unknown for r in amounts),
        }

    def daily_totals(self, period: str = "week", provider: str = "all", *, currency: str = "CNY") -> list[tuple[str, float]]:
        totals: dict[str, float] = {}
        for row in self.records(period, provider):
            if row.currency != currency or row.cost_unknown:
                continue
            day = row.started_at[:10]
            totals[day] = totals.get(day, 0.0) + row.cost
        return sorted(totals.items())


def new_record(*, mode: str, status: str, tokens: TokenUsage | None = None, **kwargs: Any) -> RunRecord:
    usage = tokens or TokenUsage()
    return RunRecord(
        started_at=kwargs.pop("started_at", _now().isoformat(timespec="seconds")),
        mode=mode,
        status=status,
        input_audio_tokens=usage.input_audio,
        output_text_tokens=usage.output_text,
        output_audio_tokens=usage.output_audio,
        **kwargs,
    )
