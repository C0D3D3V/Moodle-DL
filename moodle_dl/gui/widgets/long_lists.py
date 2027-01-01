_MOST_NAMES_IN_A_TEXT = 4


def take_first_names(names: list[str]) -> tuple[list[str], int]:
    """
    For a text whose buttons have to stay on the screen.
    @return: The names that the text says, and how many more there are, never only one
    """
    if len(names) <= _MOST_NAMES_IN_A_TEXT:
        return names, 0
    first_names = names[: _MOST_NAMES_IN_A_TEXT - 1]
    return first_names, len(names) - len(first_names)
