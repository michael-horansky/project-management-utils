# -----------------------------------------------------------------------------
# --------------------------------- Secretary ---------------------------------
# -----------------------------------------------------------------------------
# Safe write/read file handler.
# Atomic operations mean that multiple secretaries can access the same file
# from different processes (e.g. in a task array on an HPC) without having to
# deal with corrupted data. Namely:
#   -trying to read a file which is currently being written to is now perfectly
#    safe, since the write opens a temp file instead, and only replaces the
#    main file with the temp file after being finished writing to it.
#   -two processes writing to the same file works safely, but the first write
#    to occur gets overwritten. This is fine.

import os
import tempfile
import fcntl
from contextlib import contextmanager


def atomic_write(path, write_func):
    # path is the path to the file. Can be relative.
    # write_func is the function which writes to the file.
    directory = os.path.dirname(os.path.abspath(path))

    try:
        mode = os.stat(path).st_mode & 0o777
    except FileNotFoundError:
        mode = 0o644

    fd, temp_path = tempfile.mkstemp(
        prefix=".tmp_",
        dir=directory
    )

    try:
        with os.fdopen(fd, "wb") as f:
            write_func(f)
            f.flush()
            os.fsync(f.fileno())

        os.chmod(temp_path, mode)
        os.replace(temp_path, path)

        # Ensure the directory entry update is persisted
        dir_fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)

    except Exception:
        if os.path.exists(temp_path):
            os.remove(temp_path)
        raise

@contextmanager
def file_lock(path):
    """
    Acquires an exclusive inter-process lock associated with path.
    """
    lock_path = os.fspath(path) + ".lock"

    with open(lock_path, "a") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

def file_read_or_default(path, read_func, default = None):
    if os.path.exists(path):
        with open(path, "rb") as f:
            return read_func(f)
    else:
        return default

def update_atomic(path, read_func, update_func, write_func, default = None):
    """
    Safely reads, modifies and writes a file.

    read_func receives an open file handle and returns the stored data
    update_func receives the currently stored data and returns the updated data
    write_func receives an open file handle and the data to write
    """

    with file_lock(path):

        data = file_read_or_default(path, read_func, default)

        updated_data = update_func(data)

        atomic_write(path, lambda f: write_func(f, updated_data))

    return updated_data
