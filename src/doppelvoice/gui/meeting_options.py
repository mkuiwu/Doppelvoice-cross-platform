"""Meeting-only configuration. No secrets are persisted alongside UI preferences."""
from __future__ import annotations

from dataclasses import asdict, dataclass, replace

from doppelvoice.config import (PROVIDERS, QWEN_REGIONS, AppConfig, Credentials,
                                TranslationConfig, valid_workspace)

DEFAULT_LINE_INPUT = 'MixDesk X System'


@dataclass(frozen=True)
class MeetingOptions:
    app_name: str = ''
    bundle_id: str = ''
    provider: str = 'qwen'
    source: str = 'auto'
    target: str = 'zh'
    own_key: bool = False
    workspace: str = ''
    region: str = 'cn-beijing'
    source_kind: str = 'device'
    input_device: str = DEFAULT_LINE_INPUT
    monitor_device: str = ''

    @classmethod
    def load(cls, defaults):
        try:
            values = dict(defaults.dictionaryForKey_('meeting') or {})
            values['own_key'] = bool(values.get('own_key'))
            options = cls(**values)
            options.validate()
            return options
        except (TypeError, ValueError, AttributeError):
            return cls()

    def validate(self):
        from doppelvoice.audio.routing import is_local_output, is_virtual_device
        if self.source_kind not in ('device', 'app'):
            raise ValueError('请选择虚拟音频设备或指定应用作为字幕来源。')
        if self.provider not in PROVIDERS or self.region not in QWEN_REGIONS:
            raise ValueError('请重新选择字幕服务商和地域。')
        if not all(isinstance(v, str) for k, v in asdict(self).items() if k != 'own_key'):
            raise ValueError('字幕配置格式无效。')
        if not self.target or self.target == 'auto' or not self.source:
            raise ValueError('请指定字幕翻译方向。')
        if self.provider == 'qwen':
            if self.source != 'auto' or self.target == 'zhen':
                raise ValueError('千问自动识别原文，请选择单一目标语言。')
            if self.own_key and not valid_workspace(self.workspace):
                raise ValueError('请填写千问业务空间 ID，不要填写域名。')
        elif self.source == 'auto' or (self.source == 'zhen') != (self.target == 'zhen'):
            raise ValueError('请指定豆包源语言和目标语言，或同时选择中英互译。')
        elif self.source == self.target and self.target != 'zhen':
            raise ValueError('请为豆包选择不同的源语言和目标语言。')
        if self.source_kind == 'device':
            # Never silently fall back to a physical microphone for meeting captions.
            if not self.input_device or not is_virtual_device(self.input_device):
                raise ValueError('会议音频输入必须选择虚拟音频设备（如 MixDesk X System），不会自动使用实体麦克风。')
            if self.monitor_device not in ('', 'off'):
                if self.monitor_device == self.input_device or not is_local_output(self.monitor_device):
                    raise ValueError('原声监听只能输出到实体耳机或扬声器，不能输出到虚拟设备。')

    def independent_credentials(self, secret: str, previous: Credentials | None) -> Credentials | None:
        if not self.own_key:
            return None
        candidate = (Credentials(provider='qwen', workspace=self.workspace, region=self.region)
                     if self.provider == 'qwen' else Credentials(provider='doubao'))
        if secret:
            if not secret.isascii() or not secret.isprintable() or ' ' in secret:
                raise ValueError('字幕 API Key 不能包含空格或特殊字符。')
            return replace(candidate, api_key=secret)
        if previous and previous.provider == self.provider and (self.provider != 'qwen' or
                (previous.workspace, previous.region) == (self.workspace, self.region)):
            return previous
        raise ValueError('请为所选字幕服务、地域和业务空间填写对应的独立 API Key。')

    def config(self, base: AppConfig, credentials: Credentials | None) -> AppConfig:
        self.validate()
        if self.source_kind == 'app' and not self.bundle_id:
            raise ValueError('请在会议字幕设置中选择应用。')
        if self.source_kind == 'device':
            speech_out = (base.audio.output_device or '') if base.audio.output_mode != 'local' else ''
            same = bool(speech_out) and (
                speech_out.strip().casefold() == self.input_device.strip().casefold()
                or speech_out.lower() in self.input_device.lower()
                or self.input_device.lower() in speech_out.lower())
            if same:
                raise ValueError('会议输入与发言输出不能是同一条虚拟音频线，否则译音会传回会议形成回环。'
                                 '建议发言输出用 MixDesk X WebRTC，会议输入用 MixDesk X System。')
        if not credentials or credentials.provider != self.provider or not credentials.ready:
            raise ValueError('请先配置所选字幕服务的凭据，或在会议字幕中单独填写密钥。')
        if self.own_key and self.provider == 'qwen' and (
                self.workspace, self.region) != (credentials.workspace, credentials.region):
            raise ValueError('千问地域或工作空间已变更，请重新输入字幕密钥。')
        tr = TranslationConfig(source_language=self.source, target_language=self.target,
                               mode='s2t', voice_clone=False)
        return replace(base, credentials=credentials, translation=tr, warm=False, hotkeys=False,
                       dump_audio_to_disk=False, log_subtitle_text=False,
                        audio=replace(base.audio,
                                      input_device=self.input_device if self.source_kind == 'device' else None,
                                      output_device=None,
                                     monitor_device=None, input_sample_rate=16000, channels=1,
                                     bits=16, stats=None))
