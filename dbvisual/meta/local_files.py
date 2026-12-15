"""Replace user settings and encrypted data without exposing a partial write."""

import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile


def atomic_write(path: Path, data: bytes) -> None:
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        except BaseException:
            stream.close()
            temp.unlink(missing_ok=True)
            raise
    try:
        # Windows scanners can briefly hold either handle after it is closed.
        for delay in (0.02, 0.05, 0.1, 0.2, None):
            try:
                os.replace(temp, path)
                break
            except PermissionError as exc:
                if delay is None or getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
                time.sleep(delay)
    finally:
        temp.unlink(missing_ok=True)
