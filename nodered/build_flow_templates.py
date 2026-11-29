"""Extract and rebuild Node-RED Dashboard ui-template sources.

The deployed flow keeps templates inline, while this script makes the HTML,
Vue code and CSS maintainable as normal source files.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parent
FLOW_PATH = ROOT / "smart-attendance-flow.json"
TEMPLATE_DIR = ROOT / "templates"
TEMPLATE_FILES = {
    "sa-dashboard": TEMPLATE_DIR / "attendance-report-frame.html",
    "sa-enrollment": TEMPLATE_DIR / "face-enrollment.html",
}


def read_flow() -> list[dict]:
    return json.loads(FLOW_PATH.read_text(encoding="utf-8"))


def find_templates(flow: list[dict]) -> dict[str, dict]:
    return {
        node_id: next(
            node
            for node in flow
            if node.get("id") == node_id and node.get("type") == "ui-template"
        )
        for node_id in TEMPLATE_FILES
    }


def extract() -> None:
    TEMPLATE_DIR.mkdir(parents=True, exist_ok=True)
    templates = find_templates(read_flow())
    for node_id, path in TEMPLATE_FILES.items():
        path.write_text(templates[node_id]["format"], encoding="utf-8", newline="\n")
        print(f"[EXTRACT] {path.relative_to(ROOT)}")


def build() -> None:
    flow = read_flow()
    templates = find_templates(flow)
    for node_id, path in TEMPLATE_FILES.items():
        if not path.exists():
            raise FileNotFoundError(
                f"Missing template source {path}. Run this script with --extract first."
            )
        templates[node_id]["format"] = path.read_text(encoding="utf-8")

    FLOW_PATH.write_text(
        json.dumps(flow, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"[BUILD] {FLOW_PATH}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--extract",
        action="store_true",
        help="create source HTML files from the current flow templates",
    )
    args = parser.parse_args()
    if args.extract:
        extract()
    else:
        build()


if __name__ == "__main__":
    main()
