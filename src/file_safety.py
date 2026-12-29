"""Fail-safe output naming and atomic, no-overwrite publishing."""
from __future__ import annotations

import ctypes
import errno
import os
import sys
import tempfile


def _candidate_paths(requested_path: str):
    root, extension = os.path.splitext(requested_path)
    yield requested_path
    index = 1
    while True:
        yield f"{root}_{index}{extension}"
        index += 1


def _same_path(first: str, second: str | None) -> bool:
    if not second:
        return False
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.abspath(first) == os.path.abspath(second)


def unique_output_path(requested_path: str, avoid_path: str | None = None) -> str:
    """Return the first non-existing candidate, skipping symlinks and inputs.

    ``os.path.lexists`` is deliberate: a dangling destination symlink is an
    existing filesystem entry and must never be treated as a free filename.
    """
    for candidate in _candidate_paths(os.path.abspath(requested_path)):
        if os.path.lexists(candidate):
            continue
        if _same_path(candidate, avoid_path):
            continue
        return candidate
    raise FileExistsError("Could not find an unused output filename.")


def create_temp_output(final_path: str) -> str:
    """Create an owned, uniquely named temporary file in the destination folder."""
    directory = os.path.dirname(os.path.abspath(final_path))
    if not os.path.isdir(directory):
        raise FileNotFoundError(f"Destination folder does not exist: {directory}")
    descriptor, temp_path = tempfile.mkstemp(
        prefix=".hc-", suffix=".part.mp4", dir=directory
    )
    os.close(descriptor)
    return temp_path


def remove_owned_temp(temp_path: str) -> None:
    """Remove exactly one temporary path created by this application."""
    try:
        os.unlink(temp_path)
    except FileNotFoundError:
        pass


def _load_renameat2():
    if not sys.platform.startswith("linux"):
        return None
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        function = libc.renameat2
    except (AttributeError, OSError):
        return None
    function.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    function.restype = ctypes.c_int
    return function


_RENAMEAT2 = _load_renameat2()
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


def _rename_no_replace(source: str, destination: str) -> None:
    if _RENAMEAT2 is not None:
        ctypes.set_errno(0)
        result = _RENAMEAT2(
            _AT_FDCWD,
            os.fsencode(source),
            _AT_FDCWD,
            os.fsencode(destination),
            _RENAME_NOREPLACE,
        )
        if result == 0:
            return
        error = ctypes.get_errno()
        if error == errno.EEXIST:
            raise FileExistsError(error, os.strerror(error), destination)
        if error not in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP, getattr(errno, "ENOTSUP", errno.EOPNOTSUPP)):
            raise OSError(error, os.strerror(error), destination)

    # Portable safe fallback for filesystems without renameat2 support.
    try:
        os.link(source, destination)
    except FileExistsError:
        raise
    except OSError as exc:
        # FAT32/exFAT and similar filesystems do not support hard links either.
        # Fall back to a lexists() collision check + atomic same-directory replace.
        if exc.errno in (
            errno.EPERM,
            errno.EOPNOTSUPP,
            getattr(errno, "ENOTSUP", errno.EOPNOTSUPP),
        ):
            if os.path.lexists(destination):
                raise FileExistsError(
                    errno.EEXIST, os.strerror(errno.EEXIST), destination
                ) from exc
            os.replace(source, destination)
            return
        raise OSError(
            exc.errno or errno.EXDEV,
            "Cannot atomically publish output on this filesystem: "
            f"{exc.strerror or exc}",
            destination,
        ) from exc
    else:
        try:
            os.unlink(source)
        except OSError:
            # The final published path is already valid.  A rare temp-link
            # cleanup failure must not turn that successful publish into a loss.
            pass


def publish_no_replace(temp_path: str, requested_path: str, avoid_path: str | None = None) -> str:
    """Publish a validated temp file atomically without overwriting anything.

    Each candidate is attempted with RENAME_NOREPLACE (or link+unlink fallback).
    If an unrelated process creates a file at the chosen name while encoding is
    in progress, the publish is retried with the next suffix.
    """
    for candidate in _candidate_paths(os.path.abspath(requested_path)):
        if _same_path(candidate, avoid_path):
            continue
        try:
            _rename_no_replace(temp_path, candidate)
        except FileExistsError:
            continue
        except OSError as exc:
            if exc.errno in (errno.EISDIR, errno.ENOTEMPTY, errno.ENOTDIR):
                continue
            raise
        return candidate
    raise FileExistsError("Could not find an unused output filename.")
