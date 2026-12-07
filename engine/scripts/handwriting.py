"""Contextual pencil renderer. Each visible unit is a piece of the notebook with a verified label."""

import math
import random
import re
import unicodedata
from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from model import PROFILE, load_json


DEFAULT_GRAPHITE_STRENGTH = 2.0


@dataclass
class Strip:
    ink: np.ndarray
    top: float
    width: float
    units: list


class Handwriting:
    resolution = 128

    def __init__(self, seed=0, *, graphite_strength=DEFAULT_GRAPHITE_STRENGTH):
        if not math.isfinite(graphite_strength) or graphite_strength <= 0:
            raise ValueError("Graphite strength must be a finite number above zero.")
        self.graphite_strength = graphite_strength
        self.profile = load_json(PROFILE / "profile.json")
        self.atlas = cv2.imread(str(PROFILE / "graphite.png"), cv2.IMREAD_GRAYSCALE)
        self.units = self.profile["units"]
        self.index = defaultdict(list)
        for i, s in enumerate(self.units):
            self.index[s["t"]].append(i)
        self.longest = max(map(len, self.index))
        self.phrases = {s for s in self.index if " " in s}
        self.rng = random.Random(seed)
        self.recent = defaultdict(lambda: deque(maxlen=2))
        self.segmentation = lru_cache(maxsize=5000)(self._segmentation)
        self.metrics = Counter()
        self._make_graphite_palette()

    def _make_graphite_palette(self):
        calibration = self.profile["graphite_tone"]
        knots = np.asarray(calibration["density_rgb_knots"])
        colors = np.column_stack(
            [np.interp(np.arange(256), knots[:, 0], channel) for channel in knots.T[1:]]
        )
        darkest = np.asarray(calibration["ink_rgb"])
        if self.graphite_strength != 1:
            # Scale the measured tone after sampling the strokes. White stays white
            # and the pressure levels follow a smooth curve through the midtones.
            colors = 255 * np.power(colors / 255, self.graphite_strength)
            darkest = 255 * np.power(darkest / 255, self.graphite_strength)
        self._rgb = np.rint(colors).astype(np.uint8)
        # Derive alpha from the selected palette so transparent and opaque strips
        # reproduce the same pencil on white at either output strength.
        channel_range = np.maximum(255 - darkest, np.finfo(float).eps)
        alpha = np.max((255 - colors) / channel_range, axis=1).clip(0, 1)
        alpha = np.rint(255 * alpha).astype(np.uint8)
        rgb = 255 - (255 - colors) * 255 / np.maximum(alpha[:, None], 1)
        self._rgba = np.column_stack(
            (np.rint(rgb).clip(0, 255).astype(np.uint8), alpha)
        )

    def pencil_rgba(self, ink):
        """Color the density mask for transparent placement over a notebook page."""
        return self._rgba[ink]

    def pencil_rgb(self, ink, background=None):
        """Color the density mask on white, or composite over a supplied RGB background."""
        if background is None:
            return self._rgb[ink]
        rgba = self.pencil_rgba(ink)
        alpha = rgba[..., 3:4].astype(float) / 255
        return np.rint(
            rgba[..., :3] * alpha + np.asarray(background) * (1 - alpha)
        ).astype(np.uint8)

    def image(self, i):
        x, y, w, h = self.units[i]["rect"]
        return self.atlas[y : y + h, x : x + w]

    def available(self, text):
        return all(
            c.isspace() or c in self.index for c in unicodedata.normalize("NFC", text)
        )

    def _segmentation(self, token):
        """Prefer entire attested words; use dynamic programming across unseen words."""
        if any(self.units[i]["full"] for i in self.index.get(token, ())):
            return (token,)
        n = len(token)
        costs = [float("inf")] * (n + 1)
        paths = [None] * (n + 1)
        costs[n] = 0
        for a in range(n - 1, -1, -1):
            for b in range(a + 1, min(n, a + self.longest) + 1):
                s = token[a:b]
                options = self.index.get(s)
                if not options:
                    continue
                left = token[a - 1 : a]
                right = token[b : b + 1]
                context = max(
                    int(self.units[i]["left"] == left)
                    + int(self.units[i]["right"] == right)
                    for i in options
                )
                # The largest penalty is breaking a handwritten sequence.
                cost = (
                    costs[b]
                    + 1
                    + 0.13 * (2 - context)
                    - 0.05 * math.log1p(min(8, len(options)))
                )
                if cost < costs[a]:
                    costs[a] = cost
                    paths[a] = (s, b)
        if paths[0] is None:
            raise ValueError(f"Unrepresented token {token!r}")
        parts = []
        j = 0
        while j < n:
            s, j = paths[j]
            parts.append(s)
        return tuple(parts)

    def choose(self, s, left, right, whole, last_source):
        ids = self.index[s]
        whole_ids = [i for i in ids if self.units[i]["full"]] if whole else []
        ids = whole_ids or ids
        w = []
        for i in ids:
            u = self.units[i]
            # One pseudocount per reviewed donor. Context and reuse temper the observed distribution.
            v = (
                (1 + u["support"])
                * (2.1 if u["left"] == left else 1)
                * (2.1 if u["right"] == right else 1)
            )
            if last_source == u["source"]:
                v *= 1.35
            if i in self.recent[s] and len(ids) > 1:
                v *= 0.86
            w.append(v)
        i = self.rng.choices(ids, w, k=1)[0]
        self.recent[s].append(i)
        return i

    def gap(self, pair):
        gaps = self.profile["pair_gaps"].get(pair)
        if not gaps:
            # Back off to the same incoming letter, then to the observed general gap.
            gaps = [
                v
                for p, values in self.profile["pair_gaps"].items()
                if p.endswith(pair[-1:])
                for v in values
            ]
        return self.rng.choice(gaps) if gaps else 0.03

    def chunks(self, text):
        chunks = re.findall(r"\s+|\S+", text)
        i = 0
        while i < len(chunks):
            if i + 2 < len(chunks) and chunks[i + 1] == " ":
                phrase = "".join(chunks[i : i + 3])
                if phrase in self.phrases:
                    # Empirical alternatives allow occasional independent realizations.
                    n = len(self.index[phrase])
                    if self.rng.random() < n / (n + 1):
                        yield phrase
                        i += 3
                        continue
            yield chunks[i]
            i += 1

    def line(self, text):
        res = self.resolution
        cursor = 0.0
        pieces = []
        trace = []
        chunks = list(self.chunks(unicodedata.normalize("NFC", text)))
        for j, tok in enumerate(chunks):
            if tok.isspace():
                gaps = self.profile["word_gaps"]
                if 0 < j < len(chunks) - 1:
                    prev = chunks[j - 1].lower()
                    nxt = chunks[j + 1].lower()
                    contextual = self.profile["context_word_gaps"]
                    gaps = contextual.get(
                        prev + " " + nxt,
                        contextual.get(prev[-1:] + "_" + nxt[:1], gaps),
                    )
                cursor += sum(self.rng.choice(gaps) for _ in tok)
                continue
            last = None
            pos = 0
            for s in self.segmentation(tok):
                end = pos + len(s)
                i = self.choose(
                    s, tok[pos - 1 : pos], tok[end : end + 1], len(s) == len(tok), last
                )
                u = self.units[i]
                last = u["source"]
                if pos:
                    cursor += self.gap(tok[pos - 1 : pos + 1])
                im = self.image(i)
                # Match the source word's optical baseline and body size before joining fragments.
                whole = u["full"] and tok == s
                source_scale = u["opt_scale"] ** (0.54 if whole else 0.85)
                top = (
                    u["top"] - u["offset"] * (0.55 if whole else 0.92)
                ) / source_scale
                if len(s) == 1 and s.isalnum():
                    st = self.profile["characters"][s]
                    lo, med, hi = st["height"]
                    observed = im.shape[0] / u["pitch"] / source_scale
                    # Shrink extreme sizes toward the central observed range.
                    adjusted = min(
                        max(observed, max(lo, med * 0.81)), min(hi, med * 1.23)
                    )
                    source_scale *= observed / max(0.001, adjusted)
                    bottom = (
                        u["top"] + u["opt_bounds"][1] - u["offset"]
                    ) / source_scale
                    anchor = st["bottom"][1]
                    top = (
                        anchor
                        + 0.22 * (bottom - anchor)
                        - u["opt_bounds"][1] / source_scale
                    )
                scale = res / u["pitch"] / source_scale
                w = max(1, round(im.shape[1] * scale))
                h = max(1, round(im.shape[0] * scale))
                tile = cv2.resize(im, (w, h), interpolation=cv2.INTER_CUBIC)
                tile = np.rint(tile * u["density"]).clip(0, 255).astype("uint8")
                pieces.append((round(cursor * res), round(top * res), tile))
                trace.append((s, i))
                self.metrics[
                    "reconstructed"
                    if u.get("origin") == "reconstruction"
                    else "phrase"
                    if " " in s
                    else "whole"
                    if u["full"] and s == tok
                    else "sequence"
                    if len(s) > 1
                    else "single"
                ] += sum(not c.isspace() for c in s)
                cursor += w / res
                pos = end
        if "".join("".join(s.split()) for s, _ in trace) != "".join(
            unicodedata.normalize("NFC", text).split()
        ):
            raise ValueError(
                "The visible unit labels do not reconstruct the input line."
            )
        if not pieces:
            return Strip(np.zeros((1, 1), np.uint8), 0, cursor, trace)
        top = min(y for _, y, _ in pieces)
        bottom = max(y + im.shape[0] for _, y, im in pieces)
        width = max(x + im.shape[1] for x, _, im in pieces)
        ink = np.zeros((bottom - top, width), np.uint8)
        for x, y, im in pieces:
            view = ink[y - top : y - top + im.shape[0], x : x + im.shape[1]]
            np.maximum(view, im, out=view)
        return Strip(ink, top / res, width / res, trace)
