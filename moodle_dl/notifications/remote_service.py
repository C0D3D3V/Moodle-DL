"""What all channels have in common that send a message to the user."""

import os
from abc import abstractmethod
from collections.abc import Callable
from typing import Any

from moodle_dl.failures import classify_failed_download
from moodle_dl.language import load_translations
from moodle_dl.notifications.message import Message, Room
from moodle_dl.notifications.message_builder import FailedFile, MessageBuilder
from moodle_dl.notifications.news import collect_news
from moodle_dl.notifications.notification_service import NotificationService


class RemoteNotificationService(NotificationService):
    ROOM: Room

    @abstractmethod
    def write(self, message: Message) -> list[Any]:
        "@return: What has to be sent, usually one item. A long message can need several."

    @abstractmethod
    def deliver(self, items: list[Any]) -> None:
        "Raise an error only if nothing was delivered."

    def notify_about_changes_in_moodle(self, changes) -> None:
        news = collect_news(changes, self.config)
        if self.is_configured() and news:
            builder = self._create_builder()
            self._send(lambda room: builder.build_changes(news, room))

    def notify_about_error(self, error: BaseException) -> None:
        if not self._sends_error_reports():
            return
        opts = self.config.opts
        log_path = os.path.join(opts.log_file_path, 'MoodleDL.log') if opts.log_to_file else ''
        message = self._create_builder().build_error(error, self.config.get_download_path(), log_path)
        self._send(lambda _room: message)

    def notify_about_failed_downloads(self, failed_downloads) -> None:
        if not self._sends_error_reports() or not failed_downloads:
            return
        files = [
            FailedFile(
                name=task.file.content_filename,
                course=self.config.get_name_of_course(task.course.id, task.course.fullname),
                failure=classify_failed_download(task.status.error),
                error_text=task.status.get_error_text(),
                other_files=getattr(task.status.error, 'other_affected_files', 0),
            )
            for task in failed_downloads
        ]
        builder = self._create_builder()
        self._send(lambda room: builder.build_failed_downloads(files, room))

    def send_test_message(self) -> None:
        "Raise an error if it does not arrive."
        message = self._create_builder().build_test()
        self._send(lambda _room: message)

    def _create_builder(self) -> MessageBuilder:
        return MessageBuilder(load_translations(self.config.get_language()))

    def _send(self, build: Callable[[Room], Message]) -> None:
        room = self.ROOM
        if self.config.has_complete_lists_in_notifications():
            room = room.with_complete_lists()
        if self.config.has_complete_texts_in_notifications():
            room = room.with_complete_texts()
        items = self.write(build(room))
        # Complete lists or texts may need several messages.
        while len(items) > 1 and room.text_length is not None and room.courses is not None:
            room = room.smaller()
            if room is None:
                break
            items = self.write(build(room))
        self.deliver(items)
