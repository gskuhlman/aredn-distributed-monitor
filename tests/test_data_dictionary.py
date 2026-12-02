"""Data dictionary: every table the app creates is described, and backups and
downloads carry the guide in _readme / _tables / _columns."""

import glob
import os
import re
import sqlite3

import data_dictionary
import database
import db_care

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _created_tables():
    names = set()
    for path in glob.glob(os.path.join(ROOT, '*.py')):
        with open(path, encoding='utf-8', errors='replace') as fh:
            names.update(re.findall(r'CREATE TABLE (?:IF NOT EXISTS )?"?([A-Za-z_][A-Za-z0-9_]*)"?\s*\(', fh.read()))
    return names - set(data_dictionary.OWN_TABLES)


def test_every_table_is_described():
    missing = sorted(t for t in _created_tables() if t not in data_dictionary.TABLES)
    assert not missing, f'add these tables to data_dictionary.TABLES: {missing}'
    for name, (area, desc, notes) in data_dictionary.TABLES.items():
        assert area in data_dictionary.AREAS and desc, name


def test_markdown_lists_tables_and_columns(mesh):
    mesh.node('w0gq-col-rkt-n')
    with database.get_connection() as conn:
        text = data_dictionary.markdown(conn, '2026-11-30 18:00:00')
    assert text.startswith('# AREDN Network Monitor database')
    assert '#### nodes' in text and '| name | ' in text and 'AREDN hostname' in text
    assert '#### links' in text and 'how well source hears target' in text


def test_backup_carries_the_dictionary(mesh, tmp_path, monkeypatch):
    mesh.node('w0gq-col-rkt-n')
    monkeypatch.setattr(db_care.config, 'BACKUP_DIR', str(tmp_path))
    result = db_care.backup('test')
    copy = sqlite3.connect(os.path.join(tmp_path, result['file']))
    try:
        assert copy.execute('SELECT text FROM _readme').fetchone()[0].startswith('# AREDN')
        assert copy.execute("SELECT rows FROM _tables WHERE table_name = 'nodes'").fetchone()[0] == 1
        meaning = copy.execute("SELECT meaning FROM _columns WHERE table_name = 'links' AND column_name = 'snr'")
        assert 'source hears target' in meaning.fetchone()[0]
        assert copy.execute("SELECT COUNT(*) FROM _tables WHERE table_name LIKE '\\_%' ESCAPE '\\'").fetchone()[0] == 0
    finally:
        copy.close()
    with database.get_connection() as conn:       # the live database is untouched
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = '_readme'").fetchone()


def test_schema_download(mesh):
    import app as app_module
    r = app_module.app.test_client().get('/api/admin/database/schema.md')
    assert r.status_code == 200 and r.mimetype == 'text/markdown'
    assert b'## Tables' in r.data


def test_analyst_notes_in_guide_and_backup(mesh, tmp_path, monkeypatch):
    import analyst_notes
    import app as app_module
    c = app_module.app.test_client()
    assert c.get('/api/admin/analyst-notes').get_json()['text'] == ''
    r = c.post('/api/admin/analyst-notes', json={'text': '# Sites\n\nCOL is Collins Tower.'})
    assert r.status_code == 200 and r.get_json()['versions'] == 1
    with database.get_connection() as conn:
        text = data_dictionary.markdown(conn)
    assert '## About this mesh (analyst notes)' in text and '### Sites' in text and 'Collins Tower' in text
    monkeypatch.setattr(db_care.config, 'BACKUP_DIR', str(tmp_path))
    result = db_care.backup('test')
    copy = sqlite3.connect(os.path.join(tmp_path, result['file']))
    try:
        assert 'Collins Tower' in copy.execute('SELECT text FROM _readme').fetchone()[0]
    finally:
        copy.close()
    analyst_notes.save('second')
    assert analyst_notes.current()['text'] == 'second' and analyst_notes.current()['versions'] == 2
