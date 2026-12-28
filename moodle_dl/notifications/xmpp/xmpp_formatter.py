from moodle_dl.notifications.chat_formatter import PlainTextFormatter


class XmppFormatter(PlainTextFormatter):
    "Message styling (XEP-0393). It has no way to escape a character."

    def bold(self, escaped_text: str) -> str:
        return f'*{escaped_text}*'
