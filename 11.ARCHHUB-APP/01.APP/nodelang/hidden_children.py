"""Every child process starts hidden by default when this process has no console.

Founder (rule 33): "أنا مش عاوز ... اي حاجة تعمل بوب اب او فلاش على الشاشة بدون داعي"
(I don't want anything making a pop-up or flash on screen without reason).

A console program started from a process WITHOUT a console (pythonw: the app, a Bun-started
hook) allocates a new, visible console: Python's own `platform` runs `cmd /c ver` that way.
`install()` makes every Popen start (run, call, check_output, os.popen, asyncio, platform all use it)
add CREATE_NO_WINDOW in such a process. A caller that wants the window passes CREATE_NEW_CONSOLE,
which is the one user-visible marker and is never touched.

In a process that HAS a console (python.exe under a shell or a vendor's hidden conhost) install()
does nothing: there a child shares that console, which shows no new window, and adding the flag
would cut a child off from the console output a parent may read (impact rule 38).
"""
from __future__ import annotations

import os
import subprocess

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
DETACHED_PROCESS = 0x00000008
_INSTALLED = []


def has_console() -> bool:
    if os.name != "nt":
        return True
    import ctypes
    return bool(ctypes.windll.kernel32.GetConsoleWindow()) or bool(ctypes.windll.kernel32.GetConsoleCP())


def hidden_flags(flags: int) -> int:
    """CREATE_NO_WINDOW added unless the caller asked for a console window of its own.
    DETACHED_PROCESS becomes CREATE_NO_WINDOW: a detached child has no console at all, so ITS
    console children would each open a visible one; a hidden console is inherited instead."""
    flags = int(flags or 0)
    if flags & CREATE_NEW_CONSOLE:
        return flags
    return (flags & ~DETACHED_PROCESS) | CREATE_NO_WINDOW


def install(*, force: bool = False) -> bool:
    """Patch once; returns True when the hidden default is active in this process."""
    if os.name != "nt" or (not force and has_console()):
        return False
    if _INSTALLED:
        return True
    original = subprocess.Popen.__init__

    def __init__(self, args, *rest, **kwargs):
        if len(rest) < 13:  # creationflags is keyword-only in practice (14th positional)
            kwargs["creationflags"] = hidden_flags(kwargs.get("creationflags", 0))
        original(self, args, *rest, **kwargs)

    __init__.__wrapped__ = original
    subprocess.Popen.__init__ = __init__
    # os.system runs cmd.exe through the C runtime, outside Popen: route it through the hidden Popen.
    os.system = lambda command: subprocess.call(command, shell=True, creationflags=CREATE_NO_WINDOW)
    _INSTALLED.append(original)
    return True
