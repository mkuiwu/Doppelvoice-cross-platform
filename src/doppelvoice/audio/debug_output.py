"""Opt-in translated PCM capture for diagnostics, never microphone input."""
import time
import wave
from contextlib import contextmanager

from loguru import logger


@contextmanager
def translated_wav(cfg, sample_rate):
    """Create a file only after receiving decoded speech. Diagnostic I/O is nonfatal."""
    stream = None
    enabled = cfg.dump_audio_to_disk

    def append(pcm):
        nonlocal stream, enabled
        if not enabled or not pcm:
            return
        try:
            if stream is None:
                root = cfg.log_dir / 'sentences'
                root.mkdir(parents=True, exist_ok=True)
                stream = wave.open(str(root / f'translated-{time.time_ns()}.wav'), 'wb')
                stream.setparams((1, 2, sample_rate, 0, 'NONE', 'not compressed'))
            stream.writeframesraw(pcm)
        except (OSError, wave.Error):
            enabled = False
            logger.warning('Could not save translated audio')

    try:
        yield append
    finally:
        if stream is not None:
            try:
                stream.close()
            except (OSError, wave.Error):
                logger.warning('Could not finalize translated audio')
