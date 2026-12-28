import re

from moodle_dl.notifications.chat_formatter import ChatFormatter

_ADDRESS = re.compile(r'(https?://[^\s<>]+)')
_MARKUP = re.compile(r'([\\*_~`|<>\[\]#])')
# Lists that start with a sign or a number
_START_OF_LIST = re.compile(r'^([ \t]*)([-+]|\d+(?=\.))(\.?)(?=\s)', re.MULTILINE)


class DiscordFormatter(ChatFormatter):
    "For the Markdown of Discord"

    def escape(self, text: str) -> str:
        # In an address, a backslash would become part of it, and Discord finds no markup there.
        parts = _ADDRESS.split(text)
        parts[::2] = [_MARKUP.sub(r'\\\1', part) for part in parts[::2]]
        return _START_OF_LIST.sub(_escape_start_of_list, ''.join(parts))

    def escape_name_of_link(self, text: str) -> str:
        # Also inside of an address, because it could end the name and begin the address of another link.
        return _MARKUP.sub(r'\\\1', text).replace('://', r'\://')

    def bold(self, escaped_text: str) -> str:
        return f'**{escaped_text}**'

    def link(self, escaped_text: str, address: str) -> str:
        address = address.replace('(', '%28').replace(')', '%29')
        return f'[{escaped_text}]({address})'

    def course_heading(self, escaped_name: str, address: str) -> str:
        return self.link(self.bold(escaped_name), address) if address else self.bold(escaped_name)

    def code(self, text: str) -> str:
        return '```\n' + text.replace('```', "'''") + '\n```'


def _escape_start_of_list(start: re.Match) -> str:
    return f'{start[1]}{start[2]}\\{start[3]}' if start[3] else f'{start[1]}\\{start[2]}'
