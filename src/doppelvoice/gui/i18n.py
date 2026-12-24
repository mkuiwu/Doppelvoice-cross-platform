"""国际化 / Internationalization."""
from __future__ import annotations

import locale
from typing import Callable, Literal

from PySide6.QtCore import QObject, Signal

Language = Literal["zh", "en"]

TRANSLATIONS: dict[Language, dict[str, str]] = {
    "zh": {
        "app.title": "Doppelvoice",
        "app.subtitle": "端到端实时语音翻译 + 0样本音色克隆",
        # menu
        "menu.file": "文件",
        "menu.file.settings": "设置…",
        "menu.file.exit": "退出",
        "menu.view": "视图",
        "menu.view.theme.dark": "深色主题",
        "menu.view.theme.light": "浅色主题",
        "menu.lang": "语言",
        "menu.lang.zh": "简体中文",
        "menu.lang.en": "English",
        "menu.help": "帮助",
        "menu.help.about": "关于",
        "menu.help.docs": "文档",
        # toolbar / actions
        "action.start": "开始同传",
        "action.stop": "停止",
        "action.settings": "设置",
        "action.refresh_devices": "刷新设备",
        "action.clear_subtitles": "清空字幕",
        # status pill
        "status.idle": "空闲",
        "status.hold": "按键翻译",
        "status.raw": "原声直通 · 不经豆包",
        "status.selfcheck": "本地自检",
        "status.finishing": "正在收尾",
        "ptt.hotkeys": "启用全局按住说话：右 Alt 翻译 · 先按右 Ctrl 再按右 Alt 直通原声",
        "ptt.default_input": "系统默认麦克风",
        "ptt.select_output": "请选择虚拟麦输出（如 CABLE Input），或切换到「仅本地试听」。",
        "ptt.select_monitor": "请选择本地耳机。未找到设备时，请连接耳机后刷新。",
        "ptt.selfcheck.record": "录 5 秒并回放",
        "ptt.selfcheck.cancel": "取消自检",
        "ptt.selfcheck.local_only": "请先切换到「仅本地试听」",
        "ptt.usage": "原声 {raw}s · 翻译 {sent}s → {played}s · 回报 Token（入音/出文/出音）{tokens} · {missing} 次估算 · 约 ¥{cost}",
        "status.opening_audio": "打开音频设备",
        "status.audio_ready": "音频就绪",
        "status.connecting": "连接服务",
        "status.session_starting": "建立会话",
        "status.running": "运行中",
        "status.stopped": "已停止",
        "status.error": "错误",
        # config row
        "config.input_device": "麦克风",
        "config.output_device": "虚拟麦输出",
        "config.output_mode": "输出模式",
        "config.mode.meeting": "仅会议输出",
        "config.mode.local": "仅本地试听",
        "config.mode.both": "会议 + 耳返",
        "config.monitor_device": "本地耳机",
        "config.pick_monitor": "选择耳机",
        "config.pick_output": "选择虚拟麦，或改用本地试听",
        "config.monitor_hint": "仅本地试听不发往虚拟麦。翻译仍会上传豆包，原声不会。请戴耳机避免回声。",
        "config.source_lang": "源语言",
        "config.target_lang": "目标语言",
        "config.lang.zh": "中文",
        "config.lang.en": "英文",
        "config.lang.ja": "日语",
        "config.lang.id": "印尼语",
        "config.lang.es": "西班牙语",
        "config.lang.pt": "葡萄牙语",
        "config.lang.de": "德语",
        "config.lang.fr": "法语",
        "config.lang.zhen": "中英互译",
        # subtitles
        "subtitle.source": "原文",
        "subtitle.target": "译文",
        # stats
        "stats.sentences": "句",
        "stats.audio_received": "译音",
        "stats.audio_level": "输入电平",
        "stats.output_level": "输出电平",
        # device tooltip
        "device.tooltip.backend": "后端",
        # settings dialog
        "settings.title": "设置",
        "settings.tab.api": "API 凭据",
        "settings.tab.audio": "音频",
        "settings.tab.advanced": "高级",
        "settings.api.app_key": "App Key",
        "settings.api.access_key": "Access Key",
        "settings.api.resource_id": "Resource ID",
        "settings.api.help": "填豆包语音 API Key，或旧版 App Key + Access Key。API Key 优先。保存会将密钥写入本地 .env 明文文件。原声无需密钥。",
        "settings.api.console_link": "打开控制台",
        "settings.api.test": "测试连接",
        "settings.api.test.testing": "测试中…",
        "settings.api.test.ok": "✓ 连接成功，鉴权通过",
        "settings.api.test.fail": "✗ 失败：{error}",
        "settings.audio.chunk_ms": "每包大小 (ms)",
        "settings.audio.jitter_ms": "Jitter buffer (ms)",
        "settings.audio.rms_gate": "静音门限",
        "settings.audio.input_sr": "输入采样率",
        "settings.audio.output_sr": "输出采样率",
        "settings.advanced.speaker_id": "Speaker ID（实验性，留空使用默认）",
        "settings.advanced.denoise": "服务端降噪（关闭可保留更多音色细节，克隆更像本人）",
        "settings.advanced.denoise.tip": "默认关闭。开启后服务端会在送入克隆模型前清理输入，"
                                         "听起来更干净但会磨平气声/共鸣等独特特征。",
        "settings.advanced.dump_audio": "调试：译音原始 ogg 落盘",
        "settings.advanced.log_subtitle": "调试：字幕文本写入日志",
        "settings.advanced.warning": "⚠ 启用调试落盘会把语音内容明文存到磁盘，仅用于排查问题",
        "settings.save": "保存",
        "settings.cancel": "取消",
        "settings.saved": "设置已保存到 .env",
        # error / dialog
        "dialog.confirm_quit": "正在同传中，确认退出？",
        "dialog.error.title": "错误",
        "dialog.error.no_credentials": "未配置 API 密钥，请打开设置填写。",
        "dialog.about.title": "关于 Doppelvoice",
        "dialog.about.body": (
            "Doppelvoice v{version}\n\n"
            "你的声音，跨越语言。\n"
            "端到端实时语音翻译 + 0 样本音色克隆\n"
            "支持 9 种语言：中 / 英 / 日 / 印尼 / 西 / 葡 / 德 / 法 + 中英互译\n\n"
            "基于字节豆包同声传译 2.0 (Seed LiveInterpret 2.0)\n"
            "MIT License"
        ),
    },
    "en": {
        "app.title": "Doppelvoice",
        "app.subtitle": "End-to-end speech translation with voice cloning",
        # menu
        "menu.file": "File",
        "menu.file.settings": "Settings…",
        "menu.file.exit": "Exit",
        "menu.view": "View",
        "menu.view.theme.dark": "Dark theme",
        "menu.view.theme.light": "Light theme",
        "menu.lang": "Language",
        "menu.lang.zh": "简体中文",
        "menu.lang.en": "English",
        "menu.help": "Help",
        "menu.help.about": "About",
        "menu.help.docs": "Documentation",
        # toolbar / actions
        "action.start": "Start",
        "action.stop": "Stop",
        "action.settings": "Settings",
        "action.refresh_devices": "Refresh devices",
        "action.clear_subtitles": "Clear",
        # status pill
        "status.idle": "Idle",
        "status.hold": "Push to translate",
        "status.raw": "Passthrough · no Doubao",
        "status.selfcheck": "Local test",
        "status.finishing": "Finishing",
        "ptt.hotkeys": "Global push to talk: right Alt to translate · Hold right Ctrl first, then right Alt for passthrough",
        "ptt.default_input": "System default microphone",
        "ptt.select_output": "Select a virtual output (e.g. CABLE Input) or switch to Local preview only.",
        "ptt.select_monitor": "Select headphones. If none are listed, connect them and refresh devices.",
        "ptt.selfcheck.record": "Record 5s and replay",
        "ptt.selfcheck.cancel": "Cancel self-check",
        "ptt.selfcheck.local_only": "Switch to Local preview only first",
        "ptt.usage": "Local {raw}s · Translation {sent}s → {played}s · Tokens (in/text/audio) {tokens} · {missing} estimated · ~¥{cost}",
        "status.opening_audio": "Opening audio",
        "status.audio_ready": "Audio ready",
        "status.connecting": "Connecting",
        "status.session_starting": "Starting session",
        "status.running": "Running",
        "status.stopped": "Stopped",
        "status.error": "Error",
        # config row
        "config.input_device": "Microphone",
        "config.output_device": "Virtual mic output",
        "config.output_mode": "Output mode",
        "config.mode.meeting": "Meeting only",
        "config.mode.local": "Local preview only",
        "config.mode.both": "Meeting + monitor",
        "config.monitor_device": "Headphones",
        "config.pick_monitor": "Select headphones",
        "config.pick_output": "Select virtual mic or use local preview",
        "config.monitor_hint": "Local preview skips the virtual mic. Translation still sends audio to Doubao; passthrough does not. Use headphones to prevent feedback.",
        "config.source_lang": "Source",
        "config.target_lang": "Target",
        "config.lang.zh": "Chinese",
        "config.lang.en": "English",
        "config.lang.ja": "Japanese",
        "config.lang.id": "Indonesian",
        "config.lang.es": "Spanish",
        "config.lang.pt": "Portuguese",
        "config.lang.de": "German",
        "config.lang.fr": "French",
        "config.lang.zhen": "ZH ⇄ EN auto",
        # subtitles
        "subtitle.source": "Source",
        "subtitle.target": "Translation",
        # stats
        "stats.sentences": "sent.",
        "stats.audio_received": "Audio",
        "stats.audio_level": "Input level",
        "stats.output_level": "Output level",
        # device tooltip
        "device.tooltip.backend": "Backend",
        # settings
        "settings.title": "Settings",
        "settings.tab.api": "API credentials",
        "settings.tab.audio": "Audio",
        "settings.tab.advanced": "Advanced",
        "settings.api.app_key": "App Key",
        "settings.api.access_key": "Access Key",
        "settings.api.resource_id": "Resource ID",
        "settings.api.help": "Enter a Doubao Voice API Key (preferred) or both legacy keys. Saving stores keys in plain text in .env. Local passthrough requires no key.",
        "settings.api.console_link": "Open Console",
        "settings.api.test": "Test connection",
        "settings.api.test.testing": "Testing…",
        "settings.api.test.ok": "✓ Connected — authentication OK",
        "settings.api.test.fail": "✗ Failed: {error}",
        "settings.audio.chunk_ms": "Chunk size (ms)",
        "settings.audio.jitter_ms": "Jitter buffer (ms)",
        "settings.audio.rms_gate": "RMS silence gate",
        "settings.audio.input_sr": "Input sample rate",
        "settings.audio.output_sr": "Output sample rate",
        "settings.advanced.speaker_id": "Speaker ID (experimental, blank = default)",
        "settings.advanced.denoise": "Server-side denoise (off = keep voice-clone details)",
        "settings.advanced.denoise.tip": "Off by default. When on, the server cleans the input before "
                                         "the cloning model — sounds cleaner but flattens breath, resonance "
                                         "and other unique characteristics.",
        "settings.advanced.dump_audio": "Debug: dump translated audio (ogg) to disk",
        "settings.advanced.log_subtitle": "Debug: write subtitle text to log files",
        "settings.advanced.warning": "⚠ Debug persistence stores raw speech content on disk; for troubleshooting only.",
        "settings.save": "Save",
        "settings.cancel": "Cancel",
        "settings.saved": "Settings saved to .env",
        # dialog
        "dialog.confirm_quit": "A session is running. Quit anyway?",
        "dialog.error.title": "Error",
        "dialog.error.no_credentials": "API credentials not configured. Open Settings to enter them.",
        "dialog.about.title": "About Doppelvoice",
        "dialog.about.body": (
            "Doppelvoice v{version}\n\n"
            "Your voice, in any language.\n"
            "End-to-end speech-to-speech translation with zero-shot voice cloning.\n"
            "9 languages: zh / en / ja / id / es / pt / de / fr + bilingual ZH⇄EN auto.\n\n"
            "Powered by ByteDance Doubao Simultaneous Interpretation 2.0\n"
            "MIT License"
        ),
    },
}


def detect_system_language() -> Language:
    """跳系统语言：中文系统返回 'zh'，其余返回 'en'。

    Python 3.11+ 标记 locale.getdefaultlocale() 为 deprecated，改用 getlocale()。
    """
    try:
        loc = locale.getlocale()[0] or ""
    except Exception:
        loc = ""
    return "zh" if loc.lower().startswith("zh") else "en"


class I18n(QObject):
    """全局翻译表，发 Signal 通知 GUI 重绘文案。"""
    language_changed = Signal(str)

    def __init__(self, lang: Language | None = None):
        super().__init__()
        self._lang: Language = lang or detect_system_language()

    @property
    def lang(self) -> Language:
        return self._lang

    def set_language(self, lang: Language) -> None:
        if lang == self._lang:
            return
        self._lang = lang
        self.language_changed.emit(lang)

    def t(self, key: str, **kwargs: str) -> str:
        text = TRANSLATIONS[self._lang].get(key) or TRANSLATIONS["en"].get(key) or key
        if kwargs:
            try:
                return text.format(**kwargs)
            except (KeyError, IndexError):
                return text
        return text


# 全局单例（模块加载时初始化为系统语言）
i18n = I18n()


def t(key: str, **kwargs: str) -> str:
    """便捷函数。"""
    return i18n.t(key, **kwargs)
