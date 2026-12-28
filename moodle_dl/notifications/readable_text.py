"""Turns a saved Markdown or HTML text into plain text that reads well in a message."""

import re

import html2text

_IMAGE = re.compile(r'!\[([^\]\n]*)\]\((?:<[^>\n]*>|[^)\s]*)(?:\s+"[^"\n]*")?\)')
_LINK = re.compile(r'\[([^\]\n]*)\]\((<[^>\n]*>|[^)\s]*)(?:\s+"[^"\n]*")?\)')
_BOLD = re.compile(r'\*\*(\S(?:[^\n]*?\S)?)\*\*')
_ITALIC = re.compile(r'(?<!\w)_(\S(?:[^\n]*?\S)?)_(?!\w)')
_ESCAPED = re.compile(r'\\([\\`*_{}\[\]()#+.!|>~-])')
_HEADING = re.compile(r'#{1,6}\s+')
_BULLET = re.compile(r'(\s*)[*+-]\s+')
# A line that starts something of its own: a list entry, a quote, a table, a heading or code
_NEW_BLOCK = re.compile(r'\s*(?:[*+-]\s|\d+[.\\]|>|\||#)|\s{4}')


def html_to_text(content: str) -> str:
    converter = html2text.HTML2Text(bodywidth=0)
    converter.use_automatic_links = False
    return markdown_to_text(converter.handle(content))


def markdown_to_text(content: str) -> str:
    "The descriptions that Moodle-DL saves have at most 78 characters in a line, so the lines are joined again."
    lines: list[str] = []
    can_continue = False
    for line in content.splitlines():
        text = line.strip()
        if not text:
            if lines and lines[-1]:
                lines.append('')
            can_continue = False
            continue
        if can_continue and not _NEW_BLOCK.match(line):
            lines[-1] += ' ' + text
        else:
            lines.append(line.rstrip())
        # Two spaces at the end are a line break.
        can_continue = not line.endswith('  ')
    return '\n'.join(map(_without_markup, lines)).strip()


def _without_markup(line: str) -> str:
    line = _IMAGE.sub(r'\1', line)
    line = _LINK.sub(_link_as_text, line)
    line = _BOLD.sub(r'\1', line)
    line = _ITALIC.sub(r'\1', line)
    line = _HEADING.sub('', line, count=1) if _HEADING.match(line) else line
    line = _BULLET.sub(r'\1- ', line, count=1) if _BULLET.match(line) else line
    return _ESCAPED.sub(r'\1', line)


def _link_as_text(link: re.Match) -> str:
    name, address = link[1].strip(), link[2].strip('<>')
    # Addresses of downloaded files are paths on the computer, which nobody can open in a message.
    if not address.startswith(('http://', 'https://')) or name == address:
        return name
    return f'{name} ({address})' if name else address
