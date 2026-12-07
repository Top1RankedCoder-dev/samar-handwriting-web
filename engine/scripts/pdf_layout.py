"""Find prose runs and preserve the source geometry of objects that need their own layout."""

import itertools
import re
import unicodedata
from dataclasses import dataclass

import pymupdf as pdf


@dataclass
class Line:
    text: str
    chars: list
    bbox: pdf.Rect
    size: float
    baseline: float
    block: int
    reason: str = ""


def union(rects):
    result = pdf.Rect()
    for rect in rects:
        result |= pdf.Rect(rect)
    return result


def inside(rect, other):
    return (
        rect.x0 >= other.x0 - 0.01
        and rect.x1 <= other.x1 + 0.01
        and rect.y0 >= other.y0 - 0.01
        and rect.y1 <= other.y1 + 0.01
    )


def overlap(a, b):
    return not (a.x1 <= b.x0 or b.x1 <= a.x0 or a.y1 <= b.y0 or b.y1 <= a.y0)


def page_lines(page):
    # The input's text objects stay intact. Block traversal is used solely for layout.
    data = page.get_text(
        "rawdict", flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES
    )
    lines = []
    for bi, block in enumerate(data["blocks"]):
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["chars"]]
            if not spans:
                continue
            chars = [c for s in spans for c in s["chars"]]
            t = "".join(c["c"] for c in chars)
            box = union(c["bbox"] for c in chars)
            main = max(spans, key=lambda s: len(s["chars"]))
            size = main["size"]
            base = main["origin"][1]
            reason = ""
            if line["dir"][0] < 0.997 or abs(line["dir"][1]) > 0.04:
                reason = "rotated or vertical text"
            elif any(unicodedata.bidirectional(c) in ("R", "AL", "AN") for c in t):
                reason = "bidirectional text"
            elif any(s.get("alpha", 255) < 250 or s["color"] != 0 for s in spans):
                reason = "colored or transparent text"
            elif any(
                re.search(
                    r"(Math|Symbol|Dingbat|CM(MI|SY|EX)|STIX|Zapf|CambriaMath)",
                    s["font"],
                    re.IGNORECASE,
                )
                for s in spans
            ):
                reason = "mathematical or symbolic font"
            elif any(
                abs(s["origin"][1] - base) > 0.19 * size or s["flags"] & 1
                for s in spans
            ):
                reason = "raised, lowered or mixed baselines"
            elif re.search(
                r"[=±×÷∑∫√∞≤≥≈≠∂∇∏∈∉⊂⊃∪∩∝→↔⁰-⁹₀-₉]|[0-9]\s*[+*/^]\s*[0-9]", t
            ):
                reason = "mathematical notation"
            elif any(c["c"] == "\ufffd" for c in chars):
                reason = "undecodable original text"
            lines.append(Line(t, chars, box, size, base, bi, reason))
    return lines


def protected_regions(page, lines):
    regions = [(pdf.Rect(im["bbox"]), "image or scan") for im in page.get_image_info()]
    for a in page.annots() or ():
        regions.append((a.rect, "annotation"))
    for w in page.widgets() or ():
        regions.append((w.rect, "form field"))
    drawings = page.get_drawings()
    for d in drawings:
        box = pdf.Rect(d["rect"])
        # Charts, diagrams, separators and table rules keep their original placement.
        if d.get("fill") in [(1.0, 1.0, 1.0), (1.0,)] and not d.get("color"):
            continue
        regions.append((box + (-0.7, -0.7, 0.7, 0.7), "vector artwork"))
        sloping = any(
            it[0] == "c"
            or (
                it[0] == "l"
                and abs(it[1].x - it[2].x) > 4
                and abs(it[1].y - it[2].y) > 4
            )
            for it in d["items"]
        )
        if sloping and box.width > 40 and box.height > 20:
            regions.append((box + (-24, -16, 24, 25), "diagram and labels"))
    if drawings:
        try:
            tables = page.find_tables(strategy="lines_strict").tables
            regions.extend((pdf.Rect(t.bbox), "table") for t in tables)
        except (ValueError, RuntimeError):
            pass
    # Borderless rows with three or more aligned short cells over at least two baselines.
    rows = []
    for line in sorted(lines, key=lambda k: k.baseline):
        if not rows or abs(rows[-1][0].baseline - line.baseline) > max(
            1, line.size * 0.2
        ):
            rows.append([])
        rows[-1].append(line)

    def anchors(row):
        return sorted(l.bbox.x0 for l in row if len(l.text.strip()) < 48)

    for left, right in itertools.pairwise(rows):
        a = anchors(left)
        b = anchors(right)
        if (
            len(a) >= 3
            and len(b) >= 3
            and right[0].baseline - left[0].baseline < 3 * max(l.size for l in right)
        ) and sum(any(abs(x - y) < 4 for y in b) for x in a) >= 3:
            regions.append((union(l.bbox for l in left + right), "aligned table cells"))
    return regions


def eligible_runs(line, engine):
    """Native-only tokens stay visible in the source, anchoring both neighboring runs."""
    t = line.text
    if engine.available(t):
        start = len(t) - len(t.lstrip())
        end = len(t.rstrip())
        return [(start, end)] if end > start else []
    # Only split on text positions when each extracted item represents one Unicode scalar.
    if any(len(c["c"]) != 1 for c in line.chars):
        return []
    keep = [False] * len(t)
    for m in re.finditer(r"\w+|[^\w\s]", t):
        if not engine.available(m.group()):
            for j in range(m.start(), m.end()):
                keep[j] = True
    runs = []
    for m in re.finditer(r"0+", "".join("1" if k else "0" for k in keep)):
        a, b = m.span()
        while a < b and t[a].isspace():
            a += 1
        while b > a and t[b - 1].isspace():
            b -= 1
        if b > a:
            runs.append((a, b))
    return runs


def horizontal_limit(line, orig, others, regions, page_rect):
    right = page_rect.x1 - 2
    for obstacle in [l.bbox for l in others if l is not line] + [r for r, _ in regions]:
        if (
            obstacle.x0 >= orig.x1 - 0.2
            and obstacle.y0 < orig.y1 - 0.8
            and obstacle.y1 > orig.y0 + 0.8
        ):
            right = min(right, obstacle.x0 - 0.6)
    return right
