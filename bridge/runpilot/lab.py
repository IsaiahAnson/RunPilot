r"""The lab: the cloud template, run folders, the one-launch lock and retention.

The lab sits outside AppData (default %USERPROFILE%\RoR2TestLab), so the game sees exactly what RunPilot
writes. Every write and delete here passes config.assert_writable first; his game config and Steam cloud
files are only read.

- init() makes the lab folders and the cloud template: his main profile XML renamed "RunPilot Test" under
  a new GUID, and a config.cfg that pins the test settings. His GUID never reaches a lab file.
- new_run() makes runs\<id>\ with an owner-only ACL and a fresh copy of the template, then runs retention.
- Lock is the one-launch lock: an exclusive file naming its holder by pid and creation time.
- retention() keeps the newest runs and every run holding a keep file, and drops the frames of old runs.
"""

import contextlib
import hashlib
import json
import os
import re
import stat
import time
import uuid
import warnings
from datetime import datetime, timedelta
from pathlib import Path

from . import config, jsonio, procs
from .fsutil import READONLY as _READONLY, REPARSE as _REPARSE, RETRY_S as _RETRY_S
from .fsutil import RETRY_STEP_S as _RETRY_STEP_S, plain_dir as _plain_dir, plain_file as _plain_file
from .fsutil import retrying as _retrying, strictly_under as _strictly_under, unlink as _unlink

TEST_PROFILE_NAME = "RunPilot Test"
MAX_RUNS = 20
FRAMES_DAYS = 7
LOCK_WRITE_GRACE_S = 10.0
RECLAIM_WAIT_S = 2.0       # how long a launch waits while another reclaims a stale lock
RECLAIM_STALE_S = 10.0     # a reclaim guard this old was left by a launch that died mid-reclaim
PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
LABEL_RE = re.compile(r"[a-z0-9-]{0,24}")
RUN_ID_RE = re.compile(r"\d{8}-\d{6}-[a-z0-9][a-z0-9-]{0,57}")
# Each runs through the game's console filter at load, so each name must be in ConsoleRules.VanillaAllow.
TEMPLATE_LINES = ("user_profile_main %s;", "intro_skip 1;", "splash_skip 1;", "volume_master 0;",
                  "audio_focused_only 1;", "fps_max 60;", "window_mode Window;", "resolution 1280x720x60;")

_MAIN_LINE = re.compile(rb'(?im)^[ \t]*user_profile_main[ \t]+"?([^";\r\n]*?)"?[ \t]*;')
_PROFILE_FILE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,63}")
_NAME_ELEMENT = re.compile(rb"<name>[^<]*</name>")
_TEST_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_BOM = b"\xef\xbb\xbf"


class LabError(Exception):
    """The lab can't do what was asked; the message says why in one sentence."""


class LabLocked(LabError):
    """A live process holds the lab lock."""

    def __init__(self, run_id):
        super().__init__("the lab is locked by run %s" % run_id)
        self.run_id = run_id


class LabWarning(UserWarning):
    """Something the lab worked around: a stale lock it reclaimed, a run retention left alone."""


class _Refused(Exception):
    pass


# ---- the template ------------------------------------------------------------------------------------

def init(paths, refresh=False):
    """Makes the lab folders and, for cloud-redirect games, the cloud template. Returns the lab record plus `built`.

    With refresh, the template is built again from current files and keeps its test GUID. Nothing is
    written unless every source checks out, so a failed refresh leaves the old template as it was.
    """
    root = paths.lab_root
    spec = paths.spec
    if spec.safety.save_mode != "cloud-redirect":
        for folder in (root / "profiles", root / "runs", root / "results", root / "golden"):
            _mkdir(paths, folder)
        meta_path = root / "lab.json"
        current = None
        try:
            current = jsonio.read(meta_path)
        except ValueError:
            current = None
        if isinstance(current, dict) and current.get("game") == spec.id and not refresh:
            return dict(current, built=False)
        record = {"game": spec.id, "saveMode": spec.safety.save_mode, "created": _now_iso()}
        config.assert_writable(paths, meta_path)
        jsonio.write_atomic(meta_path, record)
        return dict(record, built=True)
    tdir = root / "cloud-template"
    ups = tdir / "UserProfiles"
    for folder in (root / "profiles", root / "runs", root / "results", root / "golden", ups):
        _mkdir(paths, folder)
    current = _read_template(tdir)
    if current is not None and not refresh:
        return dict(current, built=False)
    test_guid = current["testGuid"] if current is not None else str(uuid.uuid4())
    xml, cfg, source_sha = _build(paths, test_guid)
    _write_new(paths, ups / (test_guid + ".xml"), xml)
    _write_new(paths, ups / "config.cfg", cfg)
    _drop_strays(paths, ups, {test_guid + ".xml", "config.cfg"})
    record = {"testGuid": test_guid, "sourceSha256": source_sha, "created": _now_iso()}
    config.assert_writable(paths, tdir / "template.json")
    jsonio.write_atomic(tdir / "template.json", record)
    return dict(record, built=True)


def _read_template(tdir):
    """template.json's record when it and both template files are sound, else None."""
    try:
        record = jsonio.read(tdir / "template.json")
    except ValueError:
        return None
    if not isinstance(record, dict) or set(record) != {"testGuid", "sourceSha256", "created"}:
        return None
    guid, sha, created = record["testGuid"], record["sourceSha256"], record["created"]
    if not (isinstance(guid, str) and _TEST_GUID.fullmatch(guid) and isinstance(sha, str)
            and _SHA256.fullmatch(sha) and isinstance(created, str)):
        return None
    for name in (guid + ".xml", "config.cfg"):
        if not _plain_file(tdir / "UserProfiles" / name):
            return None
    return {"testGuid": guid, "sourceSha256": sha, "created": created}


def _build(paths, test_guid):
    """The template's XML and config.cfg bytes, and the SHA-256 of his profile XML. Only reads."""
    try:
        game_cfg = (paths.game_config_dir / "config.cfg").read_bytes()
    except FileNotFoundError:
        raise LabError("the game has no Config\\config.cfg yet; start Risk of Rain 2 once") from None
    found = _MAIN_LINE.findall(game_cfg)
    if not found:
        raise LabError("the game's config.cfg names no main profile (user_profile_main)")
    main = found[-1].decode("ascii", "replace")          # the console runs every line; the last one wins
    if not _PROFILE_FILE.fullmatch(main):
        raise LabError("the game's main profile name isn't a plain file name")
    folder = paths.remote_dir / "UserProfiles"
    try:
        source = (folder / (main + ".xml")).read_bytes()
    except FileNotFoundError:
        raise LabError("the main profile's XML isn't in the Steam cloud folder") from None
    renamed = b"<name>" + TEST_PROFILE_NAME.encode("ascii") + b"</name>"
    xml, count = _NAME_ELEMENT.subn(renamed, source, count=1)
    if count != 1:
        raise LabError("the main profile's XML has no <name> element")
    try:
        cloud = (folder / "config.cfg").read_bytes()
    except FileNotFoundError:
        cloud = b""
    cfg = _template_cfg(cloud, test_guid)
    needle = main.lower().encode("ascii")
    if len(needle) >= 8 and (needle in xml.lower() or needle in cfg.lower()):
        raise LabError("the main profile's GUID shows up inside its files, and it must not reach the lab")
    return xml, cfg, hashlib.sha256(source).hexdigest()


def _template_cfg(cloud, test_guid):
    """His cloud config.cfg without its user_profile_main lines, then the 8 template lines."""
    if cloud.startswith(_BOM):
        cloud = cloud[len(_BOM):]
    nl = b"\r\n" if b"\r\n" in cloud else b"\n"
    kept = [line for line in cloud.splitlines(keepends=True)
            if not line.lstrip().lower().startswith(b"user_profile_main")]
    body = b"".join(kept)
    if body and not body.endswith((b"\r", b"\n")):
        body += nl
    lines = [TEMPLATE_LINES[0] % test_guid] + list(TEMPLATE_LINES[1:])
    return body + nl.join(line.encode("ascii") for line in lines) + nl


def _drop_strays(paths, folder, keep):
    """Removes the template's files other than keep: an earlier build's XML or a crashed write."""
    for entry in os.scandir(folder):
        if entry.name in keep:
            continue
        path = Path(entry.path)
        if not _plain_file(path):
            _warn("left something in the cloud template alone: it isn't a plain file")
            continue
        config.assert_writable(paths, path)
        _unlink(path)


# ---- runs --------------------------------------------------------------------------------------------

def new_run(paths, profile, label="", *, now=None):
    r"""Makes runs\<YYYYMMDD-HHMMSS-profile[-label]>\ with an owner-only ACL, a fresh cloud\UserProfiles
    copy of the template, persist\ and frames\, then runs retention. `now` fixes the clock for tests."""
    if not isinstance(profile, str) or not PROFILE_RE.fullmatch(profile):
        raise LabError("a profile name is 1 to 32 lowercase letters, digits and dashes, "
                       "starting with a letter or digit")
    if not isinstance(label, str) or not LABEL_RE.fullmatch(label):
        raise LabError("a run label is up to 24 lowercase letters, digits and dashes")
    cloud_mode = paths.spec.safety.save_mode == "cloud-redirect"
    tdir = paths.lab_root / "cloud-template"
    template = _read_template(tdir) if cloud_mode else None
    if cloud_mode and template is None:
        raise LabError("the lab has no cloud template yet; run rp lab init")
    runs = paths.lab_root / "runs"
    _mkdir(paths, runs)
    run_dir = _make_run_dir(paths, runs, profile, label, now)
    try:
        _owner_only(run_dir)
    except BaseException:
        with contextlib.suppress(OSError):
            os.rmdir(run_dir)
        raise
    if cloud_mode:
        ups = run_dir / "cloud" / "UserProfiles"     # SubFileSystem throws on a missing folder
        _mkdir(paths, ups)
        for name in (template["testGuid"] + ".xml", "config.cfg"):
            _write_new(paths, ups / name, (tdir / "UserProfiles" / name).read_bytes())
    else:
        _mkdir(paths, run_dir / "cloud")
    _mkdir(paths, run_dir / "persist")
    _mkdir(paths, run_dir / "frames")
    retention(paths, now=now, spare=(run_dir.name,))   # a clock set back could make it look old
    return run_dir


def _make_run_dir(paths, runs, profile, label, now):
    """A new run folder. Two runs in one second: the second waits for the next second, so the id format holds."""
    run_id = ""
    for _ in range(3):
        when = now if now is not None else datetime.now()
        run_id = when.strftime("%Y%m%d-%H%M%S") + "-" + profile + ("-" + label if label else "")
        run_dir = runs / run_id
        config.assert_writable(paths, run_dir)
        try:
            os.mkdir(run_dir)
            return run_dir
        except FileExistsError:
            if now is not None:
                break
            time.sleep(1.0 - time.time() % 1.0 + 0.01)
    raise LabError("run %s already exists" % run_id)


def _owner_only(folder):
    """Replaces the folder's access list with a protected one granting full control to this user alone."""
    try:
        procs.set_owner_only_acl(folder)
    except procs.ProcError as exc:
        raise LabError("couldn't make the run folder owner-only (%s)" % exc) from None


# ---- retention ---------------------------------------------------------------------------------------

def retention(paths, max_runs=MAX_RUNS, *, now=None, spare=()):
    """Keeps the newest max_runs run folders and every run holding a keep file; removes the other runs, and
    the frames of unkept runs older than 7 days. Age comes from the time in the run id.

    Never touched: the run the lab lock names (its game may still write there), the runs in spare, and
    names that aren't run ids. A run that is a link, or holds a link, a junction or a file with a second
    hard link, is refused whole: nothing of it is deleted. A run Windows won't let go of (a file held open)
    is left as far as it got, for the next pass. Both give a LabWarning, and neither stops the others.
    Returns {"removed", "framesRemoved", "refused", "failed"}, each a list of run ids.
    """
    if not _whole(max_runs) or max_runs < 0:
        raise ValueError("max_runs is a whole number, 0 or more")
    now = now if now is not None else datetime.now()
    report = {"removed": [], "framesRemoved": [], "refused": [], "failed": []}
    runs = paths.lab_root / "runs"
    try:
        names = [entry.name for entry in os.scandir(runs)]
    except FileNotFoundError:
        return report
    spared = set(spare) | _locked_run(paths)
    dated = []
    for name in names:
        when = _run_time(name)
        if when is not None:
            dated.append((when, name))
    dated.sort(reverse=True)
    real_runs = os.path.realpath(runs)
    for i, (when, name) in enumerate(dated):
        excess = i >= max_runs
        if name in spared or (not excess and now - when <= timedelta(days=FRAMES_DAYS)):
            continue
        run = runs / name
        try:
            if not _plain_dir(run):
                raise _Refused("it isn't a plain folder")
            if os.path.lexists(run / "keep"):
                continue
            if excess:
                _delete_tree(paths, run, real_runs)
                report["removed"].append(name)
            elif os.path.lexists(run / "frames"):
                _delete_tree(paths, run / "frames", real_runs)
                report["framesRemoved"].append(name)
        except _Refused as why:
            report["refused"].append(name)
            _warn("retention left run %s alone: %s" % (name, why))
        except OSError as exc:
            report["failed"].append(name)
            _warn("retention couldn't finish run %s: %s" % (name, exc.strerror or type(exc).__name__))
    return report


def _locked_run(paths):
    """{the run id the lab lock names}, or an empty set when there's no readable lock."""
    try:
        record = _parse_lock(_read_raw(paths.lab_root / "lock") or b"")
    except LabError:
        return set()
    return {record["runId"]} if record else set()


def _run_time(name):
    if not RUN_ID_RE.fullmatch(name):
        return None
    try:
        return datetime.strptime(name[:15], "%Y%m%d-%H%M%S")
    except ValueError:
        return None


def _delete_tree(paths, target, real_runs):
    """Deletes target and everything in it, after checking all of it first: it must resolve inside runs
    and hold no link, junction or file with a second hard link. Nothing is deleted unless all of it passes."""
    if not _plain_dir(target):
        raise _Refused("its %s isn't a plain folder" % target.name)
    if not _strictly_under(os.path.realpath(target), real_runs):
        raise _Refused("it resolves outside runs")
    config.assert_writable(paths, target)
    files, folders = [], []
    _collect(target, files, folders)
    for path, readonly in files:
        if readonly:
            os.chmod(path, stat.S_IWRITE)
        _unlink(path)
    for path in folders:
        _retrying(os.rmdir, path)
    _retrying(os.rmdir, target)


def _collect(folder, files, folders):
    for entry in os.scandir(folder):
        st = os.lstat(entry.path)         # DirEntry.stat() leaves st_nlink at 0 on Windows
        if st.st_file_attributes & _REPARSE:
            raise _Refused("it holds a link or junction")
        if stat.S_ISDIR(st.st_mode):
            _collect(entry.path, files, folders)
            folders.append(entry.path)
        elif st.st_nlink > 1:
            raise _Refused("it holds a file with more than one hard link")
        else:
            files.append((entry.path, bool(st.st_file_attributes & _READONLY)))


# ---- the lock ----------------------------------------------------------------------------------------

class Lock:
    r"""The one-launch lock, lab\lock: an exclusive file holding {pid, pidCreated, runId, created}.

    `with Lock(paths, run_id) as lock:` takes it (LabLocked when a live process holds it) and releases it
    on the way out, unless lock.handover() gave it to another process (the watcher), which takes it with
    Lock.adopt() and releases it when the run ends. A lock is stale only when no running process has its
    pid with its creation time; a stale lock is reclaimed with a LabWarning.
    """

    def __init__(self, paths, run_id):
        if not isinstance(paths, config.Paths):
            raise TypeError("Lock needs this PC's config.Paths")
        if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
            raise LabError("not a run id")
        self.paths = paths
        self.run_id = run_id
        self.path = paths.lab_root / "lock"
        self.warning = None
        self._owner = None          # (pid, created) of this process while this object holds the lock

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()
        return False

    def acquire(self):
        if self._owner is not None:
            return self
        config.assert_writable(self.paths, self.path)
        me = _own_identity()
        for _ in range(5):
            record = {"pid": me[0], "pidCreated": me[1], "runId": self.run_id, "created": _now_iso()}
            try:
                _create_exclusive(self.path, record)
            except FileExistsError:
                self._clear_stale()
                continue
            self._owner = me
            return self
        raise LabError("couldn't take the lab lock; it keeps changing hands")

    def _clear_stale(self):
        raw = _read_raw(self.path)
        if raw is None:
            return
        record = _parse_lock(raw)
        if record is None:
            if _age_s(self.path) < LOCK_WRITE_GRACE_S:
                raise LabError("the lab lock is being written; try again in a moment")
            why = "it couldn't be read"
        elif _alive(record):
            raise LabLocked(record["runId"])
        else:
            why = "run %s's process %d is gone" % (record["runId"], record["pid"])
        with _reclaim_guard(self.paths, self.path):
            if _read_raw(self.path) != raw:
                return                # it changed while we looked (another launch reclaimed it): look again
            _unlink(self.path)
        self.warning = "reclaimed a stale lab lock: " + why
        _warn(self.warning)

    def handover(self, pid, pid_created):
        """Rewrites the lock for another running process (the watcher); this object no longer holds it."""
        if not _whole(pid) or not 0 < pid <= 0xFFFFFFFF or not _whole(pid_created) or pid_created <= 0:
            raise ValueError("handover needs a process id and that process's creation time")
        owner = self._owner
        if owner is None:
            raise LabError("this process doesn't hold the lab lock")
        if not _alive({"pid": pid, "pidCreated": pid_created}):
            raise LabError("can't hand the lab lock to process %d: no running process has that id "
                           "and creation time" % pid)
        record = self._held_record(owner)
        record.update(pid=pid, pidCreated=pid_created)
        jsonio.write_atomic(self.path, record)
        self._owner = None
        return record

    def release(self):
        """Deletes the lock if it still names this holder. True when it did."""
        owner = self._owner
        if owner is None:
            return False
        try:
            self._held_record(owner)
        except LabError:
            _warn("the lab lock changed hands; left it alone")
            return False
        self._owner = None
        _unlink(self.path)
        return True

    def _held_record(self, owner):
        record = _parse_lock(_read_raw(self.path) or b"")
        if record is None or (record["pid"], record["pidCreated"], record["runId"]) != (owner[0], owner[1],
                                                                                         self.run_id):
            self._owner = None
            raise LabError("the lab lock changed hands")
        return record

    @classmethod
    def adopt(cls, paths, run_id):
        """The lock that handover() gave to this process for run_id, so the watcher can release it."""
        lock = cls(paths, run_id)
        me = _own_identity()
        record = _parse_lock(_read_raw(lock.path) or b"")
        if record is None or (record["pid"], record["pidCreated"], record["runId"]) != (me[0], me[1], run_id):
            raise LabError("the lab lock isn't held for this process and run %s" % run_id)
        lock._owner = me
        return lock


def lock_info(paths):
    """None when the lab is unlocked; otherwise the lock's record and `alive`, whether its holder runs.
    An unreadable lock gives {"unreadable": True, "alive": <still being written>}."""
    path = paths.lab_root / "lock"
    raw = _read_raw(path)
    if raw is None:
        return None
    record = _parse_lock(raw)
    if record is None:
        return {"unreadable": True, "alive": _age_s(path) < LOCK_WRITE_GRACE_S}
    return dict(record, alive=_alive(record))


def _own_identity():
    handle = procs.open_process(os.getpid())
    if handle is None:
        raise LabError("can't open this process to read its creation time")
    with handle:
        return handle.pid, handle.created()


def _alive(record):
    """True while a running process has the record's pid and creation time. One that has exited holds
    nothing, even while some handle to it keeps its pid from being reused. The check needs only query
    access, so a holder this process may not end (an elevated watcher) still counts."""
    return procs.is_running(record["pid"], record["pidCreated"])


def _create_exclusive(path, record):
    data = (json.dumps(record, indent=2) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    fd = os.open(path, flags)
    try:
        os.write(fd, data)
        os.fsync(fd)
    except BaseException:
        os.close(fd)
        with contextlib.suppress(OSError):
            os.unlink(path)
        raise
    os.close(fd)


@contextlib.contextmanager
def _reclaim_guard(paths, lock_path):
    """Lets one launch at a time check and delete a stale lock. Without it, two launches that read the same
    stale lock could both delete: the second delete would remove the fresh lock the first had just written,
    and both would hold the lab."""
    guard = lock_path.with_name(lock_path.name + ".reclaim")
    config.assert_writable(paths, guard)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOINHERIT", 0)
    deadline = time.monotonic() + RECLAIM_WAIT_S
    while True:
        try:
            os.close(os.open(guard, flags))
            break
        except FileExistsError:
            if _age_s(guard) > RECLAIM_STALE_S:        # left by a launch that died mid-reclaim
                _unlink(guard)
                continue
            if time.monotonic() >= deadline:
                raise LabError("another launch is reclaiming the lab lock; try again in a moment") from None
            time.sleep(_RETRY_STEP_S)
    try:
        yield
    finally:
        _unlink(guard)


def _read_raw(path):
    deadline = time.monotonic() + _RETRY_S
    while True:
        try:
            with open(path, "rb") as f:
                return f.read()
        except FileNotFoundError:
            return None
        except PermissionError:          # mid-swap or delete-pending
            if time.monotonic() >= deadline:
                raise LabError("can't read the lab lock") from None
            time.sleep(_RETRY_STEP_S)


def _parse_lock(raw):
    try:
        record = json.loads(raw.decode("utf-8-sig"))
    except ValueError:
        return None
    if not isinstance(record, dict):
        return None
    pid, created, run_id, when = (record.get(k) for k in ("pid", "pidCreated", "runId", "created"))
    if not (isinstance(pid, int) and isinstance(created, int) and isinstance(run_id, str)
            and isinstance(when, str)):
        return None
    if isinstance(pid, bool) or isinstance(created, bool) or not 0 < pid <= 0xFFFFFFFF or created <= 0:
        return None
    if not RUN_ID_RE.fullmatch(run_id):
        return None
    return {"pid": pid, "pidCreated": created, "runId": run_id, "created": when}


def _age_s(path):
    try:
        return time.time() - os.stat(path).st_mtime
    except FileNotFoundError:
        return float("inf")


# ---- small helpers -----------------------------------------------------------------------------------

def _now_iso():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _whole(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _warn(message):
    warnings.warn(LabWarning(message), stacklevel=3)


def _mkdir(paths, path):
    config.assert_writable(paths, path)
    path.mkdir(parents=True, exist_ok=True)


def _write_new(paths, path, data):
    """Writes data to a temp name next to path, then swaps it in."""
    config.assert_writable(paths, path)
    tmp = path.with_name(".%s.%s.tmp" % (path.name, uuid.uuid4().hex[:12]))
    try:
        with open(tmp, "xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
