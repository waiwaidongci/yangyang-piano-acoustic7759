"""Generate the deterministic synthetic observation batch."""
import numpy as np


def observation(i, rng):
    force, hardness = rng.uniform(-1, 1, 2)
    base = [41, 43, 46, 31, 26]
    left = [15, 12, 14, 8, 6]
    right = [-4, -5, 7, 15, 17]
    return {f"band_{freq}": base[j]+force*left[j]+hardness*right[j]+rng.normal(0, 0.55)
            for j, freq in enumerate((125, 250, 500, 1000, 2000))}


def sample_rows():
    rng = np.random.default_rng(555)
    rows = []
    for i in range(180):
        measurements = observation(i, rng)
        values = {key: value.item() if isinstance(value, np.generic) else value for key, value in measurements.items()}
        rows.append({"id": f"piano-a-{i + 1:03d}", **values})
    return rows
