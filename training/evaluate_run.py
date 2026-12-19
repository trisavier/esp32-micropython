"""Evaluate a YuNet checkpoint on a labeled WIDER FACE validation subset.

Reports detection metrics. A classification accuracy is intentionally omitted:
background has no finite count of negative boxes in object detection.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import torch
from torch.utils.data import DataLoader

SOURCE = Path(__file__).resolve().parent / "libfacedetection.train"
sys.path.insert(0, str(SOURCE))

from yunet_train.cli.eval_widerface import collect_predictions  # noqa: E402
from yunet_train.tasks.face import (  # noqa: E402
    WIDERFaceDataset,
    WIDER_VAL_ANN_FILE,
    WIDER_VAL_GT_DIR,
    WIDER_VAL_IMAGE_DIR,
    YuNetPostprocessor,
    build_eval_transforms,
    build_yunet,
    collate_face_samples,
    wider_evaluation,
)


def iou_xyxy(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    if len(b) == 0:
        return np.zeros(0, dtype=np.float32)
    left = np.maximum(a[:2], b[:, :2])
    right = np.minimum(a[2:], b[:, 2:])
    wh = np.maximum(right - left, 0)
    intersection = wh[:, 0] * wh[:, 1]
    area_a = max(float(np.prod(np.maximum(a[2:] - a[:2], 0))), 0)
    area_b = np.prod(np.maximum(b[:, 2:] - b[:, :2], 0), axis=1)
    return intersection / np.maximum(area_a + area_b - intersection, 1e-12)


def score_detections(records, predictions, iou_threshold: float):
    """Greedy one-to-one matching in descending confidence order."""
    all_predictions = []
    ground_truth = {}
    total_gt = 0
    for record in records:
        ground_truth[record.filename] = (record.boxes, record.ignored_boxes)
        total_gt += len(record.boxes)
        key = Path(record.filename)
        boxes = predictions.get(key.parent.as_posix(), {}).get(key.stem)
        if boxes is None:
            continue
        for row in boxes:
            x, y, w, h, score = [float(v) for v in row]
            all_predictions.append((score, record.filename, np.array([x, y, x + w, y + h])))

    all_predictions.sort(key=lambda item: item[0], reverse=True)
    matched = {name: np.zeros(len(boxes), dtype=bool) for name, (boxes, _) in ground_truth.items()}
    scores, tp, fp = [], [], []
    for score, filename, box in all_predictions:
        gt_boxes, ignored_boxes = ground_truth[filename]
        overlaps = iou_xyxy(box, gt_boxes)
        if len(overlaps):
            best = int(np.argmax(overlaps))
            if overlaps[best] >= iou_threshold and not matched[filename][best]:
                matched[filename][best] = True
                scores.append(score)
                tp.append(1)
                fp.append(0)
                continue
        if np.any(iou_xyxy(box, ignored_boxes) >= iou_threshold):
            continue
        scores.append(score)
        tp.append(0)
        fp.append(1)

    return np.asarray(scores), np.asarray(tp), np.asarray(fp), total_gt


def metrics_at_threshold(scores, tp, fp, total_gt, threshold):
    selected = scores >= threshold
    true_positives = int(tp[selected].sum())
    false_positives = int(fp[selected].sum())
    false_negatives = int(total_gt - true_positives)
    precision = true_positives / (true_positives + false_positives) if true_positives + false_positives else 0.0
    recall = true_positives / total_gt if total_gt else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return dict(threshold=float(threshold), tp=true_positives, fp=false_positives,
                fn=false_negatives, precision=precision, recall=recall, f1=f1)


def average_precision(scores, tp, fp, total_gt):
    if not total_gt or not len(scores):
        return 0.0
    recall = np.cumsum(tp) / total_gt
    precision = np.cumsum(tp) / np.maximum(np.cumsum(tp + fp), 1)
    recall = np.r_[0, recall, 1]
    precision = np.r_[0, precision, 0]
    for index in range(len(precision) - 2, -1, -1):
        precision[index] = max(precision[index], precision[index + 1])
    changes = np.flatnonzero(recall[1:] != recall[:-1])
    return float(np.sum((recall[changes + 1] - recall[changes]) * precision[changes + 1]))


def plot_training(work_dir: Path, output_dir: Path):
    datasets = {}
    for name in ("metrics", "val_metrics"):
        path = work_dir / f"{name}.csv"
        if path.exists():
            with path.open(newline="", encoding="utf-8") as handle:
                datasets[name] = list(csv.DictReader(handle))
    if not datasets:
        return
    for columns, filename, title in (
        (("loss",), "loss.png", "Total loss by epoch"),
        (("loss_cls", "loss_bbox", "loss_obj", "loss_kps"), "loss_components.png", "Loss components by epoch"),
        (("lr",), "learning_rate.png", "Learning rate by epoch"),
    ):
        fig, ax = plt.subplots(figsize=(8, 5))
        for name, rows in datasets.items():
            for column in columns:
                ax.plot([int(r["epoch"]) for r in rows], [float(r[column]) for r in rows],
                        marker="o", markersize=3, label=f"{name}:{column}")
        ax.set(xlabel="Epoch", ylabel="Value", title=title)
        ax.grid(alpha=0.25)
        ax.legend()
        fig.tight_layout()
        fig.savefig(output_dir / filename, dpi=160)
        plt.close(fig)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkpoint", type=Path)
    parser.add_argument("--variant", default="yunet_n")
    parser.add_argument("--limit-samples", type=int, default=200)
    parser.add_argument("--sample-seed", type=int, default=43)
    parser.add_argument("--image-size", type=int, default=320)
    parser.add_argument("--img-prefix", type=Path, default=WIDER_VAL_IMAGE_DIR)
    parser.add_argument("--score-threshold", type=float, default=0.02)
    parser.add_argument("--iou-threshold", type=float, default=0.5)
    parser.add_argument("--device", default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--wider-ap", action="store_true", help="Compute official easy/medium/hard AP; requires all validation images.")
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    checkpoint = torch.load(args.checkpoint, map_location="cpu", weights_only=True)
    model = build_yunet(args.variant)
    model.load_state_dict(checkpoint.get("state_dict", checkpoint))
    model.to(args.device).eval()
    dataset = WIDERFaceDataset(WIDER_VAL_ANN_FILE, args.img_prefix,
                               transform=build_eval_transforms(image_size=args.image_size), test_mode=True)
    full_validation_count = len(dataset.records)
    dataset.records = random.Random(args.sample_seed).sample(
        dataset.records, min(args.limit_samples, len(dataset.records)))
    if args.wider_ap and len(dataset.records) != full_validation_count:
        parser.error("--wider-ap requires all validation images; set --limit-samples 3226")
    loader = DataLoader(dataset, batch_size=1, shuffle=False, num_workers=0,
                        collate_fn=collate_face_samples)
    postprocessor = YuNetPostprocessor(score_threshold=args.score_threshold, nms_threshold=0.45)
    predictions = collect_predictions(model, postprocessor, loader, torch.device(args.device))
    scores, tp, fp, total_gt = score_detections(dataset.records, predictions, args.iou_threshold)
    thresholds = np.round(np.arange(0.05, 0.951, 0.05), 2)
    rows = [metrics_at_threshold(scores, tp, fp, total_gt, t) for t in thresholds]
    with (args.output_dir / "detection_metrics.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    fixed = next(row for row in rows if abs(row["threshold"] - 0.5) < 1e-8)
    best = max(rows, key=lambda row: row["f1"])
    summary = dict(checkpoint=str(args.checkpoint), images=len(dataset), ground_truth_faces=total_gt,
                   image_size=args.image_size, iou_threshold=args.iou_threshold,
                   ap50=average_precision(scores, tp, fp, total_gt),
                   fixed_threshold_0_50=fixed, best_f1_on_this_subset=best)
    if args.wider_ap:
        aps = wider_evaluation(predictions, WIDER_VAL_GT_DIR, iou_thresh=args.iou_threshold)
        summary["wider_face_ap"] = aps.as_dict()
    (args.output_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

    fig, ax = plt.subplots(figsize=(7, 5))
    ax.plot([r["recall"] for r in rows], [r["precision"] for r in rows], marker="o")
    ax.set(xlabel="Recall", ylabel="Precision", title="Precision-recall (IoU 0.5)", xlim=(0, 1), ylim=(0, 1))
    ax.grid(alpha=0.25)
    fig.tight_layout()
    fig.savefig(args.output_dir / "precision_recall.png", dpi=160)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(7, 5))
    ax.plot(thresholds, [r["f1"] for r in rows], marker="o", label="F1")
    ax.plot(thresholds, [r["precision"] for r in rows], label="Precision")
    ax.plot(thresholds, [r["recall"] for r in rows], label="Recall")
    ax.set(xlabel="Confidence threshold", ylabel="Score", title="Detection metrics (IoU 0.5)", ylim=(0, 1))
    ax.grid(alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(args.output_dir / "f1_by_threshold.png", dpi=160)
    plt.close(fig)
    if args.work_dir:
        plot_training(args.work_dir, args.output_dir)
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
