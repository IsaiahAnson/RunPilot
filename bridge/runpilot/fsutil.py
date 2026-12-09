"""File checks shared by the lab and its profiles: plain files and folders, containment, and the retries
Windows needs while another reader holds a file.

Every check reads attributes with os.lstat, so a link or junction is seen as itself and never followed.
"""

import contextlib
import os
import stat
import time

REPARSE = 0x400     # FILE_ATTRIBUTE_REPARSE_POINT: junctions, symlinks, mount points
READONLY = 0x1      # FILE_ATTRIBUTE_READONLY
RETRY_S = 1.0
RETRY_STEP_S = 0.025


def plain_file(path):
    """True when path is a regular file and not a link or other reparse point."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISREG(st.st_mode) and not st.st_file_attributes & REPARSE


def plain_dir(path):
    """True when path is a folder and not a junction or other reparse point."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISDIR(st.st_mode) and not st.st_file_attributes & REPARSE


def strictly_under(child, root):
    """True when child lies inside root and isn't root itself. Both should already be resolved."""
    c, r = os.path.normcase(child), os.path.normcase(root)
    try:
        return c != r and os.path.commonpath([c, r]) == r
    except ValueError:
        return False


def retrying(fn, *args):
    """fn(*args), retried for up to a second while Windows refuses it because a reader holds the file."""
    deadline = time.monotonic() + RETRY_S
    while True:
        try:
            return fn(*args)
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(RETRY_STEP_S)


def unlink(path):
    """Deletes path, retrying as above. A file that is already gone is fine."""
    with contextlib.suppress(FileNotFoundError):
        retrying(os.unlink, path)
