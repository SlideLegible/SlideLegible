"""Hostile packages: ZIP bombs, bad paths, XML tricks, and broken parts."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

import decks
import pytest
from slidelegible.api import analyze_presentation
from slidelegible.errors import InvalidInput, ResourceLimitExceeded, SlideLegibleError
from slidelegible.policy import get_policy
from slidelegible.pptx.package import PackageLimits, PptxPackage


def _rezip(
    data: bytes,
    replace: dict[str, bytes] | None = None,
    extra: dict[str, bytes] | None = None,
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    src = zipfile.ZipFile(io.BytesIO(data))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as out:
        for info in src.infolist():
            out.writestr(info.filename, (replace or {}).get(info.filename, src.read(info)))
        for name, body in (extra or {}).items():
            out.writestr(name, body)
    return buf.getvalue()


def _analyze(data: bytes) -> object:
    return analyze_presentation(data, "x.pptx", get_policy("comfortable"))


def test_single_part_bomb() -> None:
    data = _rezip(decks.deck_basic(), extra={"ppt/media/bomb.bin": b"\0" * 50_000_000})
    with pytest.raises(ResourceLimitExceeded) as exc:
        PptxPackage(data)
    assert exc.value.code == "suspicious_compression"


def test_many_small_parts_bomb() -> None:
    # Each part stays under the 1 MB per-part check; the package as a whole does not.
    parts = {f"ppt/media/b{i}.bin": b"\0" * 900_000 for i in range(40)}
    data = _rezip(decks.deck_basic(), extra=parts)
    with pytest.raises(ResourceLimitExceeded) as exc:
        PptxPackage(data)
    assert exc.value.code == "suspicious_compression"


def test_size_limits_use_the_zip_directory() -> None:
    data = _rezip(
        decks.deck_basic(),
        extra={"ppt/media/big.bin": b"\0" * 2_000_000},
        compression=zipfile.ZIP_STORED,
    )
    with pytest.raises(ResourceLimitExceeded) as exc:
        PptxPackage(data, PackageLimits(max_total_bytes=1_000_000))
    assert exc.value.code == "package_too_large"
    with pytest.raises(ResourceLimitExceeded) as exc:
        PptxPackage(data, PackageLimits(max_part_bytes=1_000_000))
    assert exc.value.code == "part_too_large"
    with pytest.raises(ResourceLimitExceeded):
        PptxPackage(
            _rezip(decks.deck_basic(), extra={f"x/{i}": b"" for i in range(30)}),
            PackageLimits(max_parts=20),
        )


def test_understated_size_cannot_expand_past_it() -> None:
    """A part that claims to be small is cut off at its claimed size and rejected."""
    data = bytearray(_rezip(decks.deck_basic(), extra={"ppt/media/liar.bin": b"\0" * 3_000_000}))
    name = b"ppt/media/liar.bin"
    # Rewrite the uncompressed size in both the local header and the central directory.
    for sig, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        pos = 0
        while (pos := data.find(sig, pos)) != -1:
            name_at = pos + (30 if sig == b"PK\x03\x04" else 46)
            if data[name_at : name_at + len(name)] == name:
                struct.pack_into("<I", data, pos + offset, 10)
            pos += 4
    with pytest.raises(InvalidInput) as exc:
        PptxPackage(bytes(data))
    assert exc.value.code == "corrupt_part"


@pytest.mark.parametrize("name", ["../evil.xml", "/abs.xml", "ppt\\slides\\x.xml", "a/../../b.xml"])
def test_unsafe_part_names(name: str) -> None:
    with pytest.raises(InvalidInput) as exc:
        PptxPackage(_rezip(decks.deck_basic(), extra={name: b"<x/>"}))
    assert exc.value.code == "unsafe_path"


def test_duplicate_part_names() -> None:
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # zipfile warns about the duplicate name
        data = _rezip(decks.deck_basic(), extra={"ppt/presentation.xml": b"<x/>"})
    with pytest.raises(InvalidInput) as exc:
        PptxPackage(data)
    assert exc.value.code == "duplicate_part"


def test_billion_laughs_is_not_expanded() -> None:
    lol = (
        b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "lollollollollol">'
        + b"".join(
            f'<!ENTITY {chr(98 + i)} "{("&" + chr(97 + i) + ";") * 10}">'.encode() for i in range(8)
        )
        + b"]><l>&i;</l>"
    )
    pkg = PptxPackage(decks.deck_basic())
    pkg.parts["evil.xml"] = lol
    try:
        root = pkg.xml("evil.xml")
    except SlideLegibleError:
        return  # refusing the part is also fine
    assert len("".join(root.itertext())) < 1000


def test_external_entity_in_a_slide_does_not_leak(tmp_path: Path) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP-SECRET-VALUE")
    data = decks.deck_basic()
    original = zipfile.ZipFile(io.BytesIO(data)).read("ppt/slides/slide1.xml")
    doctype = f'<!DOCTYPE p:sld [<!ENTITY x SYSTEM "{secret.as_uri()}">]>'.encode()
    head, body = original.split(b"?>", 1)
    slide = head + b"?>" + doctype + body.replace(b"<a:t>", b"<a:t>&x;", 1)
    try:
        result = _analyze(_rezip(data, replace={"ppt/slides/slide1.xml": slide}))
    except SlideLegibleError:
        return  # refusing the slide is also fine
    report = str(result.report())  # type: ignore[attr-defined]
    assert "TOP-SECRET-VALUE" not in report


@pytest.mark.parametrize(
    "part", ["ppt/slides/slide1.xml", "ppt/presentation.xml", "ppt/slides/_rels/slide1.xml.rels"]
)
def test_malformed_xml_is_a_clean_error(part: str) -> None:
    data = _rezip(decks.deck_basic(), replace={part: b"<not closed"})
    with pytest.raises(SlideLegibleError):
        _analyze(data)


def test_missing_slide_part_is_a_clean_error() -> None:
    src = zipfile.ZipFile(io.BytesIO(decks.deck_basic()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for info in src.infolist():
            if info.filename != "ppt/slides/slide1.xml":
                out.writestr(info.filename, src.read(info))
    with pytest.raises(SlideLegibleError):
        _analyze(buf.getvalue())


def test_truncated_file() -> None:
    data = decks.deck_basic()
    with pytest.raises(InvalidInput):
        _analyze(data[: len(data) // 2])
