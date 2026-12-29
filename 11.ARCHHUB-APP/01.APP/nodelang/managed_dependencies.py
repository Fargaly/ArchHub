"""Managed npm dependencies from the existing model-router CLI catalogue.

No package state is stored here: npm and the executable on disk are the owners.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor

from .model_router import SUBSCRIPTION_CLIS, find_assistant

# Publisher-owned package IDs; never interpolate a UI package name into a command.
PACKAGES = {'claude-code': '@anthropic-ai/claude-code', 'codex': '@openai/codex',
            'gemini-cli': '@google/gemini-cli', 'opencode': 'opencode-ai'}


def _processes():
    """Command line and memory of the programs an npm agent tool runs as: Node, or the tool's own executable.
    Reading the command line of every program on the PC held the whole app for 8 to 20 seconds."""
    import psutil
    names = {'node', *(executable.casefold() for _id, _name, executable in SUBSCRIPTION_CLIS)}
    found = []
    for process in psutil.process_iter(['name']):
        if (process.info['name'] or '').casefold().removesuffix('.exe') in names:
            try:
                found.append((process.cmdline(), process.memory_info()))
            except psutil.Error:  # it closed, or Windows keeps it private
                continue
    return found


class ManagedDependencies:
    def __init__(self, *, run=None, find=None, timeout_seconds=180):
        self.run = run or self._run
        self.timeout_seconds = timeout_seconds
        self.find = find or find_assistant

    def _run(self, args):
        npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
        if not npm:
            raise ValueError('Install Node.js with npm, reopen ArchHub and check dependencies again.')
        try:
            result = subprocess.run([npm, *args], capture_output=True, text=True,
                                    encoding='utf-8', errors='replace', timeout=self.timeout_seconds,
                                    creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) if os.name == 'nt' else 0)
        except (OSError, subprocess.TimeoutExpired):
            raise ValueError('The package manager could not confirm completion. Check the dependency inventory before retrying.') from None
        if result.returncode:
            raise ValueError('npm refused the operation. Open dependency logs, resolve the reported package error and retry: ' + result.stderr[-1500:])
        return result.stdout

    def _inventory(self):
        """npm's global root and what npm installed there. A profile where npm never installed a global package has
        no global folder yet; `npm ls --global` refuses that with ENOENT, but it simply means nothing is installed."""
        root = Path(self.run(['root', '--global']).strip())
        if not root.is_absolute():
            raise ValueError('npm returned an invalid installation root. Repair Node.js and check again.')
        if not root.is_dir():
            return root, {}
        return root, json.loads(self.run(['ls', '--global', '--depth=0', '--json'])).get('dependencies', {})

    def check(self):
        # The npm calls are independent network/disk reads: run together, one check is the slowest call, not their sum.
        packages = [PACKAGES[id] for id, _name, _exe in SUBSCRIPTION_CLIS if id in PACKAGES]
        with ThreadPoolExecutor(len(packages) + 1) as pool:
            inventory = pool.submit(self._inventory)
            views = {package: pool.submit(self.run, ['view', package, 'version', '--json']) for package in packages}
            running = pool.submit(_processes)
            root, installed = inventory.result()
            latest_versions = {package: json.loads(view.result()) for package, view in views.items()}
            try:
                processes = running.result()
            except (ImportError, OSError):
                processes = None
        rows = []
        for id, name, executable in SUBSCRIPTION_CLIS:
            if id not in PACKAGES:
                continue
            package = PACKAGES[id]
            held = installed.get(package, {})
            path = root / package
            disk = sum(p.stat().st_size for p in path.rglob('*') if p.is_file() and not p.is_symlink()) if path.is_dir() else 0
            latest = latest_versions[package]
            found = self.find(executable)
            version = held.get('version')
            # A tool its own installer put on PATH is Ready (npm does not own it); npm holding a package whose
            # executable is gone is the one case Repair can fix.
            state = ('Needs repair' if version else 'Not installed') if not found else 'Ready' if not version or version == latest else 'Update ready'
            ram = None if processes is None else sum(m.rss for cmd, m in processes if m and any(package.casefold() in arg.replace('\\', '/').casefold() for arg in cmd)) / 1048576
            rows.append({'id': id, 'name': name, 'group': 'Agents', 'version': version or ('External installation' if found else ''),
                         'availableVersion': latest, 'diskMb': round(disk / 1048576, 1), 'ramMb': ram,
                         'state': state, 'description': package, 'usedBy': ['BABOOM'],
                         'integrity': 'npm inventory and executable discovery',
                         'logs': [package + ': ' + state, 'Executable found' if found else 'Executable absent from discovery']})
        return rows

    def manage(self, id, action):
        if id not in PACKAGES or action not in ('Check', 'Install', 'Update', 'Repair', 'Remove'):
            raise ValueError('Choose a listed dependency and a supported operation.')
        if action != 'Check':
            # Only npm-owned installations can be changed here; never remove vendor/native installs.
            _root, inventory = self._inventory()
            if action in ('Remove', 'Repair', 'Update') and PACKAGES[id] not in inventory:
                raise ValueError('This tool is managed by its native installer. Use that installer, then Check again.')
            command = ['uninstall' if action == 'Remove' else 'install', '--global', PACKAGES[id] + ('' if action == 'Remove' else '@latest')]
            if action == 'Repair':
                command.append('--force')
            self.run(command)
        rows = self.check()
        row = next(r for r in rows if r['id'] == id)
        if action == 'Remove' and row['state'] != 'Not installed':
            raise ValueError('Another installation remains on PATH. Review dependency logs before removing it.')
        if action in ('Install', 'Update', 'Repair') and row['state'] != 'Ready':
            raise ValueError('Installation has not passed readback. Check dependency logs and retry Check.')
        return {'dependencies': rows, 'message': row['name'] + ': ' + row['state']}
