"""Bounded reads of uploaded files."""

from __future__ import annotations

import io

import pytest
from fastapi import HTTPException, UploadFile

from app.api.uploads import UploadTooLarge, read_upload, read_upload_or_413


def upload(data: bytes, name: str = "doc.json") -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


def test_a_file_within_the_limit_is_returned_whole():
    assert read_upload(upload(b"x" * 100), limit=100) == b"x" * 100


def test_an_empty_file_is_allowed():
    assert read_upload(upload(b""), limit=10) == b""


def test_one_byte_over_the_limit_is_refused():
    with pytest.raises(UploadTooLarge) as caught:
        read_upload(upload(b"x" * 101), limit=100)
    assert caught.value.filename == "doc.json"


def test_the_refusal_names_the_file_and_the_limit():
    with pytest.raises(UploadTooLarge, match="big.pdf.*100 bytes"):
        read_upload(upload(b"x" * 200, name="big.pdf"), limit=100)


def test_the_http_wrapper_reports_413():
    with pytest.raises(HTTPException) as caught:
        read_upload_or_413(upload(b"x" * 200), limit=100)
    assert caught.value.status_code == 413


def test_the_limit_is_read_at_call_time(monkeypatch):
    """So the default can be lowered in a test without rebinding the default."""
    monkeypatch.setattr("app.api.uploads.MAX_UPLOAD_BYTES", 4)
    with pytest.raises(UploadTooLarge):
        read_upload(upload(b"xxxxx"))
