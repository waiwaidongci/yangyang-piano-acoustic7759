import numpy as np

from src.domain.algorithm import BANDS


def piano_rows(prefix, n, seed=555, factors=2):
    """Deterministic observations with a controllable intrinsic factor count."""
    rng = np.random.default_rng(seed)
    loadings = np.array([
        [15, -4, 3, 0, 2],
        [12, -5, -2, 3, 1],
        [14, 7, 2, -3, 4],
        [8, 15, -3, 2, -2],
        [6, 17, 2, -2, 3],
    ], dtype=float)[:, :factors]
    base = np.array([41, 43, 46, 31, 26], dtype=float)
    rows = []
    for i in range(n):
        latent = rng.normal(0, 1, factors)
        values = np.clip(base + loadings @ latent + rng.normal(0, 0.55, len(BANDS)), 0, 100)
        rows.append({"id": f"{prefix}-{i + 1:04d}", **{band: float(v) for band, v in zip(BANDS, values)}})
    return rows
