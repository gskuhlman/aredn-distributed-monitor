import os

import pytest

import config
import db_care


def test_backup_lands_in_backup_dir_and_rotates(mesh, tmp_path, monkeypatch):
    dest = tmp_path / 'nas' / 'monitor-backups'
    monkeypatch.setattr(config, 'BACKUP_DIR', str(dest))
    monkeypatch.setattr(config, 'BACKUP_KEEP', 2)
    monkeypatch.setattr(config, 'BACKUP_MOUNT', '')
    for stamp in ('20260101-033000', '20260102-033000', '20260103-033000'):
        dest.mkdir(parents=True, exist_ok=True)
        (dest / f'aredn_monitor-{stamp}.db').write_bytes(b'old')
    out = db_care.backup('test')
    names = sorted(n for n in os.listdir(dest) if n.endswith('.db'))
    assert out['file'] in names and len(names) == 2          # newest kept, oldest rotated out
    assert not [n for n in os.listdir(dest) if n.endswith('.part')]
    assert not [n for n in os.listdir(db_care.work_dir()) if n.startswith('.backup-')]  # staging cleaned up
    assert out['bytes'] == os.path.getsize(dest / out['file']) > 0
    guide = (dest / db_care.DICTIONARY_FILE).read_text()
    assert '## Tables' in guide


def test_backup_refuses_when_share_not_mounted(mesh, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'BACKUP_DIR', str(tmp_path / 'nas' / 'b'))
    monkeypatch.setattr(config, 'BACKUP_MOUNT', str(tmp_path / 'nas'))   # a plain folder, not a mount
    with pytest.raises(RuntimeError, match='not mounted'):
        db_care.backup('test')
    assert not (tmp_path / 'nas' / 'b').exists()
