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
        "action.usage": "运行统计",
        "action.restart": "重启",
        "action.refresh_devices": "刷新设备",
        "action.clear_subtitles": "清空字幕",
        # status pill
        "status.idle": "空闲",
        "status.hold": "按键翻译",
        "status.raw": "原声直通 · 本地处理",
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
        "config.mode.meeting": "仅虚拟麦输出",
        "config.mode.local": "仅本地试听",
        "config.mode.both": "虚拟麦 + 耳返",
        "config.monitor_device": "本地耳机",
        "config.pick_monitor": "选择耳机",
        "config.pick_output": "选择虚拟麦，或改用本地试听",
        "config.monitor_hint": "仅本地试听不发往虚拟麦。翻译仍会上传到所选服务商，原声不会。请戴耳机避免回声。",
        "config.lang.auto": "自动识别",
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
        "settings.provider.label": "翻译服务商",
        "settings.provider.doubao": "豆包同传",
        "settings.provider.qwen": "阿里云千问",
        "settings.provider.qwen.api_key": "DashScope API Key",
        "settings.provider.qwen.workspace": "业务空间 ID",
        "settings.provider.qwen.region": "地域",
        "settings.provider.qwen.beijing": "北京",
        "settings.provider.qwen.singapore": "新加坡",
        "settings.provider.qwen.test_hint": "千问：实时翻译 · 固定模型 qwen3.8",
        "settings.provider.qwen.help": "先选地域、填写百炼业务空间 ID，再填对应 API Key。保存时仅更新当前服务商，密钥明文写入本地 .env。",
        "settings.provider.qwen.invalid_workspace": "请输入有效的千问业务空间 ID",
        "settings.provider.switched": "已切换到 {provider}",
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
            "GPL-3.0 License"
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
        "action.usage": "Usage",
        "action.restart": "Restart",
        "action.refresh_devices": "Refresh devices",
        "action.clear_subtitles": "Clear",
        # status pill
        "status.idle": "Idle",
        "status.hold": "Push to translate",
        "status.raw": "Passthrough · local only",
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
        "config.mode.meeting": "Virtual mic only",
        "config.mode.local": "Local preview only",
        "config.mode.both": "Virtual mic + monitor",
        "config.monitor_device": "Headphones",
        "config.pick_monitor": "Select headphones",
        "config.pick_output": "Select virtual mic or use local preview",
        "config.monitor_hint": "Local preview skips the virtual mic. Translation sends audio to the selected provider, passthrough does not. Use headphones to prevent feedback.",
        "config.lang.auto": "Auto-detect",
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
        "settings.provider.label": "Translation provider",
        "settings.provider.doubao": "Doubao Live Interpretation",
        "settings.provider.qwen": "Alibaba Qwen",
        "settings.provider.qwen.api_key": "DashScope API Key",
        "settings.provider.qwen.workspace": "Workspace ID",
        "settings.provider.qwen.region": "Region",
        "settings.provider.qwen.beijing": "Beijing",
        "settings.provider.qwen.singapore": "Singapore",
        "settings.provider.qwen.test_hint": "Qwen: live translation · fixed qwen3.8 model",
        "settings.provider.qwen.help": "Select the region and workspace ID first, then enter the matching DashScope API Key. Save updates only the selected provider and stores its key in plain text in .env.",
        "settings.provider.qwen.invalid_workspace": "Enter a valid Qwen workspace ID",
        "settings.provider.switched": "Switched to {provider}",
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
            "GPL-3.0 License"
        ),
    },
}


_PREFERENCES = {
    'caption': ('偏好设置', 'Preferences'), 'save': ('保存设置', 'Save settings'),
    'providers': ('翻译服务商', 'Translation providers'), 'audio': ('音频与设备', 'Audio & devices'),
    'language': ('语言与音色', 'Language & voice'), 'advanced': ('高级设置', 'Advanced'),
    'providers.hint': ('管理翻译服务和凭据，待机时可切换。', 'Select one active provider while idle.'),
    'audio.hint': ('选择声音从哪里来，发送到哪里。', 'Choose your microphone and audio outputs.'),
    'language.hint': ('设置翻译方向和译音的呈现方式。', 'Set the target language, voice and captions.'),
    'advanced.hint': ('管理快捷键和本地诊断选项。', 'Configure hotkeys and local diagnostics.'),
    'back': ('返回主面板', 'Back to main panel'), 'choose': ('选择服务商', 'Choose a provider'),
    'credentials': ('连接配置', 'Connection settings'), 'legacy': ('旧版双密钥', 'Legacy key pair'),
    'auth': ('认证方式', 'Authentication'), 'warm': ('预热并复用连接', 'Warm connection'),
    'warm.hint': ('仅预热连接，不开麦；空闲 60 秒后释放', 'No mic capture. Releases after 60 seconds of inactivity.'),
    'region.hint': ('与业务空间和密钥保持一致', 'Must match your workspace and key.'),
    'workspace.hint': ('只填 ID，无需填写完整域名', 'Enter the ID only, not a domain.'),
    'connection': ('连接方式', 'Connection'), 'ondemand': ('按需连接', 'On demand'),
    'ondemand.hint': ('发言时建立会话，结束后断开', 'Connect when speech starts and disconnect when done.'),
    'complete': ('配置完整，尚未测试', 'Configured · not tested'),
    'incomplete': ('请检查并补全当前服务商的凭据', 'Check the credentials for this provider.'),
    'route': ('音频路由', 'Audio routing'), 'devices': ('设备', 'Devices'),
    'output.hint': ('会议软件中选 CABLE Output 作为麦克风', 'Select CABLE Output as your meeting microphone.'),
    'monitor.hint': ('供本地自检、试听或耳返使用', 'For self-check, preview or monitoring.'),
    'check.hint': ('录制后仅通过耳机回放，不上传、不保存设置。', 'Replay locally without uploading or saving these settings.'),
    'device_error': ('无法读取设备，请刷新设备后重试。', 'Unable to list devices. Refresh and try again.'),
    'input_error': ('原麦克风不可用，请重新选择。', 'Microphone unavailable. Select another one.'),
    'disconnected': ('未连接', 'Unavailable'), 'direction': ('翻译方向', 'Translation direction'),
    'voice': ('声音', 'Voice'), 'clone': ('保留我的音色', 'Use my voice'),
    'clone.hint': ('使用本次发言中的声音特征，无需预录', 'Use the current speaker’s voice without a training recording.'),
    'speaker.hint': ('关闭保留音色时，请指定豆包预设音色 ID。', 'Enter a Doubao speaker ID when voice replication is off.'),
    'denoise': ('服务端降噪', 'Server-side denoise'), 'caption_group': ('字幕', 'Subtitles'),
    'show_source': ('同时显示原文和译文', 'Show source and translation'), 'font': ('译文字号', 'Translation size'),
    'font.18': ('小', 'Small'), 'font.21': ('标准', 'Medium'), 'font.24': ('大', 'Large'),
    'shortcuts': ('发言快捷键', 'Speech shortcuts'), 'hotkeys': ('启用全局快捷键', 'Enable global hotkeys'),
    'raw': ('按住直通原声', 'Hold for passthrough'), 'raw.hint': ('先按右 Ctrl，再按右 Alt', 'Press Right Ctrl first.'),
    'privacy': ('隐私与诊断', 'Privacy & diagnostics'), 'view': ('查看统计', 'View usage'),
    'log.hint': ('仅记录设备、时长、服务商和用量等信息', 'Device, duration, provider and usage metadata only.'),
    'tuning': ('音频参数', 'Audio tuning'),
    'save_error': ('保存失败，请检查设置内容与本地文件写入权限。', 'Save failed. Check settings and file permissions.'),
}
for _key, (_zh, _en) in _PREFERENCES.items():
    TRANSLATIONS['zh']['prefs.' + _key] = _zh
    TRANSLATIONS['en']['prefs.' + _key] = _en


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
