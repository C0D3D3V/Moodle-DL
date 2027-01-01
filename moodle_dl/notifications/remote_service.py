"""What all channels have in common that send a message to the user."""

import logging
import os
from abc import abstractmethod
from collections.abc import Callable
from typing import Any

from moodle_dl.failures import classify_failed_download, find_folder_of_problem
from moodle_dl.language import load_translations
from moodle_dl.left_out_courses import LeftOutCourse
from moodle_dl.logging_setup import LOG_FILE_NAME
from moodle_dl.notifications.message import Message, Room
from moodle_dl.notifications.message_builder import FailedFile, MessageBuilder
from moodle_dl.notifications.news import collect_news, name_of_file
from moodle_dl.notifications.notification_service import NotificationService


class MessageTooLargeError(RuntimeError):
    "The server never takes this message, but maybe a shorter one."


class RemoteNotificationService(NotificationService):
    ROOM: Room

    @abstractmethod
    def write(self, message: Message) -> list[Any]:
        "@return: What has to be sent, usually one item. A long message can need several."

    @abstractmethod
    def deliver(self, items: list[Any]) -> None:
        "Raise an error only if nothing was delivered."

    def is_short_enough(self, items: list[Any]) -> bool:
        "Whether one message is enough"
        return len(items) == 1

    def notify_about_changes_in_moodle(self, changes) -> None:
        news = collect_news(changes, self.config)
        if self.is_configured() and news:
            builder = self._create_builder()
            self._send(lambda room: builder.build_changes(news, room))

    def notify_about_error(self, error: BaseException) -> None:
        if not self.sends_error_reports():
            return
        opts = self.config.opts
        log_path = os.path.join(opts.log_file_path, LOG_FILE_NAME) if opts.log_to_file else ''
        folder = find_folder_of_problem(error, self.config.get_download_path(), self.config.get_misc_files_path())
        message = self._create_builder().build_error(error, folder, log_path)
        self._send(lambda _room: message)

    def notify_about_failed_downloads(self, failed_downloads) -> None:
        if not self.sends_error_reports() or not failed_downloads:
            return
        files = [
            FailedFile(
                name=name_of_file(task.file),
                course=self.config.get_name_of_course(task.course.id, task.course.fullname),
                failure=classify_failed_download(task.status.error),
                other_files=getattr(task.status.error, 'other_affected_files', 0),
            )
            for task in failed_downloads
        ]
        builder = self._create_builder()
        self._send(lambda room: builder.build_failed_downloads(files, room))

    def notify_about_left_out_courses(self, courses: list[LeftOutCourse]) -> None:
        if not self.sends_error_reports() or not courses:
            return
        builder = self._create_builder()
        self._send(lambda room: builder.build_left_out_courses(courses, room))

    def send_test_message(self) -> None:
        "Raise an error if it does not arrive."
        message = self._create_builder().build_test()
        self._send(lambda _room: message)

    def _create_builder(self) -> MessageBuilder:
        return MessageBuilder(load_translations(self.config.get_language()))

    def _send(self, build: Callable[[Room], Message]) -> None:
        room = self.ROOM
        has_complete_lists = self.config.has_complete_lists_in_notifications()
        has_complete_texts = self.config.has_complete_texts_in_notifications()
        if has_complete_lists:
            room = room.with_complete_lists()
        if has_complete_texts:
            room = room.with_complete_texts()
        may_need_several_messages = has_complete_lists or has_complete_texts
        try:
            self.deliver(self.write(build(room)) if may_need_several_messages else self._write_short(build))
        except MessageTooLargeError as error:
            if not may_need_several_messages:
                raise
            logging.warning('%s The complete lists and texts are left out.', error)
            self.deliver(self._write_short(build))

    def _write_short(self, build: Callable[[Room], Message]) -> list[Any]:
        room = self.ROOM
        items = self.write(build(room))
        while not self.is_short_enough(items) and (room := room.smaller()) is not None:
            items = self.write(build(room))
        return items
