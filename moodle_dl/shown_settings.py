"""
What a page showed of config.json. Until the user saves, another program can change the file. Then the page must not
write its old values over the new ones, only what the user changed in it.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

_MISSING = object()


@dataclass(frozen=True)
class ShownSettings:
    # What the page would have saved without a change by the user. This can differ from what the file had, for example
    # for a key that was missing.
    values: Mapping[str, Any] = field(repr=False)
    # What the file had at that time, without the keys that were missing
    saved: Mapping[str, Any] = field(repr=False)

    def leave_out_changes_of_others(self, values: Mapping[str, Any], saved_now: Mapping[str, Any]) -> dict[str, Any]:
        """
        @param values: What the page would save now, with the same keys as before
        @return: Those that the user changed, and those that nobody else has changed
        """
        return {
            key: value
            for key, value in values.items()
            if value != self.values[key] or saved_now.get(key, _MISSING) == self.saved.get(key, _MISSING)
        }
