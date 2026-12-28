from moodle_dl.notifications.chat_formatter import PlainTextFormatter


class NtfyFormatter(PlainTextFormatter):
    "ntfy shows plain text, and a click on the message opens the link."

    def link(self, escaped_text: str, address: str) -> str:
        return ''

    def quote(self, escaped_text: str) -> str:
        return escaped_text
