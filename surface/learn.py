"""Plug-in controls learned on the iPad, kept per plug-in name.

Eclectic's API can't list a plug-in's parameters, so the surface learns them: with Learn on, every
parameter moved in the plug-in's window is added to that plug-in's controls. They are kept by
plug-in name (so every instance of Pro-Q shows the same controls) in
~/Library/Application Support/ds-monitor/surface/learned.json:

    {"Pro-Q 4": [{"id": 3, "name": "Band 1 Gain"}, …]}
"""

import json
import threading
from pathlib import Path

from .pages import USER_DIR

LEARNED_FILE = USER_DIR.parent / "learned.json"
MAX_PER_PLUGIN = 48


class Learned:
    def __init__(self, path: Path = LEARNED_FILE):
        self.path = Path(path)
        self._lock = threading.Lock()
        try:
            data = json.loads(self.path.read_text())
            self.data = {str(k): [p for p in v if isinstance(p, dict) and isinstance(p.get("id"), int)]
                         for k, v in data.items() if isinstance(v, list)}
        except (OSError, ValueError, AttributeError):
            self.data = {}

    def params(self, plugin: str) -> list[dict]:
        with self._lock:
            return [dict(p) for p in self.data.get(plugin, [])]

    def add(self, plugin: str, pid: int) -> bool:
        with self._lock:
            lst = self.data.setdefault(plugin, [])
            if any(p["id"] == pid for p in lst) or len(lst) >= MAX_PER_PLUGIN:
                return False
            lst.append({"id": pid, "name": f"Param {pid}"})
        self._save()
        return True

    def rename(self, plugin: str, pid: int, name: str) -> bool:
        with self._lock:
            for p in self.data.get(plugin, []):
                if p["id"] == pid:
                    p["name"] = name.strip()[:40] or f"Param {pid}"
                    break
            else:
                return False
        self._save()
        return True

    def remove(self, plugin: str, pid: int) -> bool:
        with self._lock:
            lst = self.data.get(plugin, [])
            keep = [p for p in lst if p["id"] != pid]
            if len(keep) == len(lst):
                return False
            self.data[plugin] = keep
        self._save()
        return True

    def _save(self):
        with self._lock:
            text = json.dumps(self.data, indent=1, ensure_ascii=False)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text + "\n")
            tmp.replace(self.path)
        except OSError:
            pass
