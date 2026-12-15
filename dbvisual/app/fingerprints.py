"""Canonical JSON for local fingerprints and reviewed data."""

import hashlib
import json


def dumps(data):
    return json.dumps(
        data, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False
    )


def fingerprint(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()
