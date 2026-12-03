"""A PDF 1.5 whose dictionaries live in object streams, written byte by byte (`FORK-L9E`).

The shape of an ordinary drawing set as today's writers save it: the catalog, the page tree, every
page dictionary, the resources and the font are *compressed objects* inside object streams
(ISO 32000-1, 7.5.7), found through a cross-reference stream (7.5.8); only the pages' content
streams are objects of their own, because a stream cannot be kept in an object stream.

``padding`` adds one unreferenced array of that many numbers to the object stream that holds the
page dictionaries. Nothing reads it, and a parser of the stream parses it every time the stream is
parsed: it makes one parse cost what a real document's large dictionaries cost, so a reader that
parses the stream again for every page it looks up is slow by a measurable factor.
"""

from __future__ import annotations

import zlib

__all__ = ["OBJECT_STREAMS", "object_stream_pdf", "page_text"]

#: The object streams :func:`object_stream_pdf` writes: the document's own objects, the pages.
OBJECT_STREAMS = 2


def page_text(number: int) -> str:
    """The one line of text page ``number`` (from 1) shows."""
    return f"Sheet {number} of the set"


def _object_stream(members: list[tuple[int, bytes]]) -> bytes:
    """The object-stream object's dictionary and data for ``members`` (number, body)."""
    offsets: list[bytes] = []
    bodies = bytearray()
    for number, body in members:
        offsets.append(b"%d %d" % (number, len(bodies)))
        bodies += body + b"\n"
    head = b" ".join(offsets) + b"\n"
    data = zlib.compress(head + bytes(bodies))
    return (
        b"<< /Type /ObjStm /N %d /First %d /Filter /FlateDecode /Length %d >>\nstream\n"
        % (len(members), len(head), len(data))
    ) + data + b"\nendstream"


def object_stream_pdf(pages: int, *, padding: int = 0) -> bytes:
    """A document of ``pages`` text pages kept in :data:`OBJECT_STREAMS` object streams."""
    catalog, tree, font, resources, pad = 1, 2, 3, 4, 5
    first_page = 6
    first_content = first_page + pages
    first_stream = first_content + pages
    xref = first_stream + OBJECT_STREAMS

    own: list[tuple[int, bytes]] = [
        (catalog, b"<< /Type /Catalog /Pages %d 0 R >>" % tree),
        (
            tree,
            b"<< /Type /Pages /Count %d /Kids [%s] >>"
            % (pages, b" ".join(b"%d 0 R" % (first_page + i) for i in range(pages))),
        ),
        (font, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"),
        (resources, b"<< /Font << /F1 %d 0 R >> >>" % font),
    ]
    page_members: list[tuple[int, bytes]] = [
        (pad, b"[" + b" ".join(b"%d" % (i % 1000) for i in range(padding)) + b"]"),
    ] + [
        (
            first_page + i,
            b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] /Resources %d 0 R "
            b"/Contents %d 0 R >>" % (tree, resources, first_content + i),
        )
        for i in range(pages)
    ]

    out = bytearray(b"%PDF-1.5\n%\xe2\xe3\xcf\xd3\n")
    offset_of: dict[int, int] = {}

    def write(number: int, body: bytes) -> None:
        offset_of[number] = len(out)
        out.extend(b"%d 0 obj\n" % number + body + b"\nendobj\n")

    for i in range(pages):
        content = b"BT /F1 12 Tf 72 720 Td (%s) Tj ET" % page_text(i + 1).encode("ascii")
        write(first_content + i, b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream")
    write(first_stream, _object_stream(own))
    write(first_stream + 1, _object_stream(page_members))

    compressed = {number: (first_stream, index) for index, (number, _) in enumerate(own)}
    compressed.update({number: (first_stream + 1, index) for index, (number, _) in enumerate(page_members)})
    offset_of[xref] = len(out)
    rows = bytearray(b"\x00" + (0).to_bytes(4, "big") + (65535).to_bytes(2, "big"))
    for number in range(1, xref + 1):
        if number in compressed:
            stream, index = compressed[number]
            rows += b"\x02" + stream.to_bytes(4, "big") + index.to_bytes(2, "big")
        else:
            rows += b"\x01" + offset_of[number].to_bytes(4, "big") + (0).to_bytes(2, "big")
    data = zlib.compress(bytes(rows))
    out.extend(
        b"%d 0 obj\n<< /Type /XRef /Size %d /W [1 4 2] /Root %d 0 R /Filter /FlateDecode /Length %d >>\n"
        b"stream\n" % (xref, xref + 1, catalog, len(data))
        + data
        + b"\nendstream\nendobj\n"
    )
    out.extend(b"startxref\n%d\n%%%%EOF\n" % offset_of[xref])
    return bytes(out)
