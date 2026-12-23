"""Readable text from an uploaded file that isn't a PDF: Word (.docx) or plain text.

Anything else is refused, so binary noise never reaches the document index. An upload is untrusted: Word parts
are read by fixed names and never written to disk, unpacking is capped, and XML that declares a DTD (the only
way to define entities) is refused.
"""
from __future__ import annotations

import codecs
import io
import re
import zipfile
import zlib
from xml.parsers import expat

MAX_WORD_XML_BYTES = 64 * 1024 * 1024  # unpacked, all parts together
MAX_ARCHIVE_ENTRIES = 10_000
MAX_XML_DEPTH = 1_000

_MAIN_PART = re.compile(r"word/document\d*\.xml")  # some writers number it
_NOTE_PARTS = ("word/footnotes.xml", "word/endnotes.xml")
_WORD_NAMESPACES = {
    "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "http://purl.oclc.org/ooxml/wordprocessingml/main",
}
# Text that is on the page twice: the pre-2010 copy of a text box, and where a moved passage used to be.
_SKIPPED = {"Fallback", "moveFrom"}
_BREAKS = {"tab": "\t", "br": "\n", "cr": "\n"}


class UnreadableUpload(ValueError):
    """Why an upload can't be indexed, in words for the user, with the HTTP status that fits."""

    def __init__(self, message: str, status: int = 415):
        super().__init__(message)
        self.status = status


def _damaged_word() -> UnreadableUpload:
    return UnreadableUpload("This Word document can't be read: it is damaged or not a normal .docx. "
                            "Open it in Word, save it again as .docx and upload that.", 400)


def upload_text(data: bytes) -> str:
    if data.startswith(b"PK\x03\x04"):
        return _word_text(data)
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise UnreadableUpload("Older Office files (.doc) and password-protected ones can't be read. "
                               "Save it as .docx without a password and upload that.")
    return _plain_text(data)


def _word_text(data: bytes) -> str:
    # Counted before zipfile builds an object for each entry.
    if data.count(b"PK\x01\x02") > MAX_ARCHIVE_ENTRIES:
        raise _damaged_word()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            main = next((name for name in names if _MAIN_PART.fullmatch(name)), "")
            if not main:
                raise UnreadableUpload("This file type can't be read. Upload a PDF, a Word document (.docx) or a text file.")
            budget = MAX_WORD_XML_BYTES
            texts = []
            for name in (main, *(note for note in _NOTE_PARTS if note in names)):
                text, budget = _part_text(archive, name, budget)
                texts.append(text)
    except (zipfile.BadZipFile, zlib.error, expat.ExpatError, EOFError, RuntimeError, NotImplementedError,
            UnicodeError, OSError) as exc:
        raise _damaged_word() from exc
    return "\n".join(text for text in texts if text)


def _part_text(archive: zipfile.ZipFile, name: str, budget: int) -> tuple[str, int]:
    if archive.getinfo(name).compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise _damaged_word()
    out: list[str] = []
    depth = skipping = 0
    in_text = False

    def start(tag: str, _attributes: dict) -> None:
        nonlocal depth, skipping, in_text
        depth += 1
        if depth > MAX_XML_DEPTH:
            raise _damaged_word()
        namespace, _, local = tag.rpartition(" ")
        if skipping or local in _SKIPPED:
            skipping += 1
        elif namespace in _WORD_NAMESPACES:
            in_text = local == "t"
            if local in _BREAKS:
                out.append(_BREAKS[local])

    def end(tag: str) -> None:
        nonlocal depth, skipping, in_text
        depth -= 1
        in_text = False
        if skipping:
            skipping -= 1
        elif tag.rpartition(" ")[2] == "p":
            out.append("\n")

    def characters(text: str) -> None:
        if in_text:
            out.append(text)

    def doctype(*_args: object) -> None:
        raise _damaged_word()

    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = doctype
    with archive.open(name) as part:
        # The sizes an archive states about itself can be false, so count what really comes out.
        while chunk := part.read(64 * 1024):
            budget -= len(chunk)
            if budget < 0:
                raise UnreadableUpload("This Word document is too large to read once unpacked.", 413)
            parser.Parse(chunk, False)
    parser.Parse(b"", True)
    return re.sub(r"\n{3,}", "\n\n", "".join(out)).strip(), budget


def _plain_text(data: bytes) -> str:
    not_text = UnreadableUpload("This file doesn't look like text. Upload a PDF, a Word document (.docx) or a text file.")
    # UTF-32 first: its little-endian mark starts with UTF-16's.
    for marks, encoding in (((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE), "utf-32"),
                            ((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE), "utf-16")):
        if data.startswith(marks):
            try:
                text = data.decode(encoding)
            except UnicodeError as exc:
                raise not_text from exc
            break
    else:
        data = data.removeprefix(codecs.BOM_UTF8)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="ignore")
            if data.decode("utf-8", errors="replace").count("\ufffd") * 4 > len(data):
                raise UnreadableUpload("This file isn't text, or uses an old text encoding. "
                                       "If it is text, save it as UTF-8 and upload that.")
            if text.isascii():  # no accented letter survived as UTF-8, so it is Windows text
                text = data.decode("cp1252", errors="ignore")
    controls = sum(text.count(chr(code)) for code in range(32) if chr(code) not in "\b\t\n\v\f\r\x1b")
    if controls * 100 > len(text):
        raise not_text
    return text.strip()
