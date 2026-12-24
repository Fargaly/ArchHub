"""Desktop release download state shared by the existing Studio and tray."""
import os
from pathlib import Path
import re
import tempfile
import threading
import time


# quiet_update's refusal for a release that is not strictly newer than the
# installed build. The decision court runs the real refusal through this match.
_NOT_NEWER = "The offered build is not newer than the installed build; no update staged."
# The build the owner last acknowledged. A different BUILD_ID at boot is an
# update, however it was installed, and the Studio confirms it once.
SEEN_BUILD = "last-seen-build"


APPLICATION_SETTINGS = "applicationSettings"  # settings/settings.json: the Workshop settings the user saved


def saved_application_settings(state_dir=None) -> dict:
    """The user's saved Workshop settings (settings/settings.json), each checked against its Settings spec.

    A value outside its spec, or an unreadable file, falls back to the catalogue default for that key.
    """
    import json
    from .settings_owner import _APPLICATION_SETTING_SPECS
    from .user_paths import state_directory
    try:
        root = Path(state_dir) if state_dir is not None else state_directory()
        saved = json.loads((root / "settings" / "settings.json").read_text(encoding="utf-8")).get(APPLICATION_SETTINGS)
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(saved, dict):
        return {}
    kept = {}
    for key, value in saved.items():
        editor, bounds = _APPLICATION_SETTING_SPECS.get(key, (None, None))
        if editor == "boolean" and type(value) is bool:
            kept[key] = value
        elif editor == "number" and type(value) is int and bounds["min"] <= value <= bounds["max"]:
            kept[key] = value
    return kept


def save_application_setting(key, value, state_dir=None) -> dict:
    """Store one Workshop setting in its one owner file; the Settings row and the node parameter both call this.

    Refuses a key without a Settings spec or a value outside it (nothing is stored). Returns all saved values.
    """
    from .nograph_server import JsonFile
    from .settings_owner import _APPLICATION_SETTING_SPECS
    from .user_paths import state_directory
    editor, bounds = _APPLICATION_SETTING_SPECS.get(key, (None, None))
    if not ((editor == "boolean" and type(value) is bool)
            or (editor == "number" and type(value) is int and bounds["min"] <= value <= bounds["max"])):
        raise ValueError("%s must be %s within its Settings bounds." % (key, editor or "a known Workshop setting"))
    root = Path(state_dir) if state_dir is not None else state_directory()
    owner = JsonFile(root / "settings" / "settings.json", {"settingsScope": "User"})
    current = owner.read()
    saved = current.get(APPLICATION_SETTINGS) if isinstance(current.get(APPLICATION_SETTINGS), dict) else {}
    owner.write({**current, APPLICATION_SETTINGS: {**saved, key: value}})
    return saved_application_settings(root)


def _settings_readable(state_dir=None) -> bool:
    """False when the settings file is there but cannot be read: his choice is unknown then, not absent."""
    import json
    from .user_paths import state_directory
    try:
        saved = (Path(state_dir) if state_dir is not None else state_directory()) / "settings" / "settings.json"
        return not saved.exists() or json.loads(saved.read_text(encoding="utf-8")) is not None
    except (OSError, ValueError):
        return False


def default_update_policy(state_dir=None):
    """The update policy: the user's saved Settings value for each key, else the catalogue default.

    Automatic installs need a readable choice: with a damaged settings file nothing installs unasked."""
    from .library_engines import LIBRARY_ITEM_ENGINES
    params = {**LIBRARY_ITEM_ENGINES["tool_workshop"]["params"], **saved_application_settings(state_dir)}
    return {"check_interval_minutes": int(params["update_check_interval_minutes"]),
            "idle_minutes": int(params["update_idle_minutes"]),
            "auto_apply_on_quit": bool(params["update_auto_apply_on_quit"]) and _settings_readable(state_dir),
            "channel": "preview" if params["update_preview_channel"] else "stable",
            "install_when_idle": bool(params["update_install_when_idle"])}


def canvas_job_running(owner) -> bool:
    """True while a canvas run or a Workshop job still holds the desktop."""
    if owner is None:
        return False
    if restart_block_reason(owner) or getattr(owner, "_unsaved_views", None):
        return True
    if getattr(owner, "_canvas_jobs", 0):
        return True
    triggers = getattr(owner, "triggers", None)
    return bool(getattr(triggers, "running", ()))


def restart_block_reason(owner):
    """Read the existing execution owners; never stop a job to make room."""
    reservations = getattr(owner, "_native_workshop_reservations", {}) or {}
    if getattr(owner, "_model_execution_active", False) or any(
            getattr(reservation, "_settled", None) is None for reservation in reservations.values()):
        return "A Workshop job is running; restart when it finishes."
    host = getattr(owner, "_existing_workshop_native_host", None)
    action = getattr(host, "_action", None)
    if action is not None and action.locked():
        return "A Workshop job is running; restart when it finishes."
    held = getattr(host, "_native", None)
    state = getattr(host, "_status", {}).get("state")
    if (isinstance(held, dict) and held.get("reservation") is not None
            and state not in ("settled", "published", "publication_uncertain", "native_cancelled", "native_stopped")):
        return "A Workshop job is running; restart when it finishes."
    lock = getattr(owner, "mutation_lock", None)
    if lock is not None:
        if not lock.acquire(blocking=False):
            return "Save unsaved work before restarting."
        lock.release()
    return None


class UpdateRestartRefused(ValueError):
    """Refused before any restart was requested: nothing happened."""


class StagedBuildChanged(UpdateRestartRefused):
    """The build on disk is not the one the founder confirmed; nothing installs."""

    def __init__(self, confirmed, staged):
        super().__init__("Build %s is staged now, not %s; nothing was installed." % (staged or "none", confirmed))
        self.confirmed, self.staged = confirmed, staged


def update_decision(result, installed_build):
    """Name what one finished check decided: newer, same, older or failed.

    quiet_update owns ordering and staging. Only a verified staged release is
    offered; the same or an older release is up to date, never available.
    """
    result = result if type(result) is dict else {}
    build = str(result.get("build_id") or "")
    installed = str(installed_build or "") or "unversioned build"
    reason = " ".join(str(result.get("reason") or "Update check finished.").split())[:512]
    status = result.get("status")
    if status in ("hotfixed", "hotfix_available"):
        return {"decision": "same", "state": "idle", "available_build": "",
                "detail": reason, "log": "check: " + reason}
    if result.get("staged") is True and status == "staged" and build:
        return {"decision": "newer", "state": "ready", "available_build": build,
            "detail": "Build %s is downloaded and verified. Restart to update." % build,
            "log": "check: newer release %s staged and ready (installed %s)" % (build, installed)}
    if result.get("staged") is True and status == "awaiting_boot" and build == installed:
        # quiet_update returns the held marker without reading any release.
        return {"decision": "same", "state": "idle", "available_build": "",
            "detail": "Up to date. Build %s was just installed." % installed,
            "log": "check: installed build %s is awaiting boot confirmation; nothing offered" % installed}
    if reason == "up to date":
        return {"decision": "same", "state": "idle", "available_build": "",
            "detail": "Up to date. Build %s is the latest release." % installed,
            "log": "check: up to date (installed %s is the latest release)" % installed}
    if status == "not_ready" and reason == _NOT_NEWER and build:
        return {"decision": "older", "state": "idle", "available_build": "",
            "detail": "Up to date. The latest release %s is not newer than the installed build %s." % (build, installed),
            "log": "check: latest release %s is not newer than installed %s; nothing offered" % (build, installed)}
    if status == "ignored":
        return {"decision": "ignored", "state": "idle", "available_build": "",
            "detail": reason, "log": "check: " + reason}
    return {"decision": "failed", "state": "failed", "available_build": "", "detail": reason,
        "log": "check: failed -- " + reason}


def _seen_build(state_dir):
    try:
        with (Path(state_dir) / "updates" / SEEN_BUILD).open(encoding="ascii") as stream:
            value = stream.read(258).strip()
    except (OSError, UnicodeError):
        return ""
    return value if re.fullmatch(r"[A-Za-z0-9._-]{1,256}", value) else ""


def _remembered_stage(state_dir):
    """Read a failed or ready marker without hashing the installer."""
    from .quiet_update import _read_stage_marker

    try:
        data = _read_stage_marker(Path(state_dir) / "updates")
    except FileNotFoundError:
        return {"staged": False, "build_id": "", "status": "none", "reason": "nothing staged"}
    except (OSError, ValueError) as error:
        return {"staged": False, "status": "failed",
                "reason": "Update marker could not be read (" + type(error).__name__ + ")."}
    phase = data.get("phase")
    if phase == "rolled_back":
        reason = " ".join(str(data.get("rollback_reason") or "").split())[:512]
        return {**{key: data[key] for key in ("build_id", "built_at") if key in data},
                "staged": False, "status": "rolled_back",
                "reason": "Previous build restored after a failed update; "
                          + (reason + "; " if reason else "") + "waiting for a newer release."}
    if phase == "staged":
        return {"staged": True, "status": "staged", "build_id": str(data.get("build_id") or ""),
                "prerelease": data.get("prerelease") is True}
    return None


def _current_stage(stage, app_dir, installed):
    """Keep failed attempts in history when a strictly later release is already installed."""
    if not stage or stage.get("status") != "rolled_back":
        return stage
    target = stage.get("build_id")
    if (not installed or target == installed or not isinstance(target, str)
            or not re.fullmatch(r"[A-Za-z0-9._-]{1,256}", target)):
        return stage
    from .quiet_update import _installed_build_time, _target_build_time

    try:
        installed_at = _installed_build_time(app_dir, installed)
        failed_at = _target_build_time(stage)
    except (OSError, ValueError):
        return stage
    if installed_at is not None and failed_at is not None and failed_at < installed_at:
        return {**stage, "staged": False, "status": "not_ready", "reason": _NOT_NEWER}
    return stage


def _record_seen_build(state_dir, build):
    from .quiet_update import _plain
    updates = Path(state_dir) / "updates"
    _plain(updates)
    updates.mkdir(parents=True, exist_ok=True)
    target = updates / SEEN_BUILD
    _plain(target)
    fd, name = tempfile.mkstemp(prefix=".seen-", suffix=".tmp", dir=updates)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="") as stream:
            stream.write(build)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


class ApplicationUpdate:
    def __init__(self, state_dir, app_dir, *, request_restart, initial_stage=None, report=None, on_ready=None,
                 first_boot=False, policy=None, restart_refusal=None):
        from .quiet_update import installed_build_id
        self.state_dir, self.app_dir = Path(state_dir), Path(app_dir)
        installed = installed_build_id(self.app_dir)
        if initial_stage is None:
            initial_stage = _remembered_stage(self.state_dir)
        initial_stage = _current_stage(initial_stage, self.app_dir, installed)
        self._request_restart = request_restart
        self._policy = policy or (lambda: default_update_policy(self.state_dir))
        self._restart_refusal = restart_refusal
        self._next_check = 0.0
        self.confirmed_build = None
        self._report, self._on_ready = report, on_ready
        self._lock = threading.RLock()
        self._worker = None
        self._state, self._detail = "idle", "Check for a new ArchHub release."
        self._available = ""
        self._restart_reason = ""
        self._prerelease = False
        self._hotfix_available = False
        self._closed = False
        self._stop = threading.Event()
        # The launcher already verified staging before opening the graph. Reuse
        # that observation; never hash an installer on a UI status poll.
        if initial_stage and initial_stage.get("status") in ("rolled_back", "failed"):
            self._state, self._detail = "failed", str(initial_stage.get("reason") or "Update failed.")
        elif initial_stage and initial_stage.get("staged") and initial_stage.get("status") == "staged":
            self._available = str(initial_stage.get("build_id") or "")
            self._state = "ready"
            self._detail = ("Build %s is downloaded and verified. Restart to update." % self._available
                            if self._available else "The downloaded update is ready to install.")
            self._prerelease = initial_stage.get("prerelease") is True
        self._updated = None
        seen = _seen_build(self.state_dir)
        if installed and seen != installed:
            if seen or not first_boot:
                # A release restart and a local install both land here.
                self._updated = (seen, installed)
            else:
                try:
                    _record_seen_build(self.state_dir, installed)
                except (OSError, ValueError):
                    pass

    def status(self):
        from .quiet_update import installed_build_id, hotfix_status
        with self._lock:
            hotfix = hotfix_status(self.state_dir, self.app_dir)
            return {"ok": True, "current_build": installed_build_id(self.app_dir) or "Unversioned build",
                **hotfix, "hotfix_available": self._hotfix_available,
                "state": self._state, "available_build": self._available or None,
                "detail": hotfix["hotfix_refusal"] or self._detail,
                "restart_refusal": self._restart_reason or None,
                "restart_supported": callable(self._request_restart) and not self._closed,
                "updated_from": (self._updated[0] or None) if self._updated else None,
                "updated_to": self._updated[1] if self._updated else None}

    def acknowledge(self):
        """Record the running build as seen; its update confirmation is not shown again."""
        with self._lock:
            if self._updated:
                try:
                    _record_seen_build(self.state_dir, self._updated[1])
                except (OSError, ValueError) as error:
                    raise ValueError("The update confirmation could not be saved (" + type(error).__name__
                        + "). Dismiss again to retry.") from None
                self._updated = None
            return self.status()

    def check(self, *, install_hotfix=False):
        with self._lock:
            if self._closed or self._state == "restarting":
                raise ValueError("The application is closing for an update")
            if self._worker is not None and self._worker.is_alive():
                return self.status()
            self._state, self._detail = "checking", "Checking and downloading the latest release."
            self._worker = threading.Thread(target=self._download, kwargs={"install_hotfix": install_hotfix},
                name="archhub-update-download", daemon=True)
            try:
                self._worker.start()
                return self.status()
            except Exception as error:
                self._worker = None
                self._state, self._detail = "failed", "Update check could not start (" + type(error).__name__ + "). Check again to retry."
                status = self.status()
        self._say("check: failed -- " + status["detail"])
        return status

    def check_if_due(self):
        """The existing maintenance loop calls this at boot and on each tick."""
        now = time.monotonic()
        with self._lock:
            # A staged build used to skip every later check, so a newer GitHub
            # release never replaced it. Restarting is the only state that waits.
            if self._closed or self._state == "restarting" or now < self._next_check:
                return self.status()
            policy = self._policy()
            if policy.get("auto_apply_on_quit") is False:
                return self.status()  # "Ask me first": only his own Check for updates looks or downloads
            interval = policy["check_interval_minutes"]
            if type(interval) is not int or not 1 <= interval <= 1440:
                raise ValueError("Update check interval must be 1 to 1440 minutes")
            self._next_check = now + interval * 60
        return self.check()

    def _auto_allowed(self):
        from .quiet_update import version_choice
        if version_choice(self.state_dir).get('manual_update_required'):
            return False
        policy = self._policy()
        if policy.get("auto_apply_on_quit") is not True or self._state != "ready" or self._prerelease:
            return False
        return not (callable(self._restart_refusal) and self._restart_refusal())

    def user_is_idle(self):
        """True after the catalogue idle parameter with no keyboard or mouse input."""
        import math
        minutes = self._policy().get("idle_minutes")
        if type(minutes) is not int or not 1 <= minutes <= 1440:
            return False
        try:
            from .baboom_native_companion import desktop_input_idle_seconds
            age = desktop_input_idle_seconds()
        except (ImportError, OSError, AttributeError, TypeError, ValueError):
            return False
        return math.isfinite(age) and age >= minutes * 60

    def install_if_safe(self, *, closing=False, canvas_running=False, user_idle=None):
        """Install the verified release with no dialog when the moment is safe.

        Safe means no canvas job is running, and either the user is idle or ArchHub
        is closing to the tray or quitting. The header Update button is a separate path.
        """
        if canvas_running:
            return False
        # Activity first: while he works no connector scan runs and nothing installs (the guard in _auto_allowed
        # scans processes, and its connector-only answer would shorten the update pulse).
        if not closing:
            if self._policy().get("install_when_idle") is False:  # Settings › Updates: Install when I quit
                return False
            if user_idle is None:
                user_idle = self.user_is_idle()
            if not user_idle:
                return False
        if not self._auto_allowed():
            return False
        try:
            self.reload()
        except (UpdateRestartRefused, ValueError):
            return False
        return True

    def note_failure(self, error):
        """Record a failed check or install. A ready release stays ready."""
        with self._lock:
            if self._state in ("ready", "restarting"):
                return self.status()
            self._state = "failed"
            self._detail = " ".join(str(error or "Update failed.").split())[:512]
            return self.status()

    def apply_on_quit(self):
        """A normal quit may arm the same verified release, never a pre-release, never interrupt work."""
        return self._auto_allowed()

    def refuse_restart(self, reason):
        with self._lock:
            self._state, self._detail = "ready", str(reason)
            self._restart_reason = str(reason)

    def _say(self, line):
        # One launcher line per finished check. A log sink never changes the decision.
        if callable(self._report):
            try:
                self._report(line)
            except Exception:
                pass

    def _download(self, *, install_hotfix=False):
        from .quiet_update import installed_build_id, note_check, stage_if_newer
        try:
            if os.name == "nt":
                import ctypes
                # Only the download thread is lowered; the desktop keeps its priority.
                ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), -1)
            channel = self._policy()["channel"]
            options = {} if channel == "stable" else {"channel": channel}
            if install_hotfix:
                options["install_hotfix"] = True
            result = stage_if_newer(self.state_dir, self.app_dir, cancellation_event=self._stop, **options)
        except Exception as error:
            result = {"staged": False, "build_id": "", "status": "unavailable",
                "reason": "Update download failed (" + type(error).__name__ + "). Check again to retry."}
        note_check(self.state_dir, self.app_dir, result)
        installed = installed_build_id(self.app_dir)
        decision = update_decision(_current_stage(result, self.app_dir, installed), installed)
        with self._lock:
            self._state, self._detail = decision["state"], decision["detail"]
            self._available = decision["available_build"]
            self._hotfix_available = result.get("status") == "hotfix_available"
            self._prerelease = result.get("prerelease") is True or result.get("status") == "ignored"
        self._say(decision["log"])
        if decision["state"] == "ready" and callable(self._on_ready):
            # The desktop page reads the ready status now; the Studio holds no update poll.
            try:
                self._on_ready()
            except Exception:
                pass

    def reload(self, expected_build=None):
        """Restart into the staged build.

        ``expected_build`` is the build the founder confirmed (BABOOM). The
        staged build is re-read from disk here, uncached, and a different one
        is refused: the confirm installs exactly what it named.
        """
        from .quiet_update import staged_update
        with self._lock:
            if self._closed or not callable(self._request_restart):
                raise UpdateRestartRefused("Update and reload requires the desktop application")
            if self._state == "restarting":
                if expected_build is not None and str(self._available) != str(expected_build):
                    raise StagedBuildChanged(str(expected_build), str(self._available))
                return self.status()
            if self._worker is not None and self._worker.is_alive():
                raise UpdateRestartRefused("Wait for the update download to finish")
            # The package decides first: with nothing newer to install, busy agents are not the answer.
            staged = staged_update(self.state_dir, self.app_dir)
            if staged.get("staged") and staged.get("status") == "confirmed":
                # The same-build decision is kept: a stale offer or refusal must not come back on the next status read.
                self._state, self._detail, self._available, self._restart_reason = "idle", "ArchHub is up to date.", "", ""
                return self.status()
            if not staged.get("staged") or staged.get("status") != "staged":
                self._state, self._detail = "failed", str(staged.get("reason") or "No verified update is ready.")
                raise UpdateRestartRefused(self._detail)
            if expected_build is not None and str(staged["build_id"]) != str(expected_build):
                raise StagedBuildChanged(str(expected_build), str(staged["build_id"]))
            # The live guard runs immediately before the real restart.
            refusal = self._restart_refusal() if callable(self._restart_refusal) else None
            if refusal:
                raise UpdateRestartRefused(str(refusal))
            self._available = str(staged["build_id"])
            self._restart_reason = ""
            # Carried to arm_update at close: the armed marker (which the next
            # boot verifies before installing) must name this build.
            self.confirmed_build = str(staged["build_id"])
            from .quiet_update import accept_version_update
            if not staged.get('deliberate_rollback') and staged.get('repair') is not True:
                accept_version_update(self.state_dir)
            try:
                self._request_restart()
            except Exception as error:
                self._state, self._detail = "failed", "Restart could not be requested (" + type(error).__name__ + "). The downloaded update is retained."
                raise ValueError(self._detail) from None
            self._state, self._detail = "restarting", "Saving your data and restarting into the update."
            return self.status()

    def repair(self):
        """Reinstall the build installed now (Home's Reinstall ArchHub): stage its verified installer, then the same
        restart and Setup handoff as an update (reload -> hand_off -> apply_staged). Never a newer build."""
        with self._lock:
            if self._closed or self._state == "restarting":
                raise ValueError("The application is closing for an update")
            if not callable(self._request_restart):
                raise UpdateRestartRefused("Reinstall requires the desktop application")
            if self._worker is not None and self._worker.is_alive():
                raise UpdateRestartRefused("Wait for the update download to finish")
            self._state, self._detail = "checking", "Verifying this build's installer to reinstall ArchHub."
            self._worker = threading.Thread(target=self._repair, name="archhub-reinstall", daemon=True)
            self._worker.start()
            return self.status()

    def go_back(self, build):
        from .quiet_update import append_update_log, stage_chosen_release
        with self._lock:
            if self._closed or self._worker is not None and self._worker.is_alive():
                raise UpdateRestartRefused('An update operation is in progress')
            self._state, self._detail = 'checking', 'Verifying the selected published version.'
            def download():
                try:
                    result = stage_chosen_release(self.state_dir, self.app_dir, build)
                    with self._lock:
                        self._state, self._available = 'ready', result['build_id']
                        self._detail = 'Selected app version verified; the updater stays current. Press Update when ready.'
                except Exception as error:
                    self.note_failure(error)
                finally:
                    self._worker = None
                if callable(self._on_ready):
                    try:
                        self._on_ready()
                    except Exception as error:  # the version stays ready; only the notice failed
                        append_update_log(self.state_dir, 'update: ready notice not shown (%s)' % error)
            self._worker = threading.Thread(target=download, name='archhub-selected-version', daemon=True)
            self._worker.start()
            return self.status()

    def undo_hotfix(self):
        from .quiet_update import hotfix_boot
        with self._lock:
            result = hotfix_boot(self.state_dir, self.app_dir, action='rollback')
            if not result.get('rolled_back'):
                raise ValueError('Nothing was undone: no fix is installed, or an update check is running. Try again.')
            self._detail = 'Hotfix undone. Studio: next window load; Python: next start. Running work is kept.'
            return self.status()

    def _repair(self):
        from .quiet_update import stage_repair
        try:
            result = stage_repair(self.state_dir, self.app_dir, cancellation_event=self._stop)
        except Exception as error:  # noqa: BLE001 - every failure is a visible reason, never a silent thread death
            result = {"staged": False, "reason": "Reinstall failed (" + type(error).__name__ + ")."}
        with self._lock:
            self._worker = None  # staging is over; reload refuses only a download still running
            if not (result.get("staged") and result.get("status") == "staged"):
                self._state = "failed"
                self._detail = " ".join(str(result.get("reason") or "Reinstall failed.").split())[:512]
                self._say("reinstall: refused -- " + self._detail)
                return
        self._say("reinstall: build %s verified (%s); restarting into Setup"
                  % (result["build_id"], "cached installer" if result.get("cached") else "downloaded installer"))
        try:
            self.reload(expected_build=result["build_id"])
        except (UpdateRestartRefused, ValueError) as error:
            with self._lock:
                self._state, self._detail = "failed", str(error)[:512]

    def close(self, *, timeout_seconds=6.0):
        """Stop staging and report whether the owned download actually ended.

        Socket/DNS calls may outlast this wait. The launcher must retain its
        recovery state and refuse a successful close while that worker lives.
        """
        with self._lock:
            self._closed = True
            self._stop.set()
            worker = self._worker
        # The worker takes _lock to publish its final result. Never join it
        # while holding that lock.
        if worker is not None:
            worker.join(timeout=timeout_seconds)
        return worker is None or not worker.is_alive()


def application_update_status(owner):
    from .quiet_update import release_status
    update = getattr(owner, "application_update", None)
    if update is None:
        return {"ok": True, "current_build": "Unversioned build", "state": "idle", "available_build": None,
            "detail": "Release updates are available in the installed desktop application.",
            "restart_supported": False, "updated_from": None, "updated_to": None, "release": release_status()}
    # The Studio's one update read also carries the release status owner's answer (quiet_update.release_status).
    return {**update.status(), "release": release_status(update.state_dir, update.app_dir)}


def application_update_action(owner, body):
    if body == {'action': 'undo_hotfix'}:
        update = getattr(owner, 'application_update', None)
        if update is None:
            raise ValueError('Hotfix undo requires the desktop lifecycle')
        return update.undo_hotfix()
    if body == {'action': 'versions'}:
        from .quiet_update import published_previous_versions
        update = getattr(owner, 'application_update', None)
        if update is None:
            raise ValueError('Published versions require the desktop lifecycle')
        return {'ok': True, 'versions': published_previous_versions(update.app_dir)}
    if type(body) is dict and set(body) == {'action', 'build_id'} and body['action'] == 'go_back':
        update = getattr(owner, 'application_update', None)
        if update is None:
            raise ValueError('Application updates require the installed desktop lifecycle')
        return update.go_back(body['build_id'])
    if type(body) is not dict or set(body) != {"action"} or body["action"] not in ("check", "reload", "acknowledge", "repair", "install_hotfix"):
        raise ValueError("Application update action is invalid")
    update = getattr(owner, "application_update", None)
    if update is None:
        raise ValueError("Application updates require the installed desktop lifecycle")
    if body["action"] == "acknowledge":
        return update.acknowledge()
    if body["action"] == "repair":  # Home's Reinstall ArchHub: his click through the session + CSRF route only
        return update.repair()
    if body["action"] == "install_hotfix":
        return update.check(install_hotfix=True)
    return update.check() if body["action"] == "check" else update.reload()
