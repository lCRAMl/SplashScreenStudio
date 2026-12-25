"""Form der Fläche: flach und Zylinderstück – geprüft an einer unabhängig gerechneten Szene."""

import math

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")

from splash_studio.bake.surface import (  # noqa: E402
    OUTSIDE,
    SurfaceShape,
    SurfaceWarp,
    estimate_focal,
)

FRAME = (640, 480)
FOCAL = 900.0
RADIUS, HEIGHT, PHI = 100.0, 80.0, math.radians(50)        # Schild: 100° Bogen um einen Sockel


def rotation(pitch: float, yaw: float) -> np.ndarray:
    cp, sp, cy, sy = math.cos(pitch), math.sin(pitch), math.cos(yaw), math.sin(yaw)
    rx = np.array([[1, 0, 0], [0, cp, -sp], [0, sp, cp]])
    ry = np.array([[cy, 0, sy], [0, 1, 0], [-sy, 0, cy]])
    return ry @ rx


class Scene:
    """Kamera im Ursprung, Blick +z; Sockel (Zylinder, Achse = y des Schilds) vor ihr, gedreht."""

    def __init__(self, pitch=-0.45, yaw=0.25, distance=600.0, shift=(10.0, 20.0), sign=1.0):
        self.rot = rotation(pitch, yaw)
        self.t = np.array([shift[0], shift[1], distance])
        self.sign = sign
        self.K = np.array([[FOCAL, 0, FRAME[0] / 2], [0, FOCAL, FRAME[1] / 2], [0, 0, 1]])

    def camera(self, u, v):
        theta = (2 * np.asarray(u) - 1) * PHI
        local = np.stack([RADIUS * np.sin(theta), np.asarray(v) * HEIGHT - HEIGHT / 2,
                          -self.sign * RADIUS * np.cos(theta)], axis=-1)
        return local @ self.rot.T + self.t

    def image(self, u, v):
        p = self.camera(u, v) @ self.K.T
        return p[..., :2] / p[..., 2:3]

    def quad(self):
        return self.image(np.array([0, 1, 1, 0.0]), np.array([0, 0, 1, 1.0]))


SIZE = (2 * PHI * RADIUS, HEIGHT)    # abgewickelte Leinwand in denselben Einheiten


def _warp(scene, curvature, focal=FOCAL):
    return SurfaceWarp(scene.quad(), (0, 0), FRAME, SIZE, SurfaceShape(curvature), focal=focal, frame_size=FRAME)


def _grid(n=7):
    u, v = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n))
    return u, v


def test_flat_warp_is_the_homography():
    quad = np.array([(100, 80), (400, 90), (420, 300), (90, 280)], float)
    warp = SurfaceWarp(quad, (50, 40), (500, 400), (300, 200), SurfaceShape(), focal=800, frame_size=FRAME)
    corners = warp.forward(np.array([(0, 0), (300, 0), (300, 200), (0, 200)], float))
    assert np.allclose(corners, quad - (50, 40), atol=1e-3)
    pts = np.array([(10.0, 20.0), (150.0, 99.0)])
    assert np.allclose(warp.inverse(warp.forward(pts)), pts, atol=1e-3)


def test_cylinder_matches_the_true_projection():
    scene = Scene()
    warp = _warp(scene, math.degrees(2 * PHI))
    u, v = _grid()
    expected = scene.image(u, v)
    got = warp.forward(np.stack([u * SIZE[0], v * SIZE[1]], axis=-1))
    assert np.abs(got - expected).max() < 0.05                 # exakt bis auf Rundung
    flat = _warp(scene, 0.0).forward(np.stack([u * SIZE[0], v * SIZE[1]], axis=-1))
    assert np.abs(flat - expected).max() > 3                   # flach läge die Mitte daneben


def test_cylinder_inverse_finds_the_surface_point():
    scene = Scene()
    warp = _warp(scene, math.degrees(2 * PHI))
    u, v = _grid(9)
    canvas = np.stack([u * SIZE[0], v * SIZE[1]], axis=-1)
    back = warp.inverse(warp.forward(canvas))
    assert np.abs(back - canvas).max() < 0.05
    outside = warp.inverse(np.array([[5.0, 5.0]]))             # Bildecke: nicht auf dem Schild
    assert outside[0, 0] == OUTSIDE


def test_hollow_surface():
    scene = Scene(sign=-1.0, pitch=-0.3)
    warp = _warp(scene, -math.degrees(2 * PHI))
    u, v = _grid()
    got = warp.forward(np.stack([u * SIZE[0], v * SIZE[1]], axis=-1))
    assert np.abs(got - scene.image(u, v)).max() < 0.05
    canvas = np.stack([u * SIZE[0], v * SIZE[1]], axis=-1)[1:-1, 1:-1]
    assert np.abs(warp.inverse(warp.forward(canvas)) - canvas).max() < 0.05


def test_focal_length_is_estimated_from_the_corners():
    quads = [Scene(pitch=p, yaw=y).quad() for p, y in [(-0.5, 0.2), (-0.3, -0.35), (0.4, 0.1), (-0.6, 0.45)]]
    assert estimate_focal(quads, FRAME) == pytest.approx(FOCAL, rel=0.05)
    frontal = [Scene(pitch=0.0, yaw=0.0).quad()]
    assert estimate_focal(frontal, FRAME) == pytest.approx(math.hypot(*FRAME))   # nichts messbar: Diagonale


def test_rectify_unrolls_a_curved_plate():
    """Streifen in gleichen Abständen auf dem Schild: abgewickelt wieder gleich breit."""
    scene = Scene()
    w, h = FRAME
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    true_warp = _warp(scene, math.degrees(2 * PHI))
    canvas = true_warp.inverse(np.stack([xs, ys], axis=-1))
    stripes = ((canvas[..., 0] / SIZE[0] * 10).astype(int) % 2).astype(np.float32)
    frame = np.where(canvas[..., 0] > OUTSIDE / 2, 0.2 + 0.6 * stripes, 0).astype(np.float32)

    def profile(curvature):
        warp = _warp(scene, curvature)
        flat = warp.from_crop(frame, (200, 40))
        return (flat[20] > 0.5).astype(int)

    curved, flat = profile(math.degrees(2 * PHI)), profile(0.0)
    edges_curved = np.flatnonzero(np.diff(curved))
    edges_flat = np.flatnonzero(np.diff(flat))
    assert np.ptp(np.diff(edges_curved)) <= 2                 # alle Streifen gleich breit
    assert np.ptp(np.diff(edges_flat)) > np.ptp(np.diff(edges_curved))


def test_shape_settings():
    assert not SurfaceShape().curved
    shape = SurfaceShape.from_dict({"curvature": 100, "focal": 0, "unbekannt": 1})
    assert shape.curved and shape.half_angle == pytest.approx(math.radians(50))
    assert shape.unrolled_aspect(2.0) == pytest.approx(2.0 * math.radians(50) / math.sin(math.radians(50)))
    with pytest.raises(ValueError):
        SurfaceShape(curvature=400)
