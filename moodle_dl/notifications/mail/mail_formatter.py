"""Writes a message as HTML and as plain text. Tables and inline styles, because mail programs know little else."""

import html
import re
from dataclasses import dataclass

from moodle_dl.notifications.chat_formatter import PlainTextFormatter
from moodle_dl.notifications.message import Entry, Group, Link, Message, MessageKind
from moodle_dl.notifications.news import State

PICTURE_ID = 'ribbon@moodle-dl'

_FONT = "font-family:-apple-system,'Segoe UI','Noto Sans',Roboto,Helvetica,Arial,sans-serif"
_TABLE = 'role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="border-collapse:collapse'
_BAND = '#0B6262'
_INDENTATION = re.compile('^ +', re.MULTILINE)
_COMMAND = re.compile(r'(moodle-dl(?: --[\w-]+)+)')


@dataclass(frozen=True)
class _Color:
    "The class is only for the dark style. Every element also has the light colour, because many programs drop styles."

    name: str
    light: str
    dark: str

    @property
    def text(self) -> str:
        return f'color:{self.light}'


_INK = _Color('ink', '#14201F', '#E9F0EF')
_MUTED = _Color('muted', '#4A5A58', '#A9B8B6')
_ACCENT = _Color('accent', '#0B6262', '#62CBC2')
_NEWS = _Color('news', '#1D568F', '#99C5F7')
_WARNING = _Color('warning', '#844800', '#F3BA6B')
_PROBLEM = _Color('problem', '#A32020', '#FFA39B')
_COLOR_OF_STATE = {
    State.NEW: _NEWS,
    State.MOVED: _NEWS,
    State.RENAMED: _NEWS,
    State.CHANGED: _WARNING,
    State.DELETED: _MUTED,
}

# The backgrounds and lines
_PAGE = _Color('page', '#F5F7F7', '#161D1D')
_CARD = _Color('card', '#FFFFFF', '#1E2727')
_PROBLEM_BOX = _Color('problem-box', '#FBE5E3', '#432220')
_CODE_BOX = _Color('code-box', '#F0F4F3', '#161D1D')
_LINE = _Color('line', '#D0DAD9', '#354342')

_DARK_STYLE = (
    '@media (prefers-color-scheme:dark){'
    + ''.join(
        f'.{color.name}{{color:{color.dark}!important}}' for color in (_INK, _MUTED, _ACCENT, _NEWS, _WARNING, _PROBLEM)
    )
    + ''.join(
        f'.{color.name}{{background-color:{color.dark}!important}}' for color in (_PAGE, _CARD, _PROBLEM_BOX, _CODE_BOX)
    )
    + f'.{_LINE.name}{{border-color:{_LINE.dark}!important}}}}'
)


# Outlook for Windows ignores the greatest width.
_CARD_FOR_OUTLOOK = (
    '<!--[if mso]><table role="presentation" width="600" align="center" cellspacing="0" cellpadding="0" border="0">'
    '<tr><td><![endif]-->',
    '<!--[if mso]></td></tr></table><![endif]-->',
)


def write_html(message: Message, language: str) -> str:
    "The picture has the content id PICTURE_ID."
    kind = html.escape(message.kind_name)
    header = (
        f'<table {_TABLE}"><tr>'
        f'<td width="72" valign="top" bgcolor="{_BAND}" style="width:72px;padding:0;background-color:{_BAND};'
        'vertical-align:top">'
        f'<img src="cid:{PICTURE_ID}" width="72" height="72" alt="" style="display:block;border:0"></td>'
        f'<td bgcolor="{_BAND}" style="padding:0 20px 0 8px;background-color:{_BAND};vertical-align:middle">'
        f'<div style="{_FONT};font-size:20px;line-height:26px;font-weight:700;color:#FFFFFF">Moodle-DL</div>'
        f'<div style="{_FONT};font-size:14px;line-height:20px;color:#D3E8E6">{kind}</div></td></tr></table>'
    )
    foot = (
        f'<tr><td class="line muted" style="padding:14px 24px 18px;border-top:1px solid {_LINE.light};{_FONT};'
        f'font-size:13px;line-height:19px;{_MUTED.text}">{html.escape(message.last_line)}</td></tr>'
    )
    before_card, after_card = _CARD_FOR_OUTLOOK
    return (
        f'<!DOCTYPE html><html lang="{language}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width">'
        '<meta name="color-scheme" content="light dark"><meta name="supported-color-schemes" content="light dark">'
        f'<title>{html.escape(message.title)}</title><style>{_DARK_STYLE}</style></head>'
        f'<body class="page" style="margin:0;padding:16px 0;background-color:{_PAGE.light}">'
        # Mail programs show the start of the text beside the subject.
        '<div style="display:none;max-height:0;overflow:hidden;font-size:1px;line-height:1px;mso-hide:all">'
        f'{html.escape(message.preview)}</div>{before_card}'
        f'<table bgcolor="{_CARD.light}" {_TABLE};max-width:600px;margin:0 auto;background-color:{_CARD.light}"'
        ' class="card">'
        f'<tr><td style="padding:0">{header}</td></tr>'
        f'<tr><td style="padding:22px 24px 24px">{_body(message)}</td></tr>{foot}</table>{after_card}</body></html>'
    )


class _PlainPartFormatter(PlainTextFormatter):
    def course_heading(self, escaped_name: str, address: str) -> str:
        return self.link(escaped_name, address) if address else escaped_name


def write_plain_text(message: Message) -> str:
    text = _PlainPartFormatter().write_all(message)
    parts = (message.title, text, message.hint, f'-- \n{message.last_line}')
    return '\n\n'.join(part for part in parts if part) + '\n'


def _body(message: Message) -> str:
    parts = [
        f'<h1 class="ink" style="margin:0 0 10px;{_FONT};font-size:23px;line-height:30px;font-weight:700;'
        f'overflow-wrap:anywhere;{_INK.text}">{html.escape(message.title)}</h1>'
    ]
    parts += [_paragraph(text, color=_MUTED) for text in message.paragraphs]
    if message.text:
        parts.append(
            f'<div class="line" style="border-top:1px solid {_LINE.light};border-bottom:1px solid {_LINE.light};'
            f'padding:14px 0 0">{_text_of_teacher(message.text)}</div>'
        )
    if message.text_note:
        parts.append(_paragraph(message.text_note, 14, _MUTED, margin='10px 0 0'))
    for group in message.groups:
        parts.append(_problem(group) if message.kind == MessageKind.PROBLEM else _course(group))
    if message.more:
        parts.append(_paragraph(message.more, 14, _MUTED, margin='14px 0 0'))
    if message.hint:
        parts.append(_paragraph(message.hint, 14, _MUTED, margin='14px 0 0'))
    if message.link is not None:
        parts.append(_link(message.link))
    if message.advice:
        parts.append(
            f'<h2 class="ink" style="margin:4px 0 4px;{_FONT};font-size:16px;line-height:24px;font-weight:700;'
            f'{_INK.text}">{html.escape(message.heading_of_advice)}</h2>{_paragraph(message.advice)}'
        )
    if message.technical_text:
        parts.append(_paragraph(message.technical_heading, 14, _MUTED, margin='0 0 4px'))
        parts.append(
            f'<div class="ink code-box" style="font:14px/20px Consolas,Menlo,monospace;{_INK.text};'
            f'background-color:{_CODE_BOX.light};padding:10px 12px;overflow-wrap:anywhere">'
            f'{html.escape(message.technical_text)}</div>'
        )
    if message.log_note:
        parts.append(_paragraph(message.log_note, 14, _MUTED, margin='14px 0 0'))
    return ''.join(parts)


def _paragraph(text: str, size: int = 16, color: _Color = _INK, margin: str = '0 0 14px', weight: int = 400) -> str:
    content = _COMMAND.sub(r'<code>\1</code>', html.escape(text))
    # Outlook ignores white-space:pre.
    content = _INDENTATION.sub(lambda spaces: '&nbsp;' * len(spaces[0]), content).replace('\n', '<br>')
    return (
        f'<p class="{color.name}" style="margin:{margin};{_FONT};font-size:{size}px;line-height:{size * 3 // 2}px;'
        f'font-weight:{weight};overflow-wrap:anywhere;{color.text}">{content}</p>'
    )


def _text_of_teacher(text: str, size: int = 16) -> str:
    return ''.join(_paragraph(paragraph, size) for paragraph in text.split('\n\n'))


def _link(link: Link) -> str:
    return (
        f'<p style="margin:18px 0 0"><a class="accent" href="{html.escape(link.address)}" style="{_FONT};'
        f'font-size:16px;font-weight:600;{_ACCENT.text}">{html.escape(link.text)}</a></p>'
    )


def _course(group: Group) -> str:
    content = ''
    if group.heading:
        name = html.escape(group.heading)
        if group.address:
            name = (
                f'<a class="accent" href="{html.escape(group.address)}"'
                f' style="{_ACCENT.text};text-decoration:underline">'
                f'{name}</a>'
            )
        content = (
            f'<h2 class="accent" style="margin:18px 0 4px;{_FONT};font-size:17px;line-height:24px;font-weight:700;'
            f'overflow-wrap:anywhere;{_ACCENT.text}">{name}</h2>'
        )
    content += f'<table {_TABLE}">{"".join(map(_row, group.entries))}</table>'
    if group.more:
        content += _paragraph(group.more, 14, _MUTED, margin='8px 0 0')
    return content


def _row(entry: Entry) -> str:
    line = f'border-top:1px solid {_LINE.light}'
    color = _COLOR_OF_STATE.get(entry.state, _MUTED)
    text = f'<tr><td colspan="2">{_text_of_teacher(entry.text, 15)}</td></tr>' if entry.text else ''
    return (
        f'<tr><td class="line" style="padding:9px 12px 9px 0;{line};{_FONT}">'
        f'<div class="ink" style="font-size:16px;line-height:22px;overflow-wrap:anywhere;{_INK.text}">'
        f'{html.escape(entry.name)}</div>'
        f'<div class="muted" style="font-size:14px;line-height:20px;overflow-wrap:anywhere;{_MUTED.text}">'
        f'{html.escape(entry.place_and_note)}</div></td>'
        f'<td align="right" class="line {color.name}" style="padding:9px 0;{line};vertical-align:top;'
        f'{_FONT};font-size:14px;line-height:22px;font-weight:600;{color.text}">'
        f'{html.escape(entry.state_name)}</td></tr>{text}'
    )


def _problem(group: Group) -> str:
    parts = [
        f'<table {_TABLE};margin:0 0 6px"><tr><td class="problem-box" bgcolor="{_PROBLEM_BOX.light}"'
        f' style="padding:9px 12px;background-color:{_PROBLEM_BOX.light}">'
        f'<h2 class="problem" style="margin:0;{_FONT};font-size:16px;line-height:23px;font-weight:600;'
        f'overflow-wrap:anywhere;{_PROBLEM.text}">{html.escape(group.heading)}</h2></td></tr></table>'
    ]
    for entry in group.entries:
        parts.append(_paragraph(entry.name, 15, margin='0 0 2px'))
        if entry.technical_text:
            parts.append(_paragraph(entry.technical_text, 14, _MUTED, margin='0 0 6px'))
    if group.more:
        parts.append(_paragraph(group.more, 15, _MUTED, margin='0 0 2px'))
    if group.advice:
        parts.append(_paragraph(group.advice, 15, margin='8px 0 2px', weight=600))
    return ''.join(parts) + '<div style="height:18px"></div>'
