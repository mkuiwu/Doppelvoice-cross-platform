"""Offline translation leveling checks. No microphone, device or network sessions."""
from dataclasses import replace

import numpy as np
import pytest

from doppelvoice.audio.leveling import TranslationLeveler
from doppelvoice.audio.playback import RoutedPlayback, VirtualMicPlayback
from doppelvoice.config import AudioConfig


def tone(rate, amplitude):
    t = np.arange(rate * 2) / rate
    return np.rint(np.sin(2 * np.pi * 250 * t) * amplitude * 32767).astype(np.int16)


def rms_db(signal):
    return 10 * np.log10(np.mean((signal.astype(float) / 32768) ** 2))


def route(cfg, *rates):
    player = RoutedPlayback(cfg)
    for rate in rates:
        sink = VirtualMicPlayback(cfg)
        sink.dst_sr = rate
        player._sinks.append(sink)
    return player


def test_pcm_and_decoded_opus_align_after_resampling():
    quiet = tone(24000, .06)
    loud = tone(48000, .36)
    assert rms_db(loud) - rms_db(quiet) > 15
    pcm = AudioConfig(output_format='pcm', output_sample_rate=24000, level_translation=True)
    qwen = route(pcm, 48000, 44100)
    doubao = route(replace(pcm, output_format='ogg_opus'), 48000)
    for chunk in np.array_split(quiet, 50):
        qwen.push_pcm(chunk.tobytes())
    doubao.push_pcm_at_device_rate(loud.tobytes())
    for sink in qwen._sinks + doubao._sinks:
        signal = np.frombuffer(sink._buf, np.int16)
        assert len(signal) == 2 * sink.dst_sr
        assert rms_db(signal) == pytest.approx(-20, abs=.6)
    a, b = (np.frombuffer(p._sinks[0]._buf, np.int16) for p in (qwen, doubao))
    assert abs(rms_db(a) - rms_db(b)) < .7


@pytest.mark.parametrize('rate', [16000, 24000, 44100, 48000])
def test_partition_independence_silence_peak_and_stereo(rate):
    silence = np.zeros(rate, np.int16)
    waveform = np.concatenate([silence, tone(rate, .04), [-32768, 32767], silence]).astype(np.int16)
    stereo = np.repeat(waveform, 2).reshape(-1, 2)
    whole = TranslationLeveler(rate, 2, 6).process(stereo.tobytes())
    split = TranslationLeveler(rate, 2, 6)
    assert whole == b''.join(split.process(chunk.tobytes()) for chunk in np.array_split(stereo, 173))
    result = np.frombuffer(whole, np.int16).reshape(-1, 2)
    assert result.shape == stereo.shape and np.array_equal(result[:, 0], result[:, 1])
    assert not result[:rate].any() and not result[-rate:].any()
    assert result.min() == -26214 and result.max() == 26214


def test_trim_only_on_enabled_translations_and_reset_on_flush():
    data = tone(24000, .1).tobytes()
    cfg = AudioConfig(output_sample_rate=24000, translation_trim_db=6)
    bypass = route(cfg, 24000)
    bypass.push_pcm(data)
    assert bypass._sinks[0]._buf == data
    for trim in (-6, 6):
        enabled = replace(cfg, level_translation=True, translation_trim_db=trim)
        player = route(enabled, 24000)
        player.push_pcm(data)
        processed = bytes(player._sinks[0]._buf)
        assert rms_db(np.frombuffer(processed, np.int16)) == pytest.approx(-20 + trim, abs=.1)
        player.flush()
        player.push_pcm(data)
        assert bytes(player._sinks[0]._buf) == processed
        direct = VirtualMicPlayback(enabled)
        direct.push_pcm(data)
        assert direct._buf == data


def test_rejected_audio_never_updates_detector_or_output():
    cfg = AudioConfig(output_sample_rate=24000, level_translation=True, playback_limit_s=.5, playback_warn_s=.4)
    player = route(cfg, 24000)
    data = tone(24000, .08)[:7200].tobytes()
    player.push_pcm(data)
    before = bytes(player._sinks[0]._buf)
    state = vars(player._leveler).copy()
    for invalid in (b'\xff', bytes(24002), tone(24000, .6)[:7200].tobytes()):
        with pytest.raises(RuntimeError, match='译音播放'):
            player.push_pcm(invalid)
        assert bytes(player._sinks[0]._buf) == before
        assert vars(player._leveler) == state
