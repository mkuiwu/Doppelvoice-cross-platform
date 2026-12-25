"""Preference serialization shared by Cocoa and Qt. Never serialize credentials here."""
from doppelvoice.config import AppConfig


def preference_values(cfg: AppConfig) -> dict[str, str]:
    audio, tr = cfg.audio, cfg.translation
    return {
        'TRANSLATION_PROVIDER': cfg.provider,
        'INPUT_DEVICE': audio.input_device or '', 'OUTPUT_DEVICE': audio.output_device or '',
        'OUTPUT_MODE': audio.output_mode, 'MONITOR_DEVICE': audio.monitor_device or '',
        'CHUNK_MS': str(audio.chunk_ms), 'JITTER_MS': str(audio.jitter_buffer_ms),
        'OUTPUT_RATE': str(audio.output_sample_rate), 'SILENCE_THRESHOLD': str(audio.silence_rms_threshold),
        'SOURCE_LANG': tr.source_language, 'TARGET_LANG': tr.target_language,
        'SPEAKER_ID': tr.speaker_id, 'VOICE_CLONE': str(int(tr.voice_clone)),
        'DENOISE': str(int(tr.denoise)), 'PREWARM': str(int(cfg.warm)),
        'GLOBAL_HOTKEYS': str(int(cfg.hotkeys)), 'SHOW_SOURCE': str(int(cfg.show_source)),
        'SUBTITLE_SIZE': str(cfg.font_size), 'DUMP_AUDIO': str(int(cfg.dump_audio_to_disk)),
        'LOG_SUBTITLE': str(int(cfg.log_subtitle_text)),
    }
