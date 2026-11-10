"""Manual CLI connection choices; no authentication material is stored here."""
from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import uuid

_LOCK = threading.RLock()


class ConnectionSettings:
    def __init__(self, path: Path | str | None = None):
        self.path = Path(path) if path is not None else None
        self._memory = {}

    def _read(self):
        if self.path is None:
            return dict(self._memory)
        try:
            value = json.loads(self.path.read_text(encoding='utf-8'))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    def enabled(self, cli):
        with _LOCK:
            return self._read().get(cli) is True

    def set_enabled(self, cli, enabled):
        with _LOCK:
            values = self._read()
            values[cli] = bool(enabled)
            if self.path is None:
                self._memory = values
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_name(self.path.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                with temp.open('x', encoding='utf-8') as stream:
                    json.dump(values, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, self.path)
            finally:
                temp.unlink(missing_ok=True)
