import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import pytest

PRODUCT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PRODUCT / '01.APP'))

@pytest.fixture
def owners(tmp_path):
    from nodelang import quiet_update, host_addin_retarget
    if not os.environ.get('UPDATER_BASE'):
        return quiet_update, host_addin_retarget
    modules = []
    for name in ('quiet_update', 'host_addin_retarget'):
        raw = subprocess.check_output(['git', 'show', 'ecc813555:11.ARCHHUB-APP/01.APP/nodelang/' + name + '.py'])
        path = tmp_path / (name + '.py')
        path.write_bytes(raw)
        spec = importlib.util.spec_from_file_location('baseline_' + name, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        modules.append(module)
    return tuple(modules)
