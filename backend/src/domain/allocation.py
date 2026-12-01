"""Shared return-quota allocation across piano rooms.

A transmission shift owns one shared quota. Every room pays
``key_count * components`` against it. Each room validates the compression on
held-out hammer strikes and must keep at least the project handoff threshold.
Within the remaining budget the solver raises the weakest room's explained
variance (max-min fairness) while leaving collected rooms untouched.
"""
import numpy as np
from sklearn.decomposition import PCA
from sklearn.preprocessing import StandardScaler

from src.domain.algorithm import BANDS
from src.domain.numeric import matrix, number


SPLIT_SEED = 20261201
HOLD_OUT_FRACTION = 0.25
MIN_TRAIN_ROWS = 8
MIN_HELD_OUT_ROWS = 4
MAX_COMPONENTS = 5


class AllocationError(ValueError):
    """A room cannot be admitted under the current shift budget or gate."""


class QualityUnattainable(AllocationError):
    def __init__(self, label):
        super().__init__(f"Room {label} cannot reach the variance gate even at {MAX_COMPONENTS} components.")
        self.label = label


class QuotaExhausted(AllocationError):
    def __init__(self, required, remaining):
        super().__init__(f"Need {required} quota units but only {remaining} remain.")
        self.required = required
        self.remaining = remaining


def _split_rows(rows):
    """Deterministic train / held-out split independent of input ordering."""
    ordered = sorted(rows, key=lambda row: row["id"])
    if len(ordered) < MIN_TRAIN_ROWS + MIN_HELD_OUT_ROWS:
        raise AllocationError(
            f"A room needs at least {MIN_TRAIN_ROWS + MIN_HELD_OUT_ROWS} observations "
            "to fit and hold out strikes for validation."
        )
    rng = np.random.default_rng(SPLIT_SEED)
    permutation = rng.permutation(len(ordered))
    held_count = max(MIN_HELD_OUT_ROWS, int(round(len(ordered) * HOLD_OUT_FRACTION)))
    held = {int(index) for index in permutation[:held_count]}
    train = [row for position, row in enumerate(ordered) if position not in held]
    hold = [row for position, row in enumerate(ordered) if position in held]
    return train, hold


def option_curve(rows):
    """Held-out explained variance for every component count 1..MAX.

    A single full-rank PCA is fit on the training strikes; each level keeps the
    first ``k`` eigenvectors and reconstructs the held-out strikes. The retained
    variance is ``1 - SSE/SST`` on the standardized held-out records.
    """
    train, hold = _split_rows(rows)
    train_data = matrix(train, BANDS)
    held_data = matrix(hold, BANDS)
    scaler = StandardScaler().fit(train_data)
    if np.all(scaler.var_ < 1e-12):
        raise AllocationError("At least one piano frequency band must vary.")
    standardized_train = scaler.transform(train_data)
    standardized_hold = scaler.transform(held_data)
    full = PCA(n_components=MAX_COMPONENTS, svd_solver="full").fit(standardized_train)
    centered_hold = standardized_hold - full.mean_
    total = float(np.sum(centered_hold ** 2))
    if total <= 1e-12:
        raise AllocationError("Held-out strikes carry no variance to explain.")
    curve = []
    for k in range(1, MAX_COMPONENTS + 1):
        axes = full.components_[:k]
        scores = centered_hold @ axes.T
        reconstructed = scores @ axes + full.mean_
        residual = float(np.sum((standardized_hold - reconstructed) ** 2))
        curve.append({"components": k, "variance_kept": number(1.0 - residual / total)})
    return curve


def _variance(curve, components):
    return next(option["variance_kept"] for option in curve if option["components"] == components)


def solve(candidates, fixed_cost, quota, threshold):
    """Pick components for every rearrangeable room.

    ``candidates`` maps label to ``{"key_count", "curve"}`` for rooms that may
    still be rearranged. ``fixed_cost`` is the immutable cost of collected rooms.
    Returns ``{label: components}`` or raises an AllocationError.
    """
    remaining = quota - fixed_cost
    if remaining < 0:
        raise QuotaExhausted(fixed_cost - quota, 0)
    assignment = {}
    for label, item in candidates.items():
        curve = item["curve"]
        feasible = [option for option in curve if option["variance_kept"] >= threshold]
        if not feasible:
            raise QualityUnattainable(label)
        assignment[label] = feasible[0]["components"]

    def cost(label):
        return candidates[label]["key_count"] * assignment[label]

    base_cost = sum(cost(label) for label in candidates)
    if base_cost > remaining:
        raise QuotaExhausted(base_cost, remaining)
    slack = remaining - base_cost

    # Greedy max-min: raise the currently weakest room whenever the next
    # component strictly improves it and the step fits in the slack.
    while True:
        best = None
        for label in sorted(candidates):
            current = assignment[label]
            if current >= MAX_COMPONENTS:
                continue
            current_variance = _variance(candidates[label]["curve"], current)
            next_variance = _variance(candidates[label]["curve"], current + 1)
            if next_variance <= current_variance:
                continue
            step_cost = candidates[label]["key_count"]
            if step_cost > slack:
                continue
            choice = (current_variance, step_cost, label)
            if best is None or choice < best:
                best = choice
        if best is None:
            break
        _, step_cost, label = best
        assignment[label] += 1
        slack -= step_cost
    return assignment
