"""Links that code reading a skill must not follow: symlinks and, on Windows, directory
junctions, which Path.is_symlink() does not report and os.walk(followlinks=False) walks
into. Standard library only.
"""

from __future__ import annotations

import os
from pathlib import Path

# The reparse tag of a junction: stat.IO_REPARSE_TAG_MOUNT_POINT, which only Windows has.
_MOUNT_POINT = 0xA0000003


def _isjunction_by_tag(path: str | os.PathLike) -> bool:
    """os.path.isjunction for Python before 3.12, as 3.12 defines it: os.lstat gives a
    junction's reparse tag on Windows. Elsewhere there is no tag, and nothing is one."""
    try:
        info = os.lstat(path)
    except (OSError, ValueError):
        return False
    return getattr(info, "st_reparse_tag", 0) == _MOUNT_POINT


# Hermes runs on Python 3.11 too, which has no os.path.isjunction; without a check of our
# own, a walk there would go into every junction.
_isjunction = getattr(os.path, "isjunction", _isjunction_by_tag)


def is_link(path: str | os.PathLike) -> bool:
    """Whether `path` is a symlink or a Windows junction. Other reparse points, such as a
    cloud file not yet downloaded, are the file itself, so they are read like any file."""
    return os.path.islink(path) or _isjunction(path)


def through_link(root: str | os.PathLike, path: str | os.PathLike) -> bool:
    """Whether `path`, a path under the folder `root`, is a link, is reached through one
    below `root`, or leads outside `root`. `root` itself may be reached through a link."""
    root, path = Path(root), Path(path)
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    current = root
    for part in parts:
        current /= part
        if is_link(current):
            return True
    real_root = os.path.realpath(root)
    try:
        return os.path.commonpath([real_root, os.path.realpath(path)]) != real_root
    except ValueError:  # on different drives (Windows)
        return True
