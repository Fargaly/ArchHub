"""Disposable signing identity; never accesses the installed app or OS credential vault."""
import base64
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import zipfile

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from nodelang import hotfix_security as security


def test_anchor(ledger, value=security._UNSET):
    path = Path(str(ledger) + '.test-anchor')
    if value is security._UNSET:
        return path.read_text() if path.exists() else None
    path.write_text(value)
    return value


@pytest.fixture
def fixture_app(tmp_path):
    app, state = tmp_path / 'app', tmp_path / 'state'
    (app / 'nodelang').mkdir(parents=True)
    (state / 'updates').mkdir(parents=True)
    (app / 'BUILD_ID').write_text('fixture')
    (app / 'nodelang/example.py').write_bytes(b'old')
    return app, state


@pytest.fixture(autouse=True)
def signing_identity(monkeypatch, request):
    key = Ed25519PrivateKey.generate()
    monkeypatch.setattr(security, 'TRUSTED_KEYS', {'release': key.public_key().public_bytes_raw()})
    monkeypatch.setattr(security, '_anchor', test_anchor)
    if request.module.__name__.endswith('test_hotfix_channel'):
        original = request.module.package
        def signed(*args, **kwargs):
            path = original(*args, **kwargs)
            with zipfile.ZipFile(path) as archive:
                entries = {name: archive.read(name) for name in archive.namelist()}
            manifest = json.loads(entries['hotfix.json'])
            manifest.update(product='archhub', created_at=datetime.now(timezone.utc).isoformat(),
                            expires_at=(datetime.now(timezone.utc) + timedelta(days=1)).isoformat(), withdrawn=[])
            entries['hotfix.json'] = json.dumps(manifest).encode()
            entries['hotfix.sig'] = json.dumps({'key_id': 'release', 'signature': base64.b64encode(key.sign(entries['hotfix.json'])).decode()}).encode()
            with zipfile.ZipFile(path, 'w') as archive:
                for name, raw in entries.items():
                    archive.writestr(name, raw)
            return path
        monkeypatch.setattr(request.module, 'package', signed)
        run = subprocess.run
        def child_trust(args, *rest, **options):
            if isinstance(args, list) and '-c' in args and 'simulated' not in args and any('def die(' in str(a) for a in args):
                args = list(args)
                index = args.index('-c') + 1
                injection = "\nfrom nodelang import hotfix_security as security\nsecurity.TRUSTED_KEYS={'release':bytes.fromhex(%r)}\nfrom conftest import test_anchor\nsecurity._anchor=test_anchor\n" % key.public_key().public_bytes_raw().hex()
                injection = '\nimport sys\nsys.path.insert(0, %r)\n' % str(Path(__file__).parent) + injection
                args[index] = args[index].replace('from nodelang import quiet_update as qu', 'from nodelang import quiet_update as qu' + injection)
            return run(args, *rest, **options)
        monkeypatch.setattr(subprocess, 'run', child_trust)
    return key
