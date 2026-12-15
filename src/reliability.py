"""
Reliability, logging, and error handling for HisenseConverter.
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

def check_disk_space(output_path, required_bytes=1024*1024*100):
    """Check if destination directory has enough free disk space."""
    try:
        dir_name = os.path.dirname(os.path.abspath(output_path))
        if not os.path.exists(dir_name):
            dir_name = os.path.dirname(dir_name)
        total, used, free = shutil.disk_usage(dir_name)
        return free >= required_bytes
    except Exception as e:
        logger.warning(f"Could not check disk space: {e}")
        return True
