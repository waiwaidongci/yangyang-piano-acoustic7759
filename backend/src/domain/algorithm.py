"""Compress standardized frequency bands and flag high reconstruction errors."""
import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.domain.numeric import matrix, number


BANDS = ["band_125", "band_250", "band_500", "band_1000", "band_2000"]


def evaluate(rows, params):
    data = matrix(rows, BANDS)
    scale = StandardScaler().fit(data)
    if np.all(scale.var_ < 1e-12):
        raise ValueError("At least one piano frequency band must vary.")
    standardized = scale.transform(data)
    model = PCA(n_components=params.components, svd_solver="full").fit(standardized)
    components = model.transform(standardized)
    reconstructed = model.inverse_transform(components)
    errors = np.linalg.norm(standardized - reconstructed, axis=1)
    cutoff = max(0.05, float(np.quantile(errors, 0.95)))
    return {
        "metrics": {"variance_kept": number(model.explained_variance_ratio_.sum()), "median_error": number(np.median(errors))},
        "diagnostics": {
            "bands": BANDS, "loadings": [list(map(number, axis)) for axis in model.components_],
            "means": list(map(number, scale.mean_)), "scales": list(map(number, scale.scale_)),
        },
        "records": [
            {"id": row["id"], "reconstruction_error": number(error), "first_component": number(score[0]), "review": bool(error > cutoff)}
            for row, error, score in zip(rows, errors, components)
        ],
    }
