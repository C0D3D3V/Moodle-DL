"""The written list of content providers."""

import importlib
import inspect
import pkgutil

from moodle_dl.moodle import mods
from moodle_dl.moodle.mods.common import MoodleMod


def test_every_mod_of_the_package_is_in_the_list_in_the_order_of_the_modules():
    modules = [
        importlib.import_module(f'{mods.__name__}.{module.name}') for module in pkgutil.iter_modules(mods.__path__)
    ]

    mods_in_modules = [
        member
        for module in modules
        for _, member in inspect.getmembers(module, inspect.isclass)
        if issubclass(member, MoodleMod) and member is not MoodleMod and member.__module__ == module.__name__
    ]

    assert mods.ALL_MODS == mods_in_modules
