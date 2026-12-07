"""Find the source ink within a typographic box, including densely set consecutive lines."""

import math

import numpy as np
import pymupdf as pdf


class Paper:
    def __init__(self, page):
        self.factor = min(3.5, 2800 / max(page.rect.width, page.rect.height))
        pix = page.get_pixmap(
            matrix=pdf.Matrix(self.factor, self.factor),
            colorspace=pdf.csGRAY,
            alpha=False,
            annots=False,
        )
        self.gray = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width)
        self.x = pix.x
        self.y = pix.y

    def inkbox(self, typographic, baseline, size):
        f = self.factor
        x0 = max(0, math.floor((typographic.x0 - 0.55) * f) - self.x)
        x1 = min(self.gray.shape[1], math.ceil((typographic.x1 + 0.55) * f) - self.x)
        y0 = max(
            0, math.floor(min(typographic.y0, baseline - 1.22 * size) * f) - self.y
        )
        y1 = min(
            self.gray.shape[0],
            math.ceil(max(typographic.y1, baseline + 0.41 * size) * f) - self.y,
        )
        if x0 >= x1 or y0 >= y1:
            return typographic
        dark = self.gray[y0:y1, x0:x1] < 250
        occupied = dark.any(1)
        heights = (np.arange(y0, y1) + self.y + 0.5) / f

        def separator(ideal, lower, upper):
            choices = np.flatnonzero(~occupied & (heights > lower) & (heights < upper))
            return (
                int(choices[np.argmin(abs(heights[choices] - ideal))])
                if len(choices)
                else None
            )

        top = separator(
            baseline - 0.95 * size, baseline - 1.28 * size, baseline - 0.77 * size
        )
        bottom = separator(
            baseline + 0.255 * size, baseline + 0.17 * size, baseline + 0.44 * size
        )
        if top is None or bottom is None or bottom <= top:
            return typographic
        ink = dark[top : bottom + 1]
        ys, xs = np.where(ink)
        if not len(xs):
            return typographic
        return pdf.Rect(
            (x0 + xs.min() + self.x) / f - 0.12,
            (y0 + top + ys.min() + self.y) / f - 0.12,
            (x0 + xs.max() + 1 + self.x) / f + 0.12,
            (y0 + top + ys.max() + 1 + self.y) / f + 0.12,
        )

    def white(self, rect):
        f = self.factor
        x0 = max(0, int(rect.x0 * f) - self.x)
        x1 = max(x0 + 1, math.ceil(rect.x1 * f) - self.x)
        y0 = max(0, int(rect.y0 * f) - self.y)
        y1 = max(y0 + 1, math.ceil(rect.y1 * f) - self.y)
        area = self.gray[y0:y1, x0:x1]
        return area.size > 0 and (area >= 249).mean() > 0.43
