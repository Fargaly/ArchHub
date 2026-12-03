"""Surface court: one stale surface or one page error fails the gate stage."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / '03.TOOLS' / 'tools' / 'real_app_check'))
import surface_court  # noqa: E402


def test_stale_surface_or_page_error_fails(monkeypatch):
    clean = [{'url': 'https://archhub.io/', 'status': 200, 'errors': [], 'pass': True}]
    agreed = [{'surface': 'cockpit', 'pass': True, 'detail': 'live 1'}]
    monkeypatch.setattr(surface_court, 'load', lambda site, cloud: clean)
    monkeypatch.setattr(surface_court, 'agree', lambda: agreed)
    assert surface_court.main([]) == 0
    monkeypatch.setattr(surface_court, 'agree', lambda: agreed + [{'surface': 'notion', 'pass': False, 'detail': 'current build old'}])
    assert surface_court.main([]) == 1
    monkeypatch.setattr(surface_court, 'agree', lambda: agreed)
    monkeypatch.setattr(surface_court, 'load', lambda site, cloud: clean + [{'url': 'https://archhub.io/docs/', 'status': 200, 'errors': ['pageerror: x'], 'pass': False}])
    assert surface_court.main([]) == 1
