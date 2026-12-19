"""Plot baseline and fine-tuned detection scores from evaluate_run.py summaries."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("trained", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--wider-output", type=Path)
    args = parser.parse_args()
    baseline = json.loads(args.baseline.read_text(encoding="utf-8"))
    trained = json.loads(args.trained.read_text(encoding="utf-8"))
    for field in ("images", "ground_truth_faces", "image_size", "iou_threshold"):
        if baseline[field] != trained[field]:
            raise ValueError(f"Cannot compare runs with different {field}")

    names = ["AP50", "Precision@0.5", "Recall@0.5", "F1@0.5"]
    def values(data):
        fixed = data["fixed_threshold_0_50"]
        return [data["ap50"], fixed["precision"], fixed["recall"], fixed["f1"]]

    x = np.arange(len(names))
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.bar(x - 0.18, values(baseline), width=0.36, label="Released checkpoint")
    ax.bar(x + 0.18, values(trained), width=0.36, label="Fine-tuned checkpoint")
    ax.set_xticks(x, names)
    ax.set_ylim(0, 1)
    ax.set_ylabel("Score")
    ax.set_title(f"YuNet comparison on {baseline['images']} WIDER FACE validation images ({baseline['image_size']} px)")
    ax.legend()
    ax.grid(axis="y", alpha=0.2)
    fig.tight_layout()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(args.output, dpi=160)
    plt.close(fig)
    print(args.output)

    if args.wider_output:
        if "wider_face_ap" not in baseline or "wider_face_ap" not in trained:
            raise ValueError("Both summaries must contain wider_face_ap")
        groups = ("easy", "medium", "hard")
        x = np.arange(len(groups))
        fig, ax = plt.subplots(figsize=(8, 5))
        ax.bar(x - 0.18, [baseline["wider_face_ap"][key] for key in groups],
               width=0.36, label="Released checkpoint")
        ax.bar(x + 0.18, [trained["wider_face_ap"][key] for key in groups],
               width=0.36, label="Fine-tuned checkpoint")
        ax.set_xticks(x, [key.title() for key in groups])
        ax.set_ylim(0, 1)
        ax.set_ylabel("Average precision")
        ax.set_title(f"WIDER FACE AP on {baseline['images']} validation images ({baseline['image_size']} px)")
        ax.legend()
        ax.grid(axis="y", alpha=0.2)
        fig.tight_layout()
        args.wider_output.parent.mkdir(parents=True, exist_ok=True)
        fig.savefig(args.wider_output, dpi=160)
        plt.close(fig)
        print(args.wider_output)


if __name__ == "__main__":
    main()
