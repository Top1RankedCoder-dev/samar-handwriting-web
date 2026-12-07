"""Convert a typed PDF in place geometrically, keeping original text, diagrams and reading order."""

import argparse
import hashlib
import json
import os
import tempfile
from collections import Counter
from pathlib import Path

import cv2
import pymupdf as pdf
from handwriting import DEFAULT_GRAPHITE_STRENGTH, Handwriting
from paper import Paper
from pdf_layout import (
    eligible_runs,
    horizontal_limit,
    inside,
    overlap,
    page_lines,
    protected_regions,
    union,
)


def digest(document):
    return [
        hashlib.sha256(p.get_text("text", sort=False).encode()).hexdigest()
        for p in document
    ]


def paint(page, engine, line, start, end, lines, regions, occupied, paper):
    chars = line.chars[start:end]
    text = line.text[start:end]
    cover = paper.inkbox(union(c["bbox"] for c in chars), line.baseline, line.size)
    pagebox = page.rect
    if not inside(cover, pagebox):
        return "source touches page edge"
    if any(overlap(cover, r) for r, _ in regions):
        return "protected source object"
    # A solid punctuation mark can fill its ink box on an otherwise white page.
    # Check a slightly larger area in that case; protected source graphics were
    # screened separately before this function was called.
    if not paper.white(cover):
        surrounding = (cover + (-2, -2, 2, 2)) & pagebox
        if len(text.strip()) > 1 or not paper.white(surrounding):
            return "nonwhite or dense source region"
    # Compare ink-safe typographic interiors on adjacent lines; tall font metrics can overlap.
    obstacles = [other.inkbox for other in lines if other is not line]
    if start:
        obstacles.append(
            union(c["bbox"] for c in line.chars[:start] if not c["c"].isspace())
        )
    if end < len(line.chars):
        obstacles.append(
            union(c["bbox"] for c in line.chars[end:] if not c["c"].isspace())
        )
    # Cover all glyph bearings when there is enough clearance. Tight rows use the measured ink.
    expanded = union(c["bbox"] for c in chars) + (-0.65, -0.55, 0.65, 0.55)
    if inside(expanded, pagebox) and not any(
        overlap(expanded, r)
        for r in obstacles + occupied + [r for r, _ in regions]
        if not r.is_empty
    ):
        cover = expanded
    # Keep the erasure inside its allocated run at inline symbol boundaries.
    if start:
        cover.x0 = max(cover.x0, chars[0]["bbox"][0])
    if end < len(line.chars):
        cover.x1 = min(cover.x1, chars[-1]["bbox"][2])
    if any(overlap(cover, r) for r in obstacles + occupied if not r.is_empty):
        return "overlapping text or tight leading"
    strip = engine.line(text)
    pitch = line.size * 1.48
    x = chars[0]["bbox"][0]
    base = line.baseline
    limit = horizontal_limit(line, cover, lines, regions, pagebox)
    if end < len(line.chars):
        limit = min(limit, chars[-1]["bbox"][2])
    # Original right margin remains a guide, with up to half an em of tolerance for pencil strokes.
    if end == len(line.chars):
        limit = min(
            limit,
            max(
                line.bbox.x1 + line.size * 0.5,
                pagebox.x1 - min(pagebox.width * 0.075, max(8, x - pagebox.x0)),
            ),
        )
    room = limit - x
    if room <= 0:
        return "insufficient horizontal space"
    pitch = min(pitch, room / max(strip.width, 0.001))
    for obstacle in obstacles + [r for r, _ in regions] + occupied:
        if obstacle.x0 >= x + strip.width * pitch or obstacle.x1 <= x:
            continue
        if obstacle.y1 < base and strip.top < 0:
            pitch = min(pitch, (base - obstacle.y1 - 0.22) / -strip.top)
        below = strip.top + strip.ink.shape[0] / engine.resolution
        if obstacle.y0 > base and below > 0:
            pitch = min(pitch, (obstacle.y0 - base - 0.22) / below)
    if pitch < line.size * 0.94:
        return "insufficient room at readable size"
    target = pdf.Rect(
        x,
        base + strip.top * pitch,
        x + strip.width * pitch,
        base + (strip.top + strip.ink.shape[0] / engine.resolution) * pitch,
    )
    if not inside(target, pagebox) or any(
        overlap(target, r)
        for r in obstacles + [r for r, _ in regions] + occupied
        if not r.is_empty
    ):
        return "would intersect adjacent content"
    # An opaque white PNG marks only the ink strip. The backing masks the source's wider typed run.
    page.draw_rect(cover, color=None, fill=(1, 1, 1), overlay=True)
    ink = strip.ink
    # Sample print-size enlargements smoothly. All fine detail still comes from the notebook.
    pixels = max(ink.shape[1], round(target.width * 450 / 72))
    if pixels > ink.shape[1]:
        factor = pixels / ink.shape[1]
        ink = cv2.resize(ink, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)
    bgr = cv2.cvtColor(engine.pencil_rgb(ink), cv2.COLOR_RGB2BGR)
    ok, png = cv2.imencode(".png", bgr, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    if not ok:
        raise RuntimeError("Could not encode a handwriting strip.")
    page.insert_image(target, stream=png.tobytes(), keep_proportion=False, overlay=True)
    occupied.append(target)
    return None


def convert(source, target, seed=0, report=None, keep_unconverted_prose=False,
            *, graphite_strength=DEFAULT_GRAPHITE_STRENGTH):
    source = Path(source).resolve()
    target = Path(target).resolve()
    if source == target:
        raise ValueError("The input and output must have different paths.")
    target.parent.mkdir(parents=True, exist_ok=True)
    report = Path(report).resolve() if report else target.with_suffix(".report.json")
    if report in (source, target):
        raise ValueError("Choose a separate path for the conversion report.")
    engine = Handwriting(seed, graphite_strength=graphite_strength)
    events = []
    written = 0
    pages = []
    doc = pdf.open(source)
    if not doc.is_pdf or doc.needs_pass:
        raise ValueError("Supply a readable, unlocked PDF.")
    before = digest(doc)
    sampled = Counter()
    for number, page in enumerate(doc, 1):
        lines = page_lines(page)
        regions = protected_regions(page, lines)
        occupied = []
        count = 0
        preserved = 0
        paper = Paper(page) if lines and not page.rotation else None
        for item in lines:
            item.inkbox = (
                paper.inkbox(item.bbox, item.baseline, item.size)
                if paper
                else item.bbox
            )

        def log(reason, text, box, page_number=number):
            events.append(
                {
                    "page": page_number,
                    "reason": reason,
                    "text": text,
                    "box": [round(k, 2) for k in box],
                }
            )

        if not lines:
            log("image-only or blank page", "", page.rect)
        for line in lines:
            if not line.text.strip():
                continue
            reason = line.reason or ("rotated page" if page.rotation else "")
            if not reason:
                reason = next(
                    (why for box, why in reversed(regions) if overlap(box, line.bbox)),
                    "",
                )
            if reason:
                log(reason, line.text, line.bbox)
                preserved += sum(not c.isspace() for c in line.text)
                continue
            if not engine.available(line.text) and not keep_unconverted_prose:
                doc.close()
                raise ValueError(
                    f"Page {number}: missing notebook strokes in {line.text!r}. "
                    "Add source strokes or a reference-based reconstruction."
                )
            runs = eligible_runs(line, engine)
            kept = set(range(len(line.text)))
            for a, b in runs:
                pre = engine.metrics.copy()
                error = paint(page, engine, line, a, b, lines, regions, occupied, paper)
                kept.difference_update(range(a, b))
                if error:
                    if not keep_unconverted_prose:
                        doc.close()
                        raise ValueError(
                            f"Page {number}: could not handwrite {line.text[a:b]!r} ({error})."
                        )
                    log(
                        error, line.text[a:b], union(c["bbox"] for c in line.chars[a:b])
                    )
                    preserved += sum(not c.isspace() for c in line.text[a:b])
                else:
                    sampled.update(engine.metrics - pre)
                    count += sum(not c.isspace() for c in line.text[a:b])
            native = "".join(line.text[j] for j in sorted(kept)).strip()
            if native:
                log("unrepresented source characters or tokens", native, line.bbox)
                preserved += sum(not c.isspace() for c in native)
        if count + preserved != sum(
            not c.isspace() for line in lines for c in line.text
        ):
            raise RuntimeError(f"Source accounting failed on page {number}.")
        pages.append(
            {
                "page": number,
                "handwritten_characters": count,
                "retained_source_characters": preserved,
            }
        )
        written += count
    fd, tmp = tempfile.mkstemp(prefix=".handwriting-", suffix=".pdf", dir=target.parent)
    os.close(fd)
    try:
        doc.save(tmp, deflate=True, garbage=3)
        doc.close()
        with pdf.open(tmp) as check:
            if digest(check) != before:
                raise RuntimeError(
                    "Output text differs from the source. The output was not published."
                )
        result = {
            "input": source.name,
            "output": target.name,
            "seed": seed,
            "pages": pages,
            "handwritten_characters": written,
            "character_source": dict(sampled),
            "graphite_tone": engine.profile["graphite_tone"],
            "graphite_strength": engine.graphite_strength,
            "retained_regions": events,
            "exact_text_readback": True,
            "page_text_sha256": before,
        }
        report.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=report.parent, delete=False) as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            reporttmp = f.name
        os.replace(tmp, target)
        os.replace(reporttmp, report)
        print(
            f"{len(pages)} pages; {written} handwritten characters; {len(events)} retained regions; text verified."
        )
        return result
    finally:
        if not doc.is_closed:
            doc.close()
        Path(tmp).unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("input")
    p.add_argument("output")
    p.add_argument("--seed", type=int, default=0)
    p.add_argument(
        "--graphite-strength", type=float, default=DEFAULT_GRAPHITE_STRENGTH,
        help="Pencil darkness on paper (default %(default)s, 1.0 for the original notebook tone)",
    )
    p.add_argument("--report", type=Path)
    p.add_argument(
        "--keep-unconverted-prose",
        action="store_true",
        help="Preserve and report prose that cannot be drawn in the original geometry",
    )
    args = p.parse_args()
    try:
        convert(
            args.input, args.output, args.seed, args.report, args.keep_unconverted_prose,
            graphite_strength=args.graphite_strength,
        )
    except (ValueError, OSError) as exc:
        p.exit(1, f"Handwriting: {exc}\n")
