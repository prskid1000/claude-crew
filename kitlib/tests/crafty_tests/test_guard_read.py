"""kitlib/crafty/guard_client.py read_rule: whole re-reads of one file are noted one read before usage.context.rereadWatch and denied
from it (the offset after the last seen line); Reads with a limit pass, open-ended ones count per offset (1 = whole); a whole Read of a file with a Sections: map gets a one-line hint;
an unchanged image: one more look with limit: 1, then denied.
Usage: python -X utf8 kitlib/tests/kit_tests.py --area guard-read. Exit codes: pytest's (0 pass, 1 a test failed)."""
import pytest

from helpers import kit_import_path

kit_import_path('crafty')
import guard_client  # noqa: E402


class Denied(Exception):
    pass


def test_whole_reread_noted_then_denied_ranged_passes(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'param', lambda k: 3 if k == 'usage.context.rereadWatch' else 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    f = tmp_path / 'run.log'
    f.write_text('a\nb\n', encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(f)}, 'w1') is None
    f.write_text('a\nb\nc\nd\n', encoding='utf-8')
    note = guard_client.read_rule({'file_path': str(f)}, 'w1')
    assert 'whole Read 2' in note and 'offset 5' in note
    f.write_text('a\nb\nc\nd\ne\n', encoding='utf-8')
    with pytest.raises(Denied, match=r'whole Read 3 .*offset 5 \(the lines after your last read; 5 now\)'):
        guard_client.read_rule({'file_path': str(f)}, 'w1')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 5}, 'w1') is None   # a range is never counted
    assert guard_client.read_rule({'file_path': str(f)}, 'w2') is None   # another agent's count is its own
    monkeypatch.setattr(guard_client, 'param', lambda k: 1.2 if k == 'usage.context.rereadWatch' else 0)
    assert 'whole Read 2' in guard_client.read_rule({'file_path': str(f)}, 'w2')   # a low learned value: still a note, never a deny before the 3rd


def test_open_ended_reads_count_per_offset(tmp_path, monkeypatch):
    """supervise 2026-12-09: checky agents polled a task .output 3-8x with offset 1 and no limit (counted as a range, never denied)."""
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'param', lambda k: 3 if k == 'usage.context.rereadWatch' else 0)
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    f = tmp_path / 'b1.output'
    f.write_text('a\nb\nc\n', encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 1}, 'w1') is None
    assert 'whole Read 2' in guard_client.read_rule({'file_path': str(f)}, 'w1')   # offset 1, no limit = whole
    for _ in range(2):
        guard_client.read_rule({'file_path': str(f), 'offset': 3}, 'w1')
    with pytest.raises(Denied, match=r'Read from line 3 3 .*offset 4 '):
        guard_client.read_rule({'file_path': str(f), 'offset': 3}, 'w1')
    assert guard_client.read_rule({'file_path': str(f), 'offset': 3, 'limit': 1}, 'w1') is None   # a limit: never counted


def test_unchanged_image_one_more_look_with_limit(tmp_path, monkeypatch):
    """supervise 2026-12-09: 3 checky agents re-read one unchanged screenshot 3-5x, each with limit: 1 (once a free pass)."""
    monkeypatch.setattr(guard_client, 'cache_dir', lambda: str(tmp_path / 'cache'))
    monkeypatch.setattr(guard_client, 'deny', lambda why: (_ for _ in ()).throw(Denied(why)))
    shot = tmp_path / 's.png'
    shot.write_bytes(b'png')
    assert guard_client.read_rule({'file_path': str(shot)}, 'w1') is None
    with pytest.raises(Denied, match='limit: 1, once'):
        guard_client.read_rule({'file_path': str(shot)}, 'w1')
    assert guard_client.read_rule({'file_path': str(shot), 'limit': 1}, 'w1') is None   # the denied read is not counted
    with pytest.raises(Denied, match='2x'):
        guard_client.read_rule({'file_path': str(shot), 'limit': 1}, 'w1')
    shot.write_bytes(b'png2')
    guard_client.os.utime(shot, (1, 1))   # a new capture under the same name: a new image
    assert guard_client.read_rule({'file_path': str(shot)}, 'w1') is None


def test_whole_read_of_a_mapped_doc_hints_ranges(tmp_path, monkeypatch):
    monkeypatch.setattr(guard_client, 'param', lambda k: 0)
    doc = tmp_path / 'ref.md'
    doc.write_text('# T\nSections: L3 A · L40 B\n' + 'x\n' * 50, encoding='utf-8')
    assert 'Sections: map' in guard_client.read_rule({'file_path': str(doc)}, 'w1')
    assert 'Sections: map' in guard_client.read_rule({'file_path': str(doc), 'offset': 1}, 'w1')   # offset 1, no limit: whole
    assert guard_client.read_rule({'file_path': str(doc), 'limit': 40}, 'w1') is None   # the map read itself
    doc.write_text('# T\n' + 'x\n' * 50, encoding='utf-8')
    assert guard_client.read_rule({'file_path': str(doc)}, 'w1') is None   # no map: no hint
