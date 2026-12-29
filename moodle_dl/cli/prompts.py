import getpass
import shutil
import signal
import sys
import time

import readchar

if sys.platform == 'win32':
    import msvcrt

_SECONDS_BETWEEN_LOOKS = 0.05


def _read_key_in_time(seconds: float) -> str:
    """
    Only for the main thread, because of the signal.
    @raise TimeoutError: Nobody has pressed a key.
    """
    if sys.platform == 'win32':
        end = time.monotonic() + seconds
        while not msvcrt.kbhit():
            if time.monotonic() >= end:
                raise TimeoutError
            time.sleep(_SECONDS_BETWEEN_LOOKS)
        return readchar.readkey()

    def end_reading(*_) -> None:
        raise TimeoutError

    # Not select(): readkey() throws away what was typed before its call.
    old_handler = signal.signal(signal.SIGALRM, end_reading)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        return readchar.readkey()
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, old_handler)


class Cutie:
    """
    Command-line User Tools for simpler Input

    Source: https://github.com/Kamik423/cutie/blob/master/cutie.py

    Authors: Hans and Kamik423
    License: MIT (https://github.com/Kamik423/cutie/blob/master/license.md)
    """

    class DefaultKeys:
        """List of default keybindings.
        Attributes:
            interrupt(List[str]): Keys that cause a keyboard interrupt.
            select(List[str]): Keys that trigger list element selection.
            select_all(List[str]): Keys that trigger selection of all list elements.
            confirm(List[str]): Keys that trigger list confirmation.
            delete(List[str]): Keys that trigger character deletion.
            down(List[str]): Keys that select the element below.
            up(List[str]): Keys that select the element above.
        """

        interrupt: list[str] = [readchar.key.CTRL_C, readchar.key.CTRL_D]
        select: list[str] = [readchar.key.SPACE]
        select_all: list[str] = [readchar.key.CTRL_A]
        confirm: list[str] = [readchar.key.ENTER, readchar.key.CR, readchar.key.LF]
        delete: list[str] = [readchar.key.BACKSPACE]
        down: list[str] = [readchar.key.DOWN, 'j']
        up: list[str] = [readchar.key.UP, 'k']
        tab: list[str] = ['\t']

    @staticmethod
    def get_number(
        prompt: str, min_value: float | None = None, max_value: float | None = None, allow_float: bool = True
    ) -> float:
        """Get a number from user input.
        If an invalid number is entered the user will be prompted again.
        Args:
            prompt (str): The prompt asking the user to input.
            min_value (float, optional): The [inclusive] minimum value.
            max_value (float, optional): The [inclusive] maximum value.
            allow_float (bool, optional): Allow floats or force integers.
        Returns:
            float: The number input by the user.
        """
        return_value: float | None = None
        while return_value is None:
            input_value = input(prompt + ' ')
            try:
                return_value = float(input_value)
            except ValueError:
                print('Not a valid number.\033[K\033[1A\r\033[K', end='')
            if not allow_float and return_value is not None:
                if return_value != int(return_value):
                    print('Has to be an integer.\033[K\033[1A\r\033[K', end='')
                    return_value = None
            if min_value is not None and return_value is not None:
                if return_value < min_value:
                    print(f'Has to be at least {min_value}.\033[K\033[1A\r\033[K', end='')
                    return_value = None
            if max_value is not None and return_value is not None:
                if return_value > max_value:
                    print(f'Has to be at most {max_value}.\033[1A\r\033[K', end='')
                    return_value = None
            if return_value is not None:
                break
        print('\033[K', end='')
        if allow_float:
            return return_value
        return int(return_value)

    @staticmethod
    def secure_input(prompt: str) -> str:
        """Get secure input without showing it in the command line.
        Args:
            prompt (str): The prompt asking the user to input.
        Returns:
            str: The secure input.
        """
        return getpass.getpass(prompt + ' ')

    @staticmethod
    def select(
        options: list[str],
        caption_indices: list[int] | None = None,
        deselected_prefix: str = '\033[1m[ ]\033[0m ',
        selected_prefix: str = '\033[1m[\033[32;1mx\033[0;1m]\033[0m ',
        caption_prefix: str = '',
        selected_index: int = 0,
        confirm_on_select: bool = True,
        reserved_lines: int = 3,
    ) -> int:
        """Select an option from a list.
        Args:
            options (List[str]): The options to select from.
            caption_indices (List[int], optional): Non-selectable indices.
            deselected_prefix (str, optional): Prefix for deselected option ([ ]).
            selected_prefix (str, optional): Prefix for selected option ([x]).
            caption_prefix (str, optional): Prefix for captions ().
            selected_index (int, optional): The index to be selected at first.
            confirm_on_select (bool, optional): Select keys also confirm.
            reserved_lines (int, optional): How many lines of the terminal are
                reserved and should not be used.
        Returns:
            int: The index that has been selected.
        """
        if caption_indices is None:
            caption_indices = []

        max_index = len(options)
        max_lines = len(options) + 1  # Last line is for empty line

        # Lines that were output in the previous interation
        lines_printed = 0
        # By how many entries is the list shifted
        shift = 0

        while True:
            print(f'\033[{lines_printed}A')

            console_lines = shutil.get_terminal_size().lines
            # Extra empty line for correct terminal behavior
            view_hight = max(0, min(console_lines - reserved_lines, max_lines))
            # View consists of
            # (top-indicator)
            # entries
            # (bottom-indicator)
            # empty line

            # Visible entries: view height minus the top indicator
            if shift > (max_lines - 1) - (view_hight - 2):
                shift = (max_lines - 1) - (view_hight - 2)

            # Visible entries: view height minus top indicator, bottom indicator and empty line
            data_bottom = shift + (view_hight - 3)
            if shift == 0:
                # we do not need to print "x more lines above...", so we have one more entry line
                data_bottom += 1
            else:
                print(f'\033[K{shift} more lines above...')

            if data_bottom + 1 >= len(options):
                data_bottom = len(options)

            for i in range(shift, data_bottom):
                option = options[i]
                console_columns = shutil.get_terminal_size().columns - 5
                printable_option = option.expandtabs().replace('\n', ' ').replace('\r', ' ')
                if len(printable_option) > console_columns:
                    printable_option = printable_option[: (console_columns - 2)] + '..'

                if i not in caption_indices:
                    print(f'\033[K{selected_prefix if i == selected_index else deselected_prefix}{printable_option}')
                elif i in caption_indices:
                    print(f'\033[K{caption_prefix}{printable_option}')

            if data_bottom != len(options):
                print(f'{len(options) - data_bottom} more lines below...\033[K')

            lines_printed = view_hight

            keypress = readchar.readkey()
            if keypress in Cutie.DefaultKeys.up:
                new_index = selected_index
                while new_index > 0:
                    new_index -= 1
                    if new_index not in caption_indices:
                        selected_index = new_index
                        if selected_index < shift:
                            if shift == 2:
                                shift = 0
                            else:
                                shift = selected_index
                        break
            elif keypress in Cutie.DefaultKeys.down:
                new_index = selected_index
                while new_index < max_index - 1:
                    new_index += 1
                    if new_index not in caption_indices:
                        selected_index = new_index
                        if selected_index >= data_bottom and data_bottom != max_index:
                            shift = selected_index - (view_hight - 4)
                        break
            elif keypress in Cutie.DefaultKeys.confirm or confirm_on_select and keypress in Cutie.DefaultKeys.select:
                break
            elif keypress in Cutie.DefaultKeys.interrupt:
                raise KeyboardInterrupt
        return selected_index

    @staticmethod
    def select_multiple(
        options: list[str],
        caption_indices: list[int] | None = None,
        deselected_unticked_prefix: str = '\033[1m( )\033[0m ',
        deselected_ticked_prefix: str = '\033[1m(\033[32mx\033[0;1m)\033[0m ',
        selected_unticked_prefix: str = '\033[32;1m{ }\033[0m ',
        selected_ticked_prefix: str = '\033[32;1m{x}\033[0m ',
        caption_prefix: str = '',
        ticked_indices: list[int] | None = None,
        cursor_index: int = 0,
        minimal_count: int = 0,
        maximal_count: int | None = None,
        hide_confirm: bool = False,
        deselected_confirm_label: str = '\033[1m(( confirm ))\033[0m',
        selected_confirm_label: str = '\033[1;32m{{ confirm }}\033[0m',
        reserved_lines: int = 3,
    ) -> list[int]:
        """Select multiple options from a list.
        Args:
            options (List[str]): The options to select from.
            caption_indices (List[int], optional): Non-selectable indices.
            deselected_unticked_prefix (str, optional): Prefix for lines that are
                not selected and not ticked (( )).
            deselected_ticked_prefix (str, optional): Prefix for lines that are
                not selected but ticked ((x)).
            selected_unticked_prefix (str, optional): Prefix for lines that are
                selected but not ticked ({ }).
            selected_ticked_prefix (str, optional): Prefix for lines that are
                selected and ticked ({x}).
            caption_prefix (str, optional): Prefix for captions ().
            ticked_indices (List[int], optional): Indices that are
                ticked initially.
            cursor_index (int, optional): The index the cursor starts at.
            minimal_count (int, optional): The minimal amount of lines
                that have to be ticked.
            maximal_count (int, optional): The maximal amount of lines
                that have to be ticked.
            hide_confirm (bool, optional): Hide the confirm button.
                This causes <ENTER> to confirm the entire selection and not just
                tick the line.
            deselected_confirm_label (str, optional): The confirm label
                if not selected ((( confirm ))).
            selected_confirm_label (str, optional): The confirm label
                if selected ({{ confirm }}).
            reserved_lines (int, optional): How many lines of the terminal are
                reserved and should not be used.
        Returns:
            List[int]: The indices that have been selected
        """
        if caption_indices is None:
            caption_indices = []
        if ticked_indices is None:
            ticked_indices = []
        max_index = len(options) - (1 if hide_confirm else 0)
        max_lines = len(options) + 2  # Last two line are for confirm / error / bottom-indicator + empty line
        error_message = ''

        # Lines that were output in the previous interation
        lines_printed = 0
        # By how many entries is the list shifted
        shift = 0

        while True:
            print(f'\033[{lines_printed}A')

            console_lines = shutil.get_terminal_size().lines
            # Extra empty line for correct terminal behavior
            view_hight = max(0, min(console_lines - reserved_lines, max_lines))
            # View consists of
            # (top-indicator)
            # entries
            # (bottom-indicator / error / confirm)
            # empty line

            # Visible entries: view height minus the bottom line (indicator, confirm or error) and the top indicator
            if shift > (max_lines - 1) - (view_hight - 2):
                shift = (max_lines - 1) - (view_hight - 2)

            # Visible entries: view height minus top indicator, bottom line and empty line
            data_bottom = shift + (view_hight - 3)
            if shift == 0:
                # we do not need to print "x more lines above...", so we have one more entry line
                data_bottom += 1
            else:
                print(f'\033[K{shift} more lines above...')

            if data_bottom > len(options):
                data_bottom = len(options)

            for i in range(shift, data_bottom):
                option = options[i]
                console_columns = shutil.get_terminal_size().columns - 5
                printable_option = option.expandtabs().replace('\n', ' ').replace('\r', ' ')
                if len(printable_option) > console_columns:
                    printable_option = printable_option[: (console_columns - 2)] + '..'

                prefix = ''
                if i in caption_indices:
                    prefix = caption_prefix
                elif i == cursor_index:
                    if i in ticked_indices:
                        prefix = selected_ticked_prefix
                    else:
                        prefix = selected_unticked_prefix
                else:
                    if i in ticked_indices:
                        prefix = deselected_ticked_prefix
                    else:
                        prefix = deselected_unticked_prefix
                print(f'\033[K{prefix}{printable_option}')

            if data_bottom == len(options):
                # we do not need to print "x more lines below...", instead we print the confirm label or an error
                if hide_confirm:
                    print(f'{error_message}\033[K')
                else:
                    if cursor_index == max_index:
                        print(f'{selected_confirm_label} {error_message}\033[K')
                    else:
                        print(f'{deselected_confirm_label} {error_message}\033[K')
            else:
                print(f'{len(options) - data_bottom} more lines below... {error_message}\033[K')

            lines_printed = view_hight

            error_message = ''
            keypress = readchar.readkey()
            if keypress in Cutie.DefaultKeys.up:
                new_index = cursor_index
                while new_index > 0:
                    new_index -= 1
                    if new_index not in caption_indices:
                        cursor_index = new_index
                        if cursor_index < shift:
                            if shift == 2:
                                shift = 0
                            else:
                                shift = cursor_index
                        break
            elif keypress in Cutie.DefaultKeys.down:
                new_index = cursor_index
                while new_index + 1 <= max_index:
                    new_index += 1
                    if new_index not in caption_indices:
                        cursor_index = new_index
                        if cursor_index >= data_bottom and data_bottom != len(options):
                            shift = cursor_index - (view_hight - 4)
                        break
            elif keypress in Cutie.DefaultKeys.select:
                if cursor_index in ticked_indices:
                    if len(ticked_indices) - 1 >= minimal_count:
                        ticked_indices.remove(cursor_index)
                elif maximal_count is not None:
                    if len(ticked_indices) + 1 <= maximal_count:
                        ticked_indices.append(cursor_index)
                else:
                    ticked_indices.append(cursor_index)
            elif keypress in Cutie.DefaultKeys.confirm:
                if minimal_count > len(ticked_indices):
                    error_message = f'Must select at least {minimal_count} options'
                elif maximal_count is not None and maximal_count < len(ticked_indices):
                    error_message = f'Must select at most {maximal_count} options'
                else:
                    break
            elif keypress in Cutie.DefaultKeys.select_all:
                for i in range(len(options)):
                    if i not in ticked_indices:
                        ticked_indices.append(i)
            elif keypress in Cutie.DefaultKeys.interrupt:
                raise KeyboardInterrupt
        print('\033[1A\033[K', end='', flush=True)
        return ticked_indices

    @staticmethod
    def prompt_yes_or_no(
        question: str,
        yes_text: str = 'Yes',
        no_text: str = 'No',
        has_to_match_case: bool = False,
        enter_empty_confirms: bool = True,
        default_is_yes: bool = False,
        deselected_prefix: str = '  ',
        selected_prefix: str = '\033[31m>\033[0m ',
        char_prompt: bool = True,
        seconds_to_answer: float | None = None,
    ) -> bool | None:
        """Prompt the user to input yes or no.
        Args:
            question (str): The prompt asking the user to input.
            yes_text (str, optional): The text corresponding to 'yes'.
            no_text (str, optional): The text corresponding to 'no'.
            has_to_match_case (bool, optional): Does the case have to match.
            enter_empty_confirms (bool, optional): Does enter on empty string work.
            default_is_yes (bool, optional): Is yes selected by default (no).
            deselected_prefix (str, optional): Prefix if something is deselected.
            selected_prefix (str, optional): Prefix if something is selected (> )
            char_prompt (bool, optional): Add a [Y/N] to the prompt.
            seconds_to_answer (float, optional): How long to wait for the first key.
        Returns:
            Optional[bool]: The bool what has been selected. None if nobody has pressed a key in time.
        """
        is_yes = default_is_yes
        is_selected = enter_empty_confirms
        current_message = ''
        if char_prompt:
            if default_is_yes:
                yn_prompt = f' ({yes_text[0]}/{no_text[0].lower()}) '
            else:
                yn_prompt = f' ({yes_text[0].lower()}/{no_text[0]}) '
        else:
            yn_prompt = ': '
        print()
        while True:
            yes = is_yes and is_selected
            no = not is_yes and is_selected
            print(f'\033[K{selected_prefix if yes else deselected_prefix}{yes_text}')
            print(f'\033[K{selected_prefix if no else deselected_prefix}{no_text}')
            print(f'\033[3A\r\033[K{question}{yn_prompt}{current_message}', end='', flush=True)
            if seconds_to_answer is None:
                keypress = readchar.readkey()
            else:
                try:
                    keypress = _read_key_in_time(seconds_to_answer)
                except TimeoutError:
                    print('\n\n')
                    return None
                # Somebody is there.
                seconds_to_answer = None
            if keypress in Cutie.DefaultKeys.down or keypress in Cutie.DefaultKeys.up:
                is_yes = not is_yes
                is_selected = True
                current_message = yes_text if is_yes else no_text
            elif keypress in Cutie.DefaultKeys.interrupt:
                raise KeyboardInterrupt
            elif keypress in Cutie.DefaultKeys.confirm:
                if is_selected:
                    break
            elif keypress is not None:
                if keypress in Cutie.DefaultKeys.tab:
                    pass
                elif keypress in Cutie.DefaultKeys.delete:
                    if current_message:
                        current_message = current_message[:-1]
                else:
                    current_message += keypress

                match_yes = yes_text
                match_no = no_text
                match_text = current_message
                if not has_to_match_case:
                    match_yes = match_yes.upper()
                    match_no = match_no.upper()
                    match_text = match_text.upper()
                if match_no.startswith(match_text):
                    is_selected = True
                    is_yes = False
                elif match_yes.startswith(match_text):
                    is_selected = True
                    is_yes = True
                else:
                    is_selected = False

                if keypress in Cutie.DefaultKeys.tab and is_selected:
                    current_message = yes_text if is_yes else no_text
            print()
        print('\033[K\n\033[K\n\033[K\n\033[3A')
        return is_selected and is_yes
