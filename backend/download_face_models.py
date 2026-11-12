"""Download and verify the OpenCV Zoo models required by Stage 6."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
from urllib.request import urlopen


PROJECT_ROOT = Path(__file__).resolve().parent.parent
MODEL_DIRECTORY = PROJECT_ROOT / "backend" / "models"


@dataclass(frozen=True, slots=True)
class ModelDownload:
    filename: str
    url: str
    sha256: str


MODELS = (
    ModelDownload(
        filename="face_detection_yunet_2023mar.onnx",
        url=(
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
            "main/models/face_detection_yunet/"
            "face_detection_yunet_2023mar.onnx"
        ),
        sha256="8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    ),
    ModelDownload(
        filename="face_recognition_sface_2021dec.onnx",
        url=(
            "https://media.githubusercontent.com/media/opencv/opencv_zoo/"
            "main/models/face_recognition_sface/"
            "face_recognition_sface_2021dec.onnx"
        ),
        sha256="0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
    ),
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file_handle:
        for chunk in iter(lambda: file_handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_model(model: ModelDownload) -> Path:
    """Download one model atomically and reject unexpected content."""
    MODEL_DIRECTORY.mkdir(parents=True, exist_ok=True)
    destination = MODEL_DIRECTORY / model.filename
    if destination.is_file() and _sha256(destination) == model.sha256:
        print(f"[OK] {model.filename} already verified")
        return destination

    temporary = destination.with_suffix(destination.suffix + ".part")
    if temporary.exists():
        temporary.unlink()
    try:
        print(f"[DOWNLOAD] {model.filename}")
        with urlopen(model.url, timeout=60) as response, temporary.open("wb") as output:
            while chunk := response.read(1024 * 1024):
                output.write(chunk)
        actual_hash = _sha256(temporary)
        if actual_hash != model.sha256:
            raise RuntimeError(
                f"SHA-256 mismatch for {model.filename}: {actual_hash}"
            )
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink()

    print(f"[OK] {model.filename} SHA-256 verified")
    return destination


def main() -> None:
    for model in MODELS:
        download_model(model)
    print(f"[RESULT] FACE_MODELS_READY={len(MODELS)}/{len(MODELS)}")


if __name__ == "__main__":
    main()
