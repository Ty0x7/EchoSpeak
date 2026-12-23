"""Uploaded documents are indexed as the text a person would read, or refused with a reason."""
from __future__ import annotations

import io
import zipfile
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.routes.memory as routes

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
MC = "http://schemas.openxmlformats.org/markup-compatibility/2006"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def document(body: str, prolog: str = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>') -> str:
    return f'{prolog}<w:document xmlns:w="{W}" xmlns:mc="{MC}"><w:body>{body}</w:body></w:document>'


def paragraph(text: str) -> str:
    return f'<w:p><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:p>'


def packed(parts: dict[str, str | bytes], compression: int = zipfile.ZIP_DEFLATED) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", compression) as archive:
        for name, content in parts.items():
            archive.writestr(name, content)
    return out.getvalue()


def docx(body: str, **extra: str) -> bytes:
    return packed({"[Content_Types].xml": "<Types/>", "word/document.xml": document(body), **extra})


@pytest.fixture
def upload(monkeypatch):
    stored: list[str] = []

    def add_document(filename, text, **_kwargs):
        stored.append(text)
        return {"id": "d1", "filename": filename, "chunks": 1}

    monkeypatch.setattr(routes, "get_document_store", lambda: SimpleNamespace(add_document=add_document))
    app = FastAPI()
    app.include_router(routes.router)
    client = TestClient(app)

    def send(name: str, data: bytes, mime: str = "application/octet-stream"):
        stored.clear()
        response = client.post("/documents/upload", files={"file": (name, data, mime)})
        return response, (stored[0] if stored else None)

    return send


def refused(result, status: int, *words: str) -> None:
    response, stored = result
    assert stored is None, f"indexed anyway: {stored[:80]!r}"
    assert response.status_code == status
    for word in words:
        assert word in response.json()["detail"]


def test_a_word_document_is_indexed_as_its_text(upload):
    body = (
        paragraph("The tenant pays 1200 euros every month &amp; the d\u00e9p\u00f4t is two months.")
        + '<w:p><w:r><w:t>Notice </w:t></w:r><w:r><w:t>period:</w:t><w:tab/><w:t>two months</w:t><w:br/><w:t>in writing</w:t></w:r></w:p>'
        + f'<w:tbl><w:tr><w:tc>{paragraph("Room")}</w:tc><w:tc>{paragraph("Oak Street 9")}</w:tc></w:tr></w:tbl>'
    )
    response, text = upload("contract.docx", docx(body), DOCX)
    assert response.status_code == 200
    assert text == (
        "The tenant pays 1200 euros every month & the d\u00e9p\u00f4t is two months.\n"
        "Notice period:\ttwo months\nin writing\nRoom\nOak Street 9"
    )


def test_word_text_leaves_out_deletions_field_codes_and_repeated_fallbacks(upload):
    body = (
        '<w:p><w:del><w:r><w:delText>old rent</w:delText></w:r></w:del><w:ins><w:r><w:t>new rent</w:t></w:r></w:ins>'
        '<w:r><w:instrText>PAGEREF _Toc1</w:instrText></w:r></w:p>'
        f'<w:p><w:r><mc:AlternateContent><mc:Choice Requires="wps">{paragraph("Boxed note")}</mc:Choice>'
        f'<mc:Fallback>{paragraph("Boxed note")}</mc:Fallback></mc:AlternateContent></w:r></w:p>'
    )
    _response, text = upload("a.docx", docx(body))
    assert text.split() == ["new", "rent", "Boxed", "note"]


def test_word_footnotes_and_a_renamed_main_part_are_read(upload):
    note = f'<w:footnotes xmlns:w="{W}"><w:footnote>{paragraph("Annex 7 applies.")}</w:footnote></w:footnotes>'
    data = packed({"word/document2.xml": document(paragraph("Main text.")), "word/footnotes.xml": note})
    _response, text = upload("a.docx", data)
    assert text == "Main text.\nAnnex 7 applies."


@pytest.mark.parametrize("prolog, body", [
    ('<!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/hostname">]>', "&x;"),
    ('<!DOCTYPE d [<!ENTITY a "ha"><!ENTITY b "&a;&a;&a;&a;">]>', "&b;"),
    ('<!DOCTYPE d SYSTEM "http://127.0.0.1:9/x.dtd">', "hi"),
])
def test_a_word_document_with_a_dtd_is_refused(upload, prolog, body):
    data = packed({"word/document.xml": document(paragraph(body), prolog)})
    refused(upload("a.docx", data), 400, "Word")


def test_a_word_document_that_unpacks_too_large_is_refused(upload, monkeypatch):
    import agent.document_text as document_text

    monkeypatch.setattr(document_text, "MAX_WORD_XML_BYTES", 100_000)
    data = docx(paragraph("A" * 200_000))
    assert len(data) < 2_000
    refused(upload("a.docx", data), 413, "too large")
    # The cap is on the parts together, not on each one.
    note = f'<w:footnotes xmlns:w="{W}">{paragraph("B" * 60_000)}</w:footnotes>'
    refused(upload("a.docx", docx(paragraph("A" * 60_000), **{"word/footnotes.xml": note})), 413, "too large")


def test_extracted_text_keeps_the_upload_limit(upload, monkeypatch):
    monkeypatch.setattr(routes.config, "doc_upload_max_mb", 1)
    refused(upload("a.docx", docx(paragraph("A" * (1024 * 1024 + 1)))), 413, "too large")


def test_archive_paths_are_never_followed(upload, tmp_path):
    target = tmp_path / "escaped.xml"
    data = docx(paragraph("Main text."), **{"../../escaped.xml": "x", str(target): "x"})
    _response, text = upload("a.docx", data)
    assert text == "Main text."
    assert not target.exists()


@pytest.mark.parametrize("data", [
    docx(paragraph("cut short " * 50))[:-40],
    packed({"word/document.xml": "<w:document"}),
    packed({"word/document.xml": document("<w:p>" * 5_000 + "</w:p>" * 5_000)}),
    packed({"word/document.xml": document(paragraph("odd compression"))}, zipfile.ZIP_LZMA),
])
def test_a_damaged_word_document_is_refused(upload, data):
    refused(upload("a.docx", data, DOCX), 400, "Word")


def test_a_corrupted_word_part_is_refused(upload):
    data = bytearray(packed({"word/document.xml": document(paragraph("checksum"))}, zipfile.ZIP_STORED))
    data[data.index(b"checksum")] ^= 1
    refused(upload("a.docx", bytes(data)), 400, "Word")


@pytest.mark.parametrize("name, data, word", [
    ("old.doc", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), ".docx"),
    ("sheet.xlsx", packed({"xl/workbook.xml": "<workbook/>"}), "text"),
    ("photo.png", b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 8, "text"),
    ("notes.txt", b"\x7fELF\x02\x01\x01" + bytes(500), "text"),
    ("cyrillic.txt", "\u041c\u043e\u044e \u0434\u043e\u0447\u044c \u0437\u043e\u0432\u0443\u0442 \u0410\u043d\u043d\u0430".encode("cp1251"), "UTF-8"),
])
def test_other_binary_files_are_refused(upload, name, data, word):
    refused(upload(name, data), 415, word)


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32"])
def test_text_is_read_in_its_own_encoding(upload, encoding):
    text = "The gate code is 5521, the caf\u00e9 opens at 8. \u041f\u0440\u0438\u0432\u0435\u0442 \u4f60\u597d"
    assert upload("notes.txt", text.encode(encoding))[1] == text


def test_big_endian_utf16_and_windows_text_are_read(upload):
    text = "The caf\u00e9 opens at 8."
    assert upload("notes.txt", b"\xfe\xff" + text.encode("utf-16-be"))[1] == text
    assert upload("notes.md", text.encode("cp1252"))[1] == text


def test_plain_text_with_a_few_odd_bytes_still_uploads(upload):
    data = "caf\u00e9 \x1b[31mred\x1b[0m\ttab\r\nnext line ".encode() * 20 + b"\xff\x00"
    response, text = upload("build.log", data)
    assert response.status_code == 200 and text.startswith("caf\u00e9 ") and "\ufffd" not in text
