"""
Reliability, logging, and disk-space helpers for HisenseConverter.
"""
import logging
import os
import shutil
import sys


def setup_logger():
    logger = logging.getLogger("HisenseConverter")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = logging.StreamHandler(sys.stdout)
        formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(name)s: %(message)s')
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    return logger


logger = setup_logger()


def _space_check_path(path: str) -> str:
    target = os.path.abspath(path)
    if os.path.isdir(target):
        return target
    parent = os.path.dirname(target)
    while parent and not os.path.isdir(parent):
        next_parent = os.path.dirname(parent)
        if next_parent == parent:
            break
        parent = next_parent
    return parent or os.getcwd()


def available_bytes(path: str) -> int:
    """Return free bytes for the filesystem containing ``path``.

    Raises OSError when the location cannot be inspected so callers can fail
    safely instead of silently assuming there is enough space.
    """
    return shutil.disk_usage(_space_check_path(path)).free
