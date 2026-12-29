# In place of the hook of PyInstaller, which adds every QML plugin of Qt with its libraries, among them those for sound
# and 3D. The pages of Moodle-DL are widgets, and the built-in browser needs only the library itself.
from PyInstaller.utils.hooks.qt import add_qt6_dependencies

hiddenimports, binaries, datas = add_qt6_dependencies(__file__)
