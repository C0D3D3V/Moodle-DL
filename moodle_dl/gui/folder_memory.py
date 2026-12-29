import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from moodle_dl.core.folder_choice import is_same_folder
from moodle_dl.gui.gui_settings import open_gui_settings

_KEY = 'folders'
# Beside the current one
_MAX_OTHER_FOLDERS = 5


@dataclass(frozen=True)
class UsedFolder:
    path: str
    # Moodle-DL has worked there, so it can not be empty any more.
    was_in_use: bool = False


class FolderMemory:
    "The folders that the student has opened, the last one first. It opens at the next start."

    def __init__(self) -> None:
        self._settings = open_gui_settings()

    def last(self) -> UsedFolder | None:
        return next(iter(self._load()), None)

    def others_to_switch_to(self, current: Path) -> list[Path]:
        "Without those that are not there now"
        paths = [Path(folder.path) for folder in self._load()]
        others = [path for path in paths if os.path.isdir(path) and not is_same_folder(path, current)]
        return others[:_MAX_OTHER_FOLDERS]

    def remember(self, path: Path, is_in_use: bool) -> None:
        folder = UsedFolder(str(path), is_in_use)
        others = []
        for known in self._load():
            if is_same_folder(Path(known.path), path):
                folder = replace(folder, was_in_use=is_in_use or known.was_in_use)
            else:
                others.append(known)
        entries = [asdict(entry) for entry in (folder, *others[:_MAX_OTHER_FOLDERS])]
        self._settings.setValue(_KEY, json.dumps(entries))
        # The next start can come before Qt writes it by itself.
        self._settings.sync()

    def _load(self) -> list[UsedFolder]:
        try:
            entries = json.loads(self._settings.value(_KEY) or '[]')
            return [UsedFolder(str(entry['path']), entry['was_in_use'] is True) for entry in entries]
        except (ValueError, TypeError, KeyError):
            return []
