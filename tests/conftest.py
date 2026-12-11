"""Test isolation: no network translation, no background backfill thread, clean translation caches per test."""
import os

os.environ.setdefault("DS_TRANSLATE_BACKFILL", "0")
os.environ.setdefault("DS_TRANSLATE_REMOTE", "0")

import pytest


@pytest.fixture(autouse=True)
def _translate_isolated():
    from dealsniper import translate
    translate.reset()
    prev = translate.REMOTE
    translate.REMOTE = False
    yield
    translate.REMOTE = prev
    translate.reset()
