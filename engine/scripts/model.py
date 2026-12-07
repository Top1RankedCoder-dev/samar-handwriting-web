"""Shared profile paths and grayscale shape measurements. Coordinates use one notebook rule interval."""

import json
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "assets/dataset"
PROFILE = ROOT / "assets/profile"


def load_json(path):
    return json.loads(path.read_text())


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def quantiles(values):
    return (
        [round(float(x), 4) for x in np.percentile(values, [10, 50, 90])]
        if len(values)
        else []
    )


def bounds(image, threshold=25):
    ys, xs = np.where(image > threshold)
    if not len(xs):
        return None
    return int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)


def descriptor(image):
    """A small density map for comparing the visible shapes of the same character."""
    image = cv2.resize(image, (16, 20), interpolation=cv2.INTER_AREA).astype("float32")
    image = cv2.GaussianBlur(image, (3, 3), 0.65)
    return image / max(1.0, float(np.linalg.norm(image)))


def outline_curvature(contours, pitch):
    """Absolute turning per unit arc length at a fixed rule-relative sampling scale."""
    total_turn = total_length = 0.0
    for contour in contours:
        points = contour[:, 0, :].astype(float)
        if len(points) < 4:
            continue
        points = np.vstack((points, points[0]))
        arc = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(points, axis=0), axis=1))]
        count = round(arc[-1] / (0.05 * pitch))
        if count < 8:
            continue
        locations = np.linspace(0.0, arc[-1], count, endpoint=False)
        path = np.column_stack(
            [np.interp(locations, arc, points[:, k]) for k in (0, 1)]
        )
        path = (np.roll(path, 1, axis=0) + 2 * path + np.roll(path, -1, axis=0)) / 4
        steps = np.roll(path, -1, axis=0) - path
        theta = np.arctan2(steps[:, 1], steps[:, 0])
        delta = np.roll(theta, -1) - theta
        total_turn += abs(np.arctan2(np.sin(delta), np.cos(delta))).sum()
        total_length += np.linalg.norm(steps, axis=1).sum()
    return float(pitch * total_turn / total_length) if total_length else 0.0


def shape_metrics(im, pitch):
    binary = (im > max(30, np.percentile(im[im > 10], 30))).astype("uint8")
    padded = cv2.copyMakeBorder(binary, 2, 2, 2, 2, cv2.BORDER_CONSTANT)
    dist = cv2.distanceTransform(padded, cv2.DIST_L2, 5)
    ridge = (dist >= cv2.dilate(dist, np.ones((3, 3), np.uint8)) - 0.05) & (dist > 0)
    thickness = float(2 * np.median(dist[ridge]) / pitch) if ridge.any() else 0.0
    contours, _ = cv2.findContours(padded, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    perimeter = sum(cv2.arcLength(c, True) for c in contours)
    area = max(1, int(binary.sum()))
    # A slant proxy from predominantly vertical edges. Diagonals and bowls contribute too.
    smooth = cv2.GaussianBlur(im.astype("float32"), (3, 3), 0.8)
    dx = cv2.Sobel(smooth, cv2.CV_32F, 1, 0)
    dy = cv2.Sobel(smooth, cv2.CV_32F, 0, 1)
    vertical = (abs(dx) > 48) & (abs(dy) < 0.67 * abs(dx))
    angle = (
        float(np.degrees(np.median(np.arctan(dy[vertical] / dx[vertical]))))
        if vertical.any()
        else 0.0
    )
    return {
        "stroke": thickness,
        "outline_curvature": outline_curvature(contours, pitch),
        "slant_deg": angle,
        "contour_complexity": float(perimeter**2 / (4 * np.pi * area)),
    }
