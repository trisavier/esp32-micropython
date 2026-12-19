from types import SimpleNamespace

import numpy as np

from evaluate_run import average_precision, metrics_at_threshold, score_detections


def test_one_to_one_matching_counts_duplicates_as_false_positives():
    record = SimpleNamespace(
        filename="event/image.jpg",
        boxes=np.array([[0, 0, 10, 10]], dtype=np.float32),
        ignored_boxes=np.zeros((0, 4), dtype=np.float32),
    )
    predictions = {"event": {"image": np.array([
        [0, 0, 10, 10, 0.9],
        [0, 0, 10, 10, 0.8],
        [20, 20, 5, 5, 0.7],
    ], dtype=np.float32)}}
    scores, tp, fp, total = score_detections([record], predictions, 0.5)
    assert total == 1
    assert tp.tolist() == [1, 0, 0]
    assert fp.tolist() == [0, 1, 1]
    fixed = metrics_at_threshold(scores, tp, fp, total, 0.5)
    assert (fixed["tp"], fixed["fp"], fixed["fn"]) == (1, 2, 0)
    assert abs(fixed["f1"] - 0.5) < 1e-12
    assert abs(average_precision(scores, tp, fp, total) - 1.0) < 1e-12


def test_ignored_ground_truth_does_not_create_false_positive():
    record = SimpleNamespace(
        filename="event/image.jpg",
        boxes=np.array([[0, 0, 10, 10]], dtype=np.float32),
        ignored_boxes=np.array([[20, 20, 30, 30]], dtype=np.float32),
    )
    predictions = {"event": {"image": np.array([
        [20, 20, 10, 10, 0.9],
        [0, 0, 10, 10, 0.8],
    ], dtype=np.float32)}}
    scores, tp, fp, total = score_detections([record], predictions, 0.5)
    assert total == 1
    assert scores.tolist() == [np.float32(0.8).item()]
    assert tp.tolist() == [1]
    assert fp.tolist() == [0]
