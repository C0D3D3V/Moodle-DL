from PySide6.QtCore import QCoreApplication

_MOST_NAMES_IN_A_TEXT = 4


def join_first_names(names: list[str], follows_a_preposition: bool = False) -> str:
    """
    For a text whose buttons have to stay on the screen. A strange Moodle can list hundreds of names.
    @param follows_a_preposition: As in "files from {names}". Some languages need another form of "more" there.
    """
    if len(names) <= _MOST_NAMES_IN_A_TEXT:
        return ', '.join(names)
    # So it never says "and 1 more".
    first_names = names[: _MOST_NAMES_IN_A_TEXT - 1]
    more = len(names) - len(first_names)
    if follows_a_preposition:
        text = QCoreApplication.translate('LongLists', '{names_after_a_preposition} and {n} more')
        return text.format(names_after_a_preposition=', '.join(first_names), n=more)
    text = QCoreApplication.translate('LongLists', '{names} and {n} more')
    return text.format(names=', '.join(first_names), n=more)
