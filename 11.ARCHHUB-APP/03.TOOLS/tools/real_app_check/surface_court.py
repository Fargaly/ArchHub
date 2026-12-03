"""Surface court: archhub.io, its docs and the Cockpit load clean and tell the same release as the app.

    python -B 03.TOOLS/tools/real_app_check/surface_court.py [--site <url>] [--cloud <url>] [--out <json>]

Two stages, both deterministic:
1. Load: each page opens in headless Chrome (the installed Chrome channel); a page that answers >= 400, throws a page
   error or logs a console error fails. The Cockpit admin page must send a visitor to its sign-in page (or refuse with
   401/403), never show admin data.
2. Agree: 12.WEBSITE/release_surfaces.py check (changelog, website download, website changelog, website docs,
   in-app docs, Notion, Cockpit version) against the GitHub Latest release; any disagreeing or unreadable surface fails.

Exit 1 on any FAIL.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
PAGES = ['/', '/download/', '/changelog/', '/docs/getting-started/']
GATED = ['/founder']   # the Cockpit admin page: a visitor is refused, the page itself must be up


def load(site: str, cloud: str) -> list[dict]:
    from playwright.sync_api import sync_playwright
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(channel='chrome', headless=True)
        try:
            for url, gated in [(site + path, False) for path in PAGES] + [(cloud + path, True) for path in GATED]:
                page, errors = browser.new_page(), []
                page.on('pageerror', lambda e, errors=errors: errors.append('pageerror: ' + str(e)[:200]))
                page.on('console', lambda m, errors=errors: m.type == 'error' and not gated and errors.append('console: ' + m.text[:200]))
                try:
                    status = page.goto(url, wait_until='load').status
                except Exception as exc:  # unreachable is a failure, never a skip
                    status, errors = 0, errors + ['load: ' + str(exc)[:200]]
                if gated and status not in (401, 403) and '/login' not in page.url:
                    errors.append('admin page open to a visitor: ' + page.url)
                ok = (status in (200, 401, 403) if gated else 200 <= status < 400) and not errors
                rows.append({'url': url, 'status': status, 'errors': errors, 'pass': ok})
                page.close()
        finally:
            browser.close()
    return rows


def agree() -> list[dict]:
    sys.path.insert(0, str(REPO / '12.WEBSITE'))
    import release_surfaces
    return [{'surface': s, 'pass': ok, 'detail': d} for s, ok, d in release_surfaces.check(release_surfaces.released())]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--site', help='default: release_surfaces.SITE')
    parser.add_argument('--cloud', help='default: release_surfaces.CLOUD')
    parser.add_argument('--out', type=Path)
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding='utf-8')
    sys.path.insert(0, str(REPO / '12.WEBSITE'))
    import release_surfaces
    site, cloud = args.site or release_surfaces.SITE, args.cloud or release_surfaces.CLOUD
    result = {'load': load(site.rstrip('/'), cloud.rstrip('/')), 'agree': agree()}
    result['pass'] = all(r['pass'] for r in result['load'] + result['agree'])
    if args.out:
        args.out.write_text(json.dumps(result, indent=1), encoding='utf-8')
    for r in result['load']:
        print('%s load %s -> %s %s' % ('PASS' if r['pass'] else 'FAIL', r['url'], r['status'], '; '.join(r['errors'])))
    for r in result['agree']:
        print('%s agree %s: %s' % ('PASS' if r['pass'] else 'FAIL', r['surface'], r['detail']))
    print('SURFACE COURT %s: %d pages loaded, %d surfaces compared' % ('PASS' if result['pass'] else 'FAIL', len(result['load']), len(result['agree'])))
    return 0 if result['pass'] else 1


if __name__ == '__main__':
    sys.exit(main())
