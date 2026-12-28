import html

from moodle_dl.notifications.chat_formatter import ChatFormatter


class TelegramFormatter(ChatFormatter):
    "For the parse mode HTML of the bot API"

    def escape(self, text: str) -> str:
        return html.escape(text, quote=False)

    def bold(self, escaped_text: str) -> str:
        return f'<b>{escaped_text}</b>'

    def link(self, escaped_text: str, address: str) -> str:
        return f'<a href="{html.escape(address)}">{escaped_text}</a>'

    def course_heading(self, escaped_name: str, address: str) -> str:
        return self.link(self.bold(escaped_name), address) if address else self.bold(escaped_name)

    def quote(self, escaped_text: str) -> str:
        return f'<blockquote>{escaped_text}</blockquote>'

    def code(self, text: str) -> str:
        return f'<pre>{self.escape(text)}</pre>'
