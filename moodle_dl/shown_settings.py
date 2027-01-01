"""
What a page showed of config.json. Until the user saves, another program can change the file. Then the page must not
write its old values over the new ones, only what the user changed in it.
"""

from collections.abc import Collection, Mapping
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

    def is_changed_by_the_user(self, key: str, values: Mapping[str, Any]) -> bool:
        return values[key] != self.values[key]

    def leave_out_changes_of_others(
        self, values: Mapping[str, Any], saved_now: Mapping[str, Any], belonging_together: Collection[str] = ()
    ) -> dict[str, Any]:
        """
        @param values: What the page would save now, with the same keys as before
        @param belonging_together: Keys that count as one value, like a server and its password. Otherwise the new
            password of the user could get to the server of somebody else.
        @return: Those that the user changed, and those that nobody else has changed
        """

        def is_written(keys: Collection[str]) -> bool:
            return any(self.is_changed_by_the_user(key, values) for key in keys) or all(
                saved_now.get(key, _MISSING) == self.saved.get(key, _MISSING) for key in keys
            )

        is_group_written = is_written(belonging_together)
        return {
            key: value
            for key, value in values.items()
            if (is_group_written if key in belonging_together else is_written([key]))
        }
