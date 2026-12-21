"""Checks on a corrected package before it is handed to anyone.

The writer only edits a few XML parts. These checks make sure nothing else moved:
the same parts in the same order, untouched parts byte-for-byte identical, no
relationship that points nowhere (unless it already did), and unique shape ids on
edited slides.
"""

from __future__ import annotations

import posixpath
from collections import Counter

from lxml import etree

from ..errors import SlideLegibleError, UnsafeModification
from .package import PptxPackage
from .xml import P, parse_xml


def _source_of(rels_part: str) -> str:
    directory, name = posixpath.split(rels_part)
    return posixpath.join(posixpath.dirname(directory), name.removesuffix(".rels"))


def _broken_relationships(package: PptxPackage) -> set[tuple[str, str]]:
    broken: set[tuple[str, str]] = set()
    for part in package.part_order:
        if not part.endswith(".rels"):
            continue
        source = _source_of(part)
        for rid, (_type, target, external) in package.relationships(source).items():
            if not external and not package.has_part(target):
                broken.add((source, rid))
    return broken


def _duplicate_shape_ids(root: etree._Element) -> set[str]:
    counts = Counter(el.get("id") for el in root.iter(f"{P}cNvPr"))
    return {str(i) for i, n in counts.items() if n > 1}


def validate_export(original: PptxPackage, data: bytes, changed: set[str]) -> PptxPackage:
    """Raise ``UnsafeModification`` if ``data`` differs from ``original`` outside ``changed``."""
    try:
        out = PptxPackage(data)
    except SlideLegibleError as exc:
        raise UnsafeModification(
            "invalid_output", f"The corrected file is not a valid package: {exc.message}"
        ) from exc
    problems: list[str] = []
    if out.part_order != original.part_order:
        problems.append("the list of parts changed")
    for name in original.part_order:
        if name not in out.parts:
            continue
        if name not in changed:
            if out.parts[name] != original.parts[name]:
                problems.append(f"{name} changed unexpectedly")
            continue
        try:
            before, after = parse_xml(original.parts[name]), parse_xml(out.parts[name])
        except etree.XMLSyntaxError:
            problems.append(f"{name} is not well-formed XML")
            continue
        if before.tag != after.tag:
            problems.append(f"{name} has a different root element")
        new_dupes = _duplicate_shape_ids(after) - _duplicate_shape_ids(before)
        if new_dupes:
            problems.append(f"{name} has duplicate shape ids {sorted(new_dupes)}")
    new_broken = _broken_relationships(out) - _broken_relationships(original)
    if new_broken:
        problems.append(f"broken relationships {sorted(new_broken)[:3]}")
    if problems:
        raise UnsafeModification("invalid_output", "; ".join(problems[:5]))
    return out
