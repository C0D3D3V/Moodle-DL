"config.json as another program or an editor sees and changes it"

import json
from pathlib import Path


def saved_in(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def edit(path: Path, **changes) -> None:
    "None removes a key."
    settings = {**saved_in(path), **changes}
    path.write_text(json.dumps({key: value for key, value in settings.items() if value is not None}), encoding='utf-8')
