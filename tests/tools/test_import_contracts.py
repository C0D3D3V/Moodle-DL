"""The layers name every module (exhaustive = true). The other list of the core must not forget one of them."""

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[2] / 'pyproject.toml'


def test_every_module_below_the_front_ends_is_kept_free_of_qt_and_prompts():
    contracts = tomllib.loads(PYPROJECT.read_text(encoding='utf-8'))['tool']['importlinter']['contracts']
    [layers] = [contract['layers'] for contract in contracts if contract['type'] == 'layers']
    [checked] = [
        contract['source_modules'] for contract in contracts if 'readchar' in contract.get('forbidden_modules', ())
    ]

    core, below_the_core = layers[layers.index('core') :]
    modules = [core, *(module.strip() for module in below_the_core.split(':'))]

    assert sorted(checked) == sorted(f'moodle_dl.{module}' for module in modules)
