"""Minimal multipart JPEG receiver for the Stage 0 camera test."""

from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, UploadFile


app = FastAPI(title="Stage 0 Camera Mock Receiver")

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"


@app.post("/upload-test")
async def upload_test(
    device_id: Annotated[str, Form(...)],
    file: Annotated[UploadFile, File(...)],
) -> dict[str, object]:
    """Accept one JPEG frame and validate its boundary markers."""
    try:
        contents = await file.read()
    finally:
        await file.close()

    if not device_id.strip():
        raise HTTPException(status_code=400, detail="device_id must not be empty")
    if not contents:
        raise HTTPException(status_code=400, detail="JPEG file must not be empty")
    if len(contents) < 4 or not contents.startswith(JPEG_SOI):
        raise HTTPException(status_code=400, detail="Invalid JPEG header; expected FF D8")
    if not contents.endswith(JPEG_EOI):
        raise HTTPException(status_code=400, detail="Invalid JPEG footer; expected FF D9")

    return {
        "success": True,
        "filename": file.filename or "unnamed.jpg",
        "size": len(contents),
    }
