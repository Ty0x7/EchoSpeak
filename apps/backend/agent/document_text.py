"""Readable text from an uploaded file that isn't a PDF: Word (.docx) or plain text.

Anything else is refused, so binary noise never reaches the document index. An upload is untrusted: Word parts
are read by fixed names and never written to disk, unpacking is capped, and XML that declares a DTD (the only
way to define entities) is refused.
"""
from __future__ import annotations

import codecs
import io
import itertools
import re
import time
import unicodedata
import zipfile
from xml.parsers import expat

MAX_WORD_XML_BYTES = 64 * 1024 * 1024  # unpacked, all parts together
MAX_ARCHIVE_ENTRIES = 10_000
MAX_WORD_SECONDS = 20  # processor time, so a busy PC doesn't count against the file
MAX_XML_DEPTH = 1_000
MAX_XML_NAMES = 5_000  # different tag and attribute names; Word uses a few hundred
MAX_XML_TAG_BYTES = 4 * 1024 * 1024  # one tag with its attributes; Word keeps whole drawings in some

_MAIN_PART = re.compile(r"word/document\d*\.xml")  # some writers number it
_NOTE_PARTS = ("word/footnotes.xml", "word/endnotes.xml")
# Text that is on the page twice (the pre-2010 copy of a text box, where a moved passage used to be), and
# paragraph settings, whose <w:tab> is a tab stop.
_SKIPPED = {"Fallback", "moveFrom", "pPr"}
_MARKS = {"tab": "\t", "br": "\n", "cr": "\n", "noBreakHyphen": "-"}
# Windows-1252 bytes that are punctuation or signs, not letters.
_WESTERN_SIGNS = bytes(set(range(0x80, 0xC0)) - {0x8A, 0x8C, 0x8E, 0x9A, 0x9C, 0x9E}) + b"\xd7\xf7"
_NORDIC_GERMAN = set("æøåäöüßÆØÅÄÖÜ".encode("cp1252"))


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
            deadline = time.thread_time() + MAX_WORD_SECONDS
            texts = []
            for name in (main, *(note for note in _NOTE_PARTS if note in names)):
                text, budget = _part_text(archive, name, budget, deadline)
                texts.append(text)
    except UnreadableUpload:
        raise
    except Exception as exc:  # zipfile and expat raise many kinds of error on a malformed file
        raise _damaged_word() from exc
    return "\n".join(text for text in texts if text)


def _part_text(archive: zipfile.ZipFile, name: str, budget: int, deadline: float) -> tuple[str, int]:
    if archive.getinfo(name).compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise _damaged_word()
    out = io.StringIO()
    depth = skipping = 0
    in_text = False

    # Tags are matched by local name. Asking expat to resolve namespaces would copy the full namespace into
    # every tag, at a cost the file controls.
    def start(tag: str, _attributes: dict) -> None:
        nonlocal depth, skipping, in_text
        depth += 1
        if depth > MAX_XML_DEPTH or len(parser.intern) > MAX_XML_NAMES:
            raise _damaged_word()
        local = tag.rpartition(":")[2]
        if skipping or local in _SKIPPED:
            skipping += 1
            in_text = False
        else:
            in_text = local == "t"
            if local in _MARKS:
                out.write(_MARKS[local])

    def end(tag: str) -> None:
        nonlocal depth, skipping, in_text
        depth -= 1
        in_text = False
        if skipping:
            skipping -= 1
        elif tag.rpartition(":")[2] == "p":
            out.write("\n")

    def characters(text: str) -> None:
        if in_text:
            out.write(text)

    def doctype(*_args: object) -> None:
        raise _damaged_word()

    parser = expat.ParserCreate()
    if hasattr(parser, "SetReparseDeferralEnabled"):
        # Expat 2.6 can hold back complete tags too, more of them the longer the file. Without that, what it holds
        # back is one unfinished tag, which is what the limit below measures.
        parser.SetReparseDeferralEnabled(False)
    parser.buffer_text = True
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = characters
    parser.StartDoctypeDeclHandler = doctype
    fed = 0
    with archive.open(name) as part:
        # The sizes an archive states about itself can be false, so count what really comes out.
        while chunk := part.read(64 * 1024):
            fed += len(chunk)
            if fed > budget:
                raise UnreadableUpload("This Word document is too large to read once unpacked.", 413)
            parser.Parse(chunk, False)
            # expat holds back an unfinished tag, then builds every attribute at once.
            if fed - parser.CurrentByteIndex > MAX_XML_TAG_BYTES:
                raise _damaged_word()
            if time.thread_time() > deadline:
                raise UnreadableUpload("This Word document takes too long to read.", 413)
    parser.Parse(b"", True)
    return re.sub(r"\n{3,}", "\n\n", out.getvalue()).strip(), budget - fed


def _not_western(data: bytes) -> bool:
    """Whether bytes that aren't UTF-8 are Cyrillic, Greek, Chinese, Japanese or Korean text, not Windows-1252.

    In Western text accented letters stand alone or in pairs. Longer rows are words in another script, unless they
    are the few real ones (æøå) or a list of one letter's accents (éèêë). In doubt the text counts as Western.
    """
    # Shift-JIS katakana puts an ASCII byte in every letter, so it makes no rows; two kana together settle it.
    if re.search("[\u3040-\u30ff]{2}", data.decode("cp932", errors="ignore")):
        return True
    # In pieces of 64 at most: one endless row would otherwise become a huge list below.
    rows = list(itertools.islice(re.finditer(rb"[\x80-\xff]{3,64}", data), 20_000))
    if len(rows) == 20_000:
        data = data[:rows[-1].end()]  # plenty to judge by
    letters = len(data) - len(data.translate(None, bytes(set(range(128, 256)) - set(_WESTERN_SIGNS))))
    foreign = 0
    for match in rows:
        row = match[0].strip(_WESTERN_SIGNS)
        if len(row) < 3 or set(row) <= _NORDIC_GERMAN:
            continue
        plain = [unicodedata.normalize("NFD", char)[0] for char in row.decode("cp1252", errors="replace")]
        if sum(one == other for one, other in zip(plain, plain[1:])) * 2 < len(plain) - 1:
            foreign += len(row.translate(None, _WESTERN_SIGNS))
    return foreign * 2 > letters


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
            bad_bytes = len(data.decode("utf-8", errors="surrogateescape")) - len(text)
            if bad_bytes > len(text) - len(text.encode("ascii", errors="ignore")):  # an older encoding, not damaged UTF-8
                if _not_western(data):
                    raise UnreadableUpload("This file isn't text, or uses an old text encoding. "
                                           "If it is text, save it as UTF-8 and upload that.")
                text = data.decode("cp1252", errors="ignore")
    controls = sum(text.count(chr(code)) for code in range(32) if chr(code) not in "\b\t\n\v\f\r\x1b")
    if controls * 100 > len(text):
        raise not_text
    return text.strip()
