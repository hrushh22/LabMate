"""Pure-numpy Isolation Forest anomaly detector and trend estimator.

No scipy, no scikit-learn -- both are unavailable on machines where a
Windows Application Control policy blocks scipy's compiled extensions
(see docs/SWAP_GUIDE.md). Anomalous points are easier to isolate with
random axis-aligned splits, so they end up at shallower average tree
depth; that depth is converted into a 0-1 anomaly score below.
"""

from __future__ import annotations

from typing import Any, Optional

import numpy as np

_EULER_MASCHERONI = 0.5772156649


def _average_path_length(size: int) -> float:
    """Expected path length of an unsuccessful BST search over `size`
    points -- the standard Isolation Forest normalization constant."""
    if size <= 1:
        return 0.0
    return 2.0 * (np.log(size - 1) + _EULER_MASCHERONI) - 2.0 * (size - 1) / size


class SimpleIsolationForest:
    def __init__(
        self,
        n_trees: int = 50,
        sample_size: int = 32,
        contamination: float = 0.1,
        max_depth: int = 8,
        random_state: Optional[int] = None,
    ) -> None:
        self.n_trees = n_trees
        self.sample_size = sample_size
        self.contamination = contamination
        self.max_depth = max_depth
        self._rng = np.random.default_rng(random_state)
        self.trees: list[dict[str, Any]] = []
        self.threshold: Optional[float] = None

    def _build_tree(self, data: np.ndarray, depth: int = 0) -> dict[str, Any]:
        n = len(data)
        if n <= 1 or depth >= self.max_depth:
            return {"type": "leaf", "size": n}

        feature = int(self._rng.integers(data.shape[1]))
        column = data[:, feature]
        minimum, maximum = float(column.min()), float(column.max())
        if minimum == maximum:
            return {"type": "leaf", "size": n}

        split = float(self._rng.uniform(minimum, maximum))
        left = data[column < split]
        right = data[column >= split]
        return {
            "type": "node",
            "feature": feature,
            "split": split,
            "left": self._build_tree(left, depth + 1),
            "right": self._build_tree(right, depth + 1),
        }

    def _path_length(self, x: np.ndarray, node: dict[str, Any], depth: int = 0) -> float:
        if node["type"] == "leaf":
            return depth + _average_path_length(node["size"])
        if x[node["feature"]] < node["split"]:
            return self._path_length(x, node["left"], depth + 1)
        return self._path_length(x, node["right"], depth + 1)

    def fit(self, data: np.ndarray) -> "SimpleIsolationForest":
        data = np.asarray(data, dtype=float)
        n = len(data)
        self.trees = []
        for _ in range(self.n_trees):
            idx = self._rng.choice(n, min(self.sample_size, n), replace=False)
            self.trees.append(self._build_tree(data[idx]))
        scores = np.array([self.score(row) for row in data])
        self.threshold = float(np.percentile(scores, 100 * (1 - self.contamination)))
        return self

    def score(self, x: np.ndarray) -> float:
        """0-1 anomaly score; higher means more anomalous."""
        c = _average_path_length(self.sample_size)
        if c <= 0 or not self.trees:
            return 0.5
        lengths = [self._path_length(x, tree) for tree in self.trees]
        avg = float(np.mean(lengths))
        return float(2.0 ** (-avg / c))

    def predict(self, x: np.ndarray) -> int:
        """-1 for anomaly, 1 for normal."""
        if self.threshold is None:
            return 1
        return -1 if self.score(x) > self.threshold else 1


def linear_trend(x: np.ndarray, y: np.ndarray) -> tuple[float, float]:
    """Manual ordinary-least-squares slope/intercept -- no scipy needed."""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    x_mean, y_mean = x.mean(), y.mean()
    denominator = float(np.sum((x - x_mean) ** 2))
    if denominator == 0.0:
        return 0.0, float(y_mean)
    slope = float(np.sum((x - x_mean) * (y - y_mean)) / denominator)
    intercept = float(y_mean - slope * x_mean)
    return slope, intercept


def minutes_to_threshold(
    timestamps: list[float],
    values: list[float],
    threshold: float,
    *,
    horizon_minutes: float = 60.0,
) -> tuple[Optional[float], float]:
    """Returns (minutes_until_threshold_crossing, rate_per_minute).

    `minutes_until_threshold_crossing` is None when the value is not
    currently rising toward the threshold, or the crossing is further
    away than `horizon_minutes`.
    """
    if len(values) < 5:
        return None, 0.0

    slope, intercept = linear_trend(timestamps, values)
    rate_per_minute = round(slope * 60.0, 2)
    if slope <= 0:
        return None, rate_per_minute

    current_time = timestamps[-1]
    crossing_time = (threshold - intercept) / slope
    minutes_away = (crossing_time - current_time) / 60.0
    if 0 < minutes_away < horizon_minutes:
        return round(minutes_away, 1), rate_per_minute
    return None, rate_per_minute
