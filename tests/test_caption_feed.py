from doppelvoice.engine.base import TranslationEvent
from doppelvoice.gui.caption_feed import CaptionFeed


def source(text, final=False):
    return TranslationEvent('source_text', text=text, is_definite=final)


def target(text, final=False):
    return TranslationEvent('target_text', text=text, is_definite=final)


def test_partial_snapshots_replace_and_empty_end_keeps_last_text():
    feed = CaptionFeed()
    feed.accept(source('你'))
    feed.accept(source('你好'))
    feed.accept(target('Hi'))
    feed.accept(target('Hi there'))
    assert feed.current == ('你好', 'Hi there')
    feed.accept(target('Hello!', True))
    assert feed.current == ('你好', 'Hello!')
    version = feed.version
    feed.accept(source('', True))
    feed.accept(target('  '))
    feed.accept(TranslationEvent('usage'))
    assert feed.version == version
    feed.accept(source('再见'))
    assert feed.current == ('再见', '')
    feed.step(1)
    assert feed.current == ('你好', 'Hello!')


def test_late_translation_updates_its_own_row_not_the_new_source():
    feed = CaptionFeed()
    feed.accept(source('一', True))
    feed.accept(source('二', True))
    version = feed.version
    feed.accept(target('One'))
    assert feed.current == ('二', '') and feed.version > version
    feed.step(1)
    assert feed.current == ('一', 'One') and feed.reviewing
    version = feed.version
    feed.accept(target('One!', True))
    assert feed.current == ('一', 'One!') and feed.version > version
    version = feed.version
    feed.accept(target('Two', True))
    feed.accept(target('Three', True))
    assert feed.current == ('一', 'One!') and feed.version > version
    feed.step(-1)
    assert feed.current == ('二', 'Two') and feed.reviewing
    feed.live()
    assert feed.current == ('', 'Three') and not feed.reviewing
    feed.accept(source('三'))
    assert feed.current == ('三', 'Three')


def test_round_boundaries_keep_history_but_never_pair_across_rounds():
    feed = CaptionFeed()
    feed.accept(source('未定稿'))
    feed.finish()
    feed.accept(target('late'))
    assert feed.current == ('未定稿', '')
    feed.begin()
    assert feed.current == ('', '')
    feed.step(1)
    assert feed.current == ('未定稿', '') and feed.reviewing
    feed.step(-1)
    assert feed.current == ('', '') and not feed.reviewing
    feed.accept(target('new'))
    assert feed.current == ('', 'new')
    feed.step(1)
    feed.clear()
    feed.step(10)
    assert not feed.reviewing and feed.current == ('', '')


def test_clear_during_speech_discards_late_translation_but_keeps_listening():
    feed = CaptionFeed()
    feed.accept(source('之前', True))
    feed.clear()
    feed.accept(source('之后', True))
    feed.accept(target('before', True))
    feed.step(1)
    assert feed.current == ('之后', '') and not feed.reviewing
    feed.accept(target('after', True))
    assert feed.current == ('之后', 'after')


def test_scroll_clamps_and_aged_out_translations_cannot_shift_pairing():
    feed = CaptionFeed(limit=30)
    for i in range(31):
        feed.accept(source(str(i), True))
    feed.step(100)
    assert feed.current == ('1', '')
    feed.accept(target('zero', True))
    assert feed.current == ('1', '')
    feed.accept(target('one', True))
    assert feed.current == ('1', 'one')
    feed.accept(source('31', True))
    assert feed.current == ('2', '') and feed.reviewing
    feed.step(-100)
    assert feed.current == ('31', '') and not feed.reviewing


def test_only_new_content_or_sentence_changes_version():
    feed = CaptionFeed()
    feed.accept(source('好'))
    version = feed.version
    feed.accept(source('好', True))
    feed.step(1)
    feed.live()
    assert feed.version == version
    feed.accept(source('好', True))
    assert feed.version > version


def test_timestamp_survives_stream_updates_and_review(monkeypatch):
    from doppelvoice.gui import caption_feed as ui
    from datetime import datetime
    from types import SimpleNamespace
    now = [0]
    monkeypatch.setattr(ui, 'time', SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(ui, 'datetime', SimpleNamespace(now=lambda: datetime(2026, 1, 1, 9, 32, now[0])))
    f = CaptionFeed()
    now[0] = 3
    f.accept(source('你'))
    now[0] = 5
    f.accept(source('你好', True))
    f.accept(source('第二句', True))
    f.accept(target('Hello', True))
    second, first = f.history()
    assert (first.clock, first.elapsed, first.target) == ('09:32:03', '00:00:03', 'Hello')
    assert second.clock == '09:32:05'
    f.step(1)
    f.finish()
    f.begin()
    f.accept(target('third'))
    f.accept(target('third!', True))
    assert f.unread == 2 and f.current == ('你好', 'Hello') and f.latest == ('', 'third!')
    f.live()
    assert f.unread == 0 and f.current == f.latest


def test_bounded_history_and_clear():
    f = CaptionFeed()
    for n in range(505):
        f.accept(target(str(n), True))
    rows = list(f.history())
    assert len(rows) == 500 and rows[-1].target == '5'
    f.offset = 10
    f.clear()
    assert not f.reviewing and not next(f.history()).clock and not any(f.latest)
