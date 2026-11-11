"""Notes agents keep about websites ("use the keyboard shortcut to add a row"), per site.

Stored with the harness profile (browser-site-notes.json). An agent adds a note when it
learned how a site works; the next agent that opens that site gets the notes with its first
look at the page in a turn. Notes are written by agents, so they are shown as hints, not as
instructions from the owner.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

FILE_NAME = 'browser-site-notes.json'
MAX_NOTES_PER_SITE = 20
MAX_NOTE_CHARS = 400
MAX_SITES = 500

_lock = threading.Lock()


def site_of(url):
    """'github.com' for 'https://www.github.com/x'; None for non-web addresses."""
    if not isinstance(url, str):
        return None
    parts = urlsplit(url.strip())
    if parts.scheme not in ('http', 'https') or not parts.hostname:
        return None
    host = parts.hostname.lower()
    return host[4:] if host.startswith('www.') else host


class SiteNotes:
    def __init__(self, directory):
        self.path = Path(directory) / FILE_NAME

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding='utf-8')
        os.replace(tmp, self.path)

    def read(self, site):
        with _lock:
            notes = self._load().get(site) or []
        return [n for n in notes if isinstance(n, dict) and isinstance(n.get('note'), str)]

    def add(self, site, note):
        note = ' '.join(str(note).split())[:MAX_NOTE_CHARS]
        if not note:
            raise ValueError('The note is empty.')
        with _lock:
            data = self._load()
            notes = [n for n in data.get(site) or [] if isinstance(n, dict) and n.get('note') != note]
            notes.append({'note': note, 'at': int(time.time())})
            data[site] = notes[-MAX_NOTES_PER_SITE:]
            if len(data) > MAX_SITES:
                # Drop the sites whose newest note is oldest.
                newest = sorted(data, key=lambda s: max((n.get('at', 0) for n in data[s]), default=0))
                for old in newest[:len(data) - MAX_SITES]:
                    data.pop(old, None)
            self._save(data)
            return len(data[site])

    def remove(self, site, index):
        with _lock:
            data = self._load()
            notes = data.get(site) or []
            if not isinstance(index, int) or not 0 <= index < len(notes):
                raise ValueError(f'There is no note {index} for {site}.')
            notes.pop(index)
            if notes:
                data[site] = notes
            else:
                data.pop(site, None)
            self._save(data)
            return len(notes)


def call(notes, arguments, *, current_url=None):
    """The browser_site_notes tool: read / add / remove notes for a site (default: the current page)."""
    action = arguments.get('action', 'read')
    site = site_of(arguments['site']) if arguments.get('site') else site_of(current_url)
    if arguments.get('site') and not site:
        site = str(arguments['site']).strip().lower().removeprefix('www.') or None
    if not site:
        return {'error': 'Open a page first, or pass site (e.g. "github.com").'}
    try:
        if action == 'read':
            return {'site': site, 'notes': [n['note'] for n in notes.read(site)]}
        if action == 'add':
            count = notes.add(site, arguments.get('note', ''))
            return {'site': site, 'saved': True, 'notes': count}
        if action == 'remove':
            left = notes.remove(site, arguments.get('index'))
            return {'site': site, 'removed': True, 'notes': left}
    except ValueError as exc:
        return {'error': str(exc)}
    return {'error': 'action must be read, add or remove.'}
