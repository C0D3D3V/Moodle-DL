"""
Scripts that write into the same folder again and again keep a list there: each file that they made, with its SHA-256.
They replace and remove only these files. Everything else in the folder belongs to somebody else.
"""

import hashlib
import json
import os
import re
import shutil
from collections.abc import Callable, Collection
from pathlib import Path, PurePath

# In place of a SHA-256: the script was about to write the file, so whatever lies there is its own.
UNKNOWN_AFTER_AN_INTERRUPTION = ''


def read_own_files(out: Path, name_of_the_list: str, always_made: Collection[str] = ()) -> dict[str, str]:
    """
    The files of the earlier runs with their SHA-256. Stops if there is no list and the folder is not empty, or if
    somebody changed one of the files.

    @param always_made: A list without these files is the one of another program.
    """
    path = out / name_of_the_list
    if path.is_file():
        try:
            files = json.loads(path.read_text(encoding='utf-8'))
        except ValueError:
            raise SystemExit(f'{path} can not be read. Choose an empty or a new folder.') from None
        if _is_list_of_files(files) and files.keys() >= set(always_made):
            _stop_at_files_of_somebody_else(out, files, files)
            return files
    if out.exists() and (not out.is_dir() or any(other != _unfinished(path) for other in out.iterdir())):
        raise SystemExit(f'{out} has files that this script did not make. Choose an empty or a new folder.')
    return {}


def replace_own_files(
    made: Path, out: Path, name_of_the_list: str, before: dict[str, str], is_outdated: Callable[[str], bool]
) -> tuple[dict[str, str], list[str]]:
    """
    @param before: What `read_own_files` returned.
    @param is_outdated: Whether a file of an earlier run that was not made this time goes.
    @return: The files that were made with their SHA-256, and the names of the removed ones.
    """
    now = {path.relative_to(made).as_posix(): _sha256(path) for path in sorted(made.rglob('*')) if path.is_file()}
    gone = sorted(name for name in before.keys() - now.keys() if is_outdated(name))
    _stop_at_files_of_somebody_else(out, [*now, *gone], before)
    to_write = [name for name in now if before.get(name) != now[name] or not _is_file_itself(out / name)]
    out.mkdir(parents=True, exist_ok=True)
    # First, and without the SHA-256 of what is written now, so that the next run knows its files after an interruption.
    _write_list(out / name_of_the_list, before | dict.fromkeys(to_write, UNKNOWN_AFTER_AN_INTERRUPTION))
    for name in gone:
        (out / name).unlink(missing_ok=True)
    for name in to_write:
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        # Otherwise the copy goes to where a link leads.
        (out / name).unlink(missing_ok=True)
        shutil.copyfile(made / name, out / name)
    kept = {name: before[name] for name in before.keys() - set(gone)}
    for name in [name for name, sha256 in kept.items() if sha256 == UNKNOWN_AFTER_AN_INTERRUPTION]:
        if _is_file_itself(out / name):
            kept[name] = _sha256(out / name)
        else:
            del kept[name]
    _write_list(out / name_of_the_list, kept | now)
    return now, gone


def _is_list_of_files(content: object) -> bool:
    return isinstance(content, dict) and all(
        isinstance(value, str) and (value == UNKNOWN_AFTER_AN_INTERRUPTION or re.fullmatch('[0-9a-f]{64}', value))
        for value in content.values()
    )


def _stop_at_files_of_somebody_else(out: Path, names: Collection[str], own: dict[str, str]) -> None:
    foreign = [name for name in names if _belongs_to_somebody_else(out, name, own)]
    if foreign:
        raise SystemExit(
            f'This script did not make these files in {out}, or somebody changed them: {", ".join(foreign)}.'
            ' Move them away, or choose an empty or a new folder.'
        )


def _belongs_to_somebody_else(out: Path, name: str, own: dict[str, str]) -> bool:
    path = out / name
    folder = path.parent.resolve()
    if folder != (out.resolve() / name).parent or not folder.is_relative_to(out.resolve()):
        # A link or the name itself leads to a folder somewhere else.
        return True
    if any((out / above).exists() and not (out / above).is_dir() for above in PurePath(name).parents):
        return True
    if path.is_symlink():
        return name not in own
    if not path.exists():
        return False
    return not path.is_file() or name not in own or own[name] not in (UNKNOWN_AFTER_AN_INTERRUPTION, _sha256(path))


def _is_file_itself(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _write_list(path: Path, files: dict[str, str]) -> None:
    unfinished = _unfinished(path)
    unfinished.unlink(missing_ok=True)
    unfinished.write_text(json.dumps(dict(sorted(files.items())), indent=1), encoding='utf-8')
    os.replace(unfinished, path)


def _unfinished(path_of_the_list: Path) -> Path:
    return path_of_the_list.with_name(f'{path_of_the_list.name}.unfinished')


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
