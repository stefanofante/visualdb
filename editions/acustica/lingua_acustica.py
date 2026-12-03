"""Presentation of shipped acoustic definitions. Keep names and SQL keys stable on disk."""
import json
from pathlib import Path
from dbvisual.i18n import t
_index=json.loads(Path(__file__).with_name('etichette.json').read_text(encoding='utf-8'))
def label(name):
    key=_index['labels'].get(name)
    return t(key) if key else name
def field(key):
    message=_index['fields'].get(key)
    return t(message) if message else key
def built_in(name):
    return name in _index['labels']
