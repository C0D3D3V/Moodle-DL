from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QPushButton

from moodle_dl.gui.updates import Step, Updates
from moodle_dl.gui.widgets.forms import button


class UpdateButtons(QObject):
    """
    The buttons of the update for videos. They stand in a card or a message, `place`, which takes the focus while the
    update runs and no button is there.
    """

    def __init__(self, place, updates: Updates, name: str, kind_of_restart: str = '') -> None:
        "`name` keeps the object names of two places apart."
        super().__init__(place)
        self._place = place
        self._updates = updates
        self._was_pressed_here = False
        self.get_btn = button(f'get_update_{name}', self.tr('Get update'), 'download')
        self.get_btn.clicked.connect(self._on_get)
        self.restart_btn = button(f'restart_{name}', self.tr('Restart Moodle-DL'), 'refresh-cw', kind_of_restart)
        for update_button in (self.get_btn, self.restart_btn):
            place.add_button(update_button)
            # Before show(), nothing is offered.
            update_button.hide()

    def _on_get(self) -> None:
        self._was_pressed_here = True
        self._updates.install()

    def show(self, is_update_offered: bool, description: str) -> None:
        step = self._updates.step
        had_focus = self._place.hasFocus() or self.get_btn.hasFocus() or self.restart_btn.hasFocus()
        is_failed = step is Step.FAILED
        self.get_btn.setText(self.tr('Try again') if is_failed else self.tr('Get update'))
        self.get_btn.setAccessibleName('' if is_failed else self.tr('Get update for videos'))
        shown = None
        if step is Step.INSTALLED:
            shown = self.restart_btn
        elif step is not Step.RUNNING and (is_failed or is_update_offered):
            shown = self.get_btn
        for update_button in (self.get_btn, self.restart_btn):
            update_button.setVisible(update_button is shown)
            update_button.setAccessibleDescription(description)
        if had_focus or self._was_pressed_here:
            # Only then: a click on a card without a button does nothing.
            self._place.setFocusPolicy(Qt.FocusPolicy.NoFocus if shown else Qt.FocusPolicy.ClickFocus)
            (shown or self._place).setFocus()
        self._was_pressed_here = False

    def first(self) -> QPushButton | None:
        return next((shown for shown in (self.get_btn, self.restart_btn) if not shown.isHidden()), None)
