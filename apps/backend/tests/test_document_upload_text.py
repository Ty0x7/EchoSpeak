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


def word_xml(xml: str | bytes) -> bytes:
    return packed({"word/document.xml": xml})


@pytest.mark.parametrize("make", [
    lambda: word_xml(f'<w:document xmlns:w="{W}" xmlns:a="{"u" * 400_000}">' + "<a:b/>" * 20_000 + "</w:document>"),
    lambda: word_xml("<d " + " ".join(f'a{i}=">"' for i in range(1_000_000)) + "/>"),
    lambda: word_xml("<d>" + "".join(f"<n{i}/>" for i in range(700_000)) + "</d>"),
], ids=["long declaration", "many attributes", "many names"])
def test_hostile_word_xml_is_settled_with_little_work(make):
    import resource
    import time

    from agent.document_text import UnreadableUpload, upload_text

    data = make()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    started = time.thread_time()
    try:
        assert upload_text(data) == ""
    except UnreadableUpload as exc:
        assert "Word" in str(exc)
    assert time.thread_time() - started < 2
    assert (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - peak) / 1024 < 150


def test_reading_a_word_document_has_a_time_limit(upload, monkeypatch):
    import agent.document_text as document_text

    monkeypatch.setattr(document_text, "MAX_WORD_SECONDS", -1)
    refused(upload("a.docx", docx(paragraph("Main text."))), 413, "too long")


def test_a_large_embedded_drawing_does_not_block_the_text(upload):
    drawing = f'<w:p><w:r><w:pict gfxdata="{"QUJD" * 250_000}"/></w:r></w:p>'
    _response, text = upload("a.docx", docx(paragraph("Before.") + drawing + paragraph("After.")))
    assert text.split() == ["Before.", "After."]


@pytest.mark.parametrize("encoding", ["bogus-enc", "shift_jis"])
def test_a_word_part_in_an_unknown_encoding_is_refused(upload, encoding):
    data = word_xml(document(paragraph("hi"), f'<?xml version="1.0" encoding="{encoding}"?>'))
    refused(upload("a.docx", data), 400, "Word")


def test_a_wrong_archive_directory_offset_is_refused(upload):
    data = bytearray(docx(paragraph("hi")))
    end = data.rindex(b"PK\x05\x06")
    data[end + 16:end + 20] = (2**31).to_bytes(4, "little")
    refused(upload("a.docx", bytes(data)), 400, "Word")


def test_word_hyphens_stay_and_tab_stops_add_nothing(upload):
    body = (paragraph("First.") + '<w:p><w:pPr><w:tabs><w:tab w:pos="1"/></w:tabs></w:pPr>'
            "<w:r><w:t>Call 555</w:t><w:noBreakHyphen/><w:t>1234</w:t></w:r></w:p>")
    assert upload("a.docx", docx(body))[1] == "First.\nCall 555-1234"


CODE = "def f(x):\n    return x  # ok\n" * 10


@pytest.mark.parametrize("encoding, words", [
    ("cp1251", "\u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440, \u044d\u0442\u043e \u0442\u0435\u0441\u0442"),
    ("shift_jis", "\u65e5\u672c\u8a9e\u306e\u30c6\u30ad\u30b9\u30c8\u3067\u3059\u3002\u4fa1\u683c\u306f\u767e\u5186\u3002"),
    ("gbk", "\u8fd9\u662f\u4e00\u4e2a\u6d4b\u8bd5\u6587\u4ef6"),
    ("euc-kr", "\uc548\ub155\ud558\uc138\uc694 \ubc18\uac11\uc2b5\ub2c8\ub2e4"),
])
def test_a_few_words_in_an_old_encoding_are_refused(upload, encoding, words):
    refused(upload("notes.py", (CODE + "# " + words).encode(encoding)), 415, "UTF-8")


@pytest.mark.parametrize("text", [
    "La soci\u00e9t\u00e9 cr\u00e9\u00e9e \u00e0 Orl\u00e9ans \u2014 \u00ab\u00c9tude\u00bb \u2014 co\u00fbte 5 \u20ac.",
    "Title\n" + "\u2014" * 60 + "\nGr\u00f6\u00dfe: 5 \u00b5m",
])
def test_windows_text_keeps_accents_dashes_and_signs(upload, text):
    assert upload("notes.txt", text.encode("cp1252"))[1] == text


def test_utf8_text_with_one_damaged_byte_keeps_its_letters(upload):
    text = "\u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440"
    assert upload("notes.txt", text.encode() + b"\xff")[1] == text


@pytest.mark.parametrize("before, attribute", [(5_000_000, 130_000), (12_000_000, 600_000), (100, 3_000_000)])
def test_a_drawing_late_in_a_long_document_is_read(upload, before, attribute):
    text = paragraph("word " * 200)
    drawing = f'<w:p><w:r><w:pict gfxdata="{"QUJD" * (attribute // 4)}"/></w:r></w:p>'
    response, stored = upload("a.docx", docx(text * (before // len(text)) + drawing + paragraph("The end.")))
    assert response.status_code == 200, response.json()
    assert stored.endswith("The end.")


def test_one_enormous_tag_is_refused(upload):
    drawing = f'<w:p><w:r><w:pict gfxdata="{"QUJD" * 1_300_000}"/></w:r></w:p>'
    refused(upload("a.docx", docx(paragraph("Before.") + drawing)), 400, "Word")


@pytest.mark.parametrize("text", [
    "Il a dit \u00ab\u00a0\u00c9t\u00e9\u00a0\u00bb hier.",
    "\u2018Wait\u2026\u2019\u201d",
    "\u00e6\u00f8\u00e5 \u00c6\u00d8\u00c5",
    "s.replace(/[\u00e9\u00e8\u00ea\u00eb]/g, 'e').replace(/[\u00e0\u00e2\u00e4]/g, 'a')",
    "ACCENTS = '\u00e0\u00e2\u00e4\u00e9\u00e8\u00ea\u00eb\u00ee\u00ef\u00f4\u00f6\u00f9\u00fb\u00fc\u00ff\u00e7'",
    "Informa\u00e7\u00f5es e na\u00e7\u00e3o",
    "\u201aZitat\u2018 \u2026 \u0192(x)",
])
def test_short_western_windows_texts_are_read(upload, text):
    assert upload("notes.txt", text.encode("cp1252"))[1] == text


@pytest.mark.parametrize("encoding, words", [
    ("shift_jis", "\u30c6\u30b9\u30c8\u30c7\u30fc\u30bf"),
    ("shift_jis", "\u3053\u308c\u306f\u30c6\u30b9\u30c8\u3067\u3059"),
    ("euc-jp", "\u30c6\u30b9\u30c8\u30c7\u30fc\u30bf"),
    ("big5", "\u9019\u662f\u4e00\u500b\u6e2c\u8a66\u6587\u4ef6"),
    ("cp1253", "\u039a\u03b1\u03bb\u03b7\u03bc\u03ad\u03c1\u03b1 \u03ba\u03cc\u03c3\u03bc\u03b5"),
    ("koi8-r", "\u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440"),
])
@pytest.mark.parametrize("before", ["", CODE])
def test_words_in_other_old_encodings_are_refused(upload, encoding, words, before):
    refused(upload("notes.txt", (before + words).encode(encoding)), 415, "UTF-8")


def test_old_cyrillic_text_is_refused_beside_a_drawn_line(upload):
    text = "\u2014" * 60 + "\n\u041f\u0440\u0438\u0432\u0435\u0442 \u043c\u0438\u0440"
    refused(upload("notes.txt", text.encode("cp1251")), 415, "UTF-8")


def test_one_endless_row_of_letters_is_judged_in_little_memory():
    import tracemalloc

    from agent.document_text import _not_western

    data = b"\xe9\x9c\xea\x8c" * 25_000
    tracemalloc.start()
    try:
        assert _not_western(data)
        assert tracemalloc.get_traced_memory()[1] < 20 * len(data)
    finally:
        tracemalloc.stop()


def test_a_long_western_text_is_judged_as_a_whole(upload):
    plain = "More plain English text here.\n" * 40_000
    text = "Vowels: \u00c1\u00c9\u00cd\u00d3\u00da\n" + plain + "Informaci\u00f3n m\u00e1s r\u00e1pida, a\u00f1o pr\u00f3ximo.\n" * 100
    assert upload("notes.txt", text.encode("cp1252"))[1] == text.strip()
