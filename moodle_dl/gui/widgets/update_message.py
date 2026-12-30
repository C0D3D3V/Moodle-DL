from moodle_dl.gui.updates import Step, Updates
from moodle_dl.gui.widgets.message import Message
from moodle_dl.gui.widgets.update_buttons import UpdateButtons


class UpdateMessage(Message):
    "Offers the update for videos after a run in which a video failed. Afterwards it shows the state of the update."

    def __init__(self, updates: Updates) -> None:
        super().__init__()
        self._updates = updates
        self._failed_videos = 0
        self.setObjectName('update_message')
        self.buttons = UpdateButtons(self, updates, 'after_failed_video', kind_of_restart='primary')
        updates.changed.connect(self._show_state)

    def offer(self, failed_videos: int) -> None:
        if failed_videos and self._updates.can_help_after_a_failed_video():
            self._updates.forget_old_result()
            self._failed_videos = failed_videos
            self._show_state()

    def withdraw(self) -> None:
        self._failed_videos = 0
        self.clear()

    def _show_state(self) -> None:
        if not self._failed_videos:
            return
        step = self._updates.step
        level = 'info'
        if step is Step.NONE:
            advice = self.tr('Websites with videos change often. Then an update for videos often helps.')
            text = f'{self._count_failed_videos()} {advice}'
        elif step is Step.NOTHING_NEWER:
            text = self._describe_another_reason()
        else:
            text, level = self._updates.describe_step()
            if step is Step.INSTALLED:
                text += ' ' + self.tr('Then it looks for new files again and also finds the missing videos.')
        if text != self.text():
            self.show_text(text, level, is_announced=self.parentWidget().isVisible())
        self.buttons.show(step is Step.NONE, text)

    def _describe_another_reason(self) -> str:
        if self._failed_videos == 1:
            return self.tr(
                'There is no newer update for videos. So there is another reason. Maybe the video was deleted or needs'
                ' a login.'
            )
        return self.tr(
            'There is no newer update for videos. So there is another reason. Maybe the videos were deleted or need a'
            ' login.'
        )

    def _count_failed_videos(self) -> str:
        if self._failed_videos == 1:
            return self.tr('1 video could not be downloaded.')
        return self.tr('{} videos could not be downloaded.').format(self._failed_videos)
