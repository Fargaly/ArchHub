"""Container entry (Dockerfile CMD): hand /data to the app user, drop root, run uvicorn.

The image has no setpriv or gosu, and the Fly volume's files were written by
root, so the process starts as root only long enough to chown /data, then
becomes the unprivileged `archhub` user before any request is served.
"""
from __future__ import annotations

import os

APP_USER = "archhub"
DATA = "/data"
UVICORN = ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000",
           "--workers", "1", "--access-log", "--log-level", "info"]


def main() -> None:
    if os.getuid() == 0:
        import pwd  # POSIX only; the image is Linux
        user = pwd.getpwnam(APP_USER)
        if os.path.isdir(DATA):
            os.chown(DATA, user.pw_uid, user.pw_gid)
            for root, dirs, files in os.walk(DATA):
                for name in dirs + files:
                    os.chown(os.path.join(root, name), user.pw_uid, user.pw_gid, follow_symlinks=False)
        os.setgroups([])
        os.setgid(user.pw_gid)
        os.setuid(user.pw_uid)
        if os.getuid() == 0 or os.geteuid() == 0:
            raise SystemExit("serve.py: could not drop root; refusing to serve")
        os.environ["HOME"] = DATA
    os.execvp(UVICORN[0], UVICORN)


if __name__ == "__main__":
    main()
