"""OV5640 JPEG capture with one checked-out frame and an async lock."""

import gc
import time

try:
    import uasyncio as asyncio
except ImportError:  # Allows host-side contract tests.
    import asyncio

try:
    from machine import Pin
except ImportError:  # Allows host-side contract tests.
    Pin = None

try:
    from camera import Camera, FrameSize, GrabMode, PixelFormat
except ImportError:  # The native module exists only in the camera firmware.
    Camera = None
    FrameSize = None
    GrabMode = None
    PixelFormat = None

from hardware_config import (
    CAMERA_DATA_PINS,
    CAMERA_HREF_PIN,
    CAMERA_PCLK_PIN,
    CAMERA_PWDN_PIN,
    CAMERA_RESET_PIN,
    CAMERA_SIOC_PIN,
    CAMERA_SIOD_PIN,
    CAMERA_VSYNC_PIN,
    CAMERA_XCLK_PIN,
)

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"
CAMERA_XCLK_HZ = 20_000_000
CAMERA_VFLIP = False
CAMERA_HMIRROR = False
CAMERA_JPEG_QUALITY = 92
# The button uploads the same VGA image it draws. Reduce the bytes on Wi-Fi
# without changing the detector's input dimensions or the web capture quality.
CAMERA_LIVE_JPEG_QUALITY = 82
CAMERA_SHARPNESS = 2
CAMERA_CONTRAST = 1
CAMERA_SATURATION = 1
CAMERA_DENOISE = 1
CAMERA_AE_LEVEL = 0
CAMERA_AEC2 = True
CAMERA_AWB_GAIN = True
CAMERA_WARMUP_FRAMES = 2
CAMERA_INIT_RETRIES = 3
CAMERA_INIT_RETRY_DELAY_MS = 200
CAMERA_CAPTURE_RETRIES = 3
CAMERA_CAPTURE_RETRY_DELAY_MS = 40
CAPTURE_MODE_PREVIEW = "preview"
# All capture modes now use VGA (640x480) because OV5640 captures VGA in the
# same ~90 ms as QVGA while giving 4x pixels for web preview and cleaner TFT downscaling.
CAPTURE_MODE_TFT_PREVIEW = "tft_preview"
CAPTURE_MODE_RECOGNITION = "recognition"


def _jpeg_quality(capture_mode):
    if capture_mode == CAPTURE_MODE_TFT_PREVIEW:
        return CAMERA_LIVE_JPEG_QUALITY
    return CAMERA_JPEG_QUALITY


def _sleep_ms(milliseconds):
    if milliseconds <= 0:
        return
    sleep_ms = getattr(time, "sleep_ms", None)
    if sleep_ms is not None:
        sleep_ms(milliseconds)
    else:
        time.sleep(milliseconds / 1000)


def validate_jpeg(frame):
    """Validate one native camera frame without copying the complete JPEG."""
    if frame is None:
        raise ValueError("Camera returned None")
    size = len(frame)
    if size < 4:
        raise ValueError("Camera returned an empty or truncated frame")
    if bytes(frame[:2]) != JPEG_SOI:
        raise ValueError("JPEG SOI marker FF D8 is missing")
    if bytes(frame[-2:]) != JPEG_EOI:
        raise ValueError("JPEG EOI marker FF D9 is missing")
    return size

class CameraHandler:
    """Own the native camera and release every frame in ``finally``."""

    def __init__(self):
        self._camera = None
        self._lock = asyncio.Lock()
        self._capture_mode = None
        self._frame_size = None
        self._xclk_pin = None
        self._xclk_forced_low = False
        # esp_camera_deinit() has not stopped XCLK reliably on every ESP32-S3
        # camera build. Own GPIO15 explicitly while the camera is idle.
        self._force_xclk_low()

    def _force_xclk_low(self):
        """Reclaim GPIO15 after deinit so the OV5640 receives no XCLK."""
        if Pin is None:
            self._xclk_forced_low = False
            return False
        try:
            try:
                self._xclk_pin = Pin(CAMERA_XCLK_PIN, Pin.OUT, value=0)
            except TypeError:
                # Compatibility with older MicroPython Pin constructors.
                self._xclk_pin = Pin(CAMERA_XCLK_PIN, Pin.OUT)
                self._xclk_pin.value(0)
            self._xclk_forced_low = self._xclk_pin.value() == 0
        except Exception as exc:
            self._xclk_pin = None
            self._xclk_forced_low = False
            print("[CAMERA] Could not force XCLK low: {}".format(exc))
        return self._xclk_forced_low

    def _release_xclk_pin(self):
        """Release the idle LOW drive on GPIO15 before LEDC starts XCLK."""
        had_pin = self._xclk_pin is not None or self._xclk_forced_low
        if Pin is not None and had_pin:
            input_mode = getattr(Pin, "IN", None)
            if input_mode is not None:
                try:
                    Pin(CAMERA_XCLK_PIN, input_mode)
                except Exception:
                    pass
        self._xclk_pin = None
        self._xclk_forced_low = False
        if had_pin:
            _sleep_ms(20)

    @staticmethod
    def _mode_spec(capture_mode):
        if capture_mode == CAPTURE_MODE_PREVIEW:
            return FrameSize.VGA, "VGA-PREVIEW"
        if capture_mode == CAPTURE_MODE_TFT_PREVIEW:
            return FrameSize.VGA, "VGA-TFT"
        if capture_mode == CAPTURE_MODE_RECOGNITION:
            return FrameSize.VGA, "VGA"
        raise ValueError("Unknown camera capture mode: {}".format(capture_mode))

    def initialize(self, capture_mode=CAPTURE_MODE_RECOGNITION):
        """Initialize in web-preview VGA, TFT-preview VGA, or recognition VGA."""
        if self._camera is not None:
            return
        if Camera is None:
            raise RuntimeError(
                "Native camera module is unavailable; flash micropython-camera-API"
            )

        initial_frame_size, initial_label = self._mode_spec(capture_mode)
        last_error = None
        camera_instance = None

        for attempt in range(1, CAMERA_INIT_RETRIES + 1):
            # Release the idle GPIO15 LOW drive cleanly before the native driver
            # starts the 20 MHz LEDC clock and probes OV5640 over SCCB.
            self._release_xclk_pin()
            camera_instance = None
            try:
                camera_instance = Camera(
                    data_pins=list(CAMERA_DATA_PINS),
                    vsync_pin=CAMERA_VSYNC_PIN,
                    href_pin=CAMERA_HREF_PIN,
                    sda_pin=CAMERA_SIOD_PIN,
                    scl_pin=CAMERA_SIOC_PIN,
                    pclk_pin=CAMERA_PCLK_PIN,
                    xclk_pin=CAMERA_XCLK_PIN,
                    xclk_freq=CAMERA_XCLK_HZ,
                    powerdown_pin=CAMERA_PWDN_PIN,
                    reset_pin=CAMERA_RESET_PIN,
                    pixel_format=PixelFormat.JPEG,
                    frame_size=initial_frame_size,
                    jpeg_quality=_jpeg_quality(capture_mode),
                    fb_count=1,
                    grab_mode=GrabMode.WHEN_EMPTY,
                )
                sensor_name = camera_instance.get_sensor_name()
                if "OV5640" not in str(sensor_name).upper():
                    raise RuntimeError(
                        "Expected OV5640, camera reports {}".format(sensor_name)
                    )
                # Sensor flip/mirror orientation. When CAMERA_ROTATION_DEG=90 in
                # secrets.py, CAMERA_VFLIP flips left<->right and CAMERA_HMIRROR
                # flips top<->bottom in the rotated portrait image.
                camera_instance.set_vflip(CAMERA_VFLIP)
                camera_instance.set_hmirror(CAMERA_HMIRROR)
                self._apply_sensor_tuning(camera_instance, capture_mode)
                self._discard_warmup_frames(camera_instance)
                last_error = None
                break
            except Exception as exc:
                last_error = exc
                if camera_instance is not None:
                    try:
                        camera_instance.deinit()
                    except Exception:
                        pass
                    camera_instance = None
                self._force_xclk_low()
                gc.collect()
                if attempt < CAMERA_INIT_RETRIES:
                    print(
                        "[CAMERA] Init attempt {}/{} failed ({}); retrying".format(
                            attempt,
                            CAMERA_INIT_RETRIES,
                            exc,
                        )
                    )
                    _sleep_ms(CAMERA_INIT_RETRY_DELAY_MS)

        if last_error is not None or camera_instance is None:
            raise last_error or RuntimeError("Camera initialization failed")

        self._camera = camera_instance
        self._capture_mode = capture_mode
        self._frame_size = initial_frame_size
        print(
            "[CAMERA] OV5640 ready JPEG {} quality={} sharpness={} contrast={} "
            "fb_count=1 vflip={} hmirror={}".format(
                initial_label,
                camera_instance.get_quality(),
                camera_instance.get_sharpness(),
                camera_instance.get_contrast(),
                camera_instance.get_vflip(), camera_instance.get_hmirror()
            )
        )

    @staticmethod
    def _apply_sensor_tuning(camera_instance, capture_mode=CAPTURE_MODE_RECOGNITION):
        """Apply crisp OV5640 sharpness, denoise, and balanced indoor AEC tuning."""
        camera_instance.set_quality(_jpeg_quality(capture_mode))
        camera_instance.set_sharpness(CAMERA_SHARPNESS)
        camera_instance.set_contrast(CAMERA_CONTRAST)
        camera_instance.set_whitebal(True)
        camera_instance.set_awb_gain(CAMERA_AWB_GAIN)
        for method_name, value in (
            ("set_saturation", CAMERA_SATURATION),
            ("set_denoise", CAMERA_DENOISE),
            ("set_ae_level", CAMERA_AE_LEVEL),
            ("set_aec2", CAMERA_AEC2),
            ("set_lenc", True),
            ("set_bpc", True),
            ("set_wpc", True),
            ("set_raw_gma", True),
        ):
            setter = getattr(camera_instance, method_name, None)
            if setter is not None:
                setter(value)

    @staticmethod
    def _discard_warmup_frames(camera_instance, count=CAMERA_WARMUP_FRAMES):
        """Discard initial frames so OV5640 AEC/AWB settle before the first shot."""
        for _ in range(count):
            frame = None
            try:
                frame = camera_instance.capture()
            except Exception:
                pass
            finally:
                if frame is not None:
                    camera_instance.free_buffer()

    def is_active(self):
        """Return whether the native driver/XCLK is currently running."""
        return self._camera is not None

    def is_clock_stopped(self):
        """Return whether idle GPIO15 was explicitly verified LOW."""
        return self._camera is None and self._xclk_forced_low

    def _configure_capture_mode(self, capture_mode):
        """Select the requested web/TFT preview or recognition frame size."""
        if capture_mode == self._capture_mode:
            return
        frame_size, label = self._mode_spec(capture_mode)
        current_frame_size = self._frame_size
        if current_frame_size is None and self._capture_mode is not None:
            current_frame_size, _ = self._mode_spec(self._capture_mode)
        if current_frame_size == frame_size:
            # Avoid a redundant sensor reset/reconfigure when both modes share
            # the exact same hardware resolution (e.g. VGA TFT preview -> VGA recognition).
            if _jpeg_quality(capture_mode) != _jpeg_quality(self._capture_mode):
                self._camera.set_quality(_jpeg_quality(capture_mode))
            self._capture_mode = capture_mode
            self._frame_size = frame_size
            return

        # v0.5.0 reliably applies a runtime size change when the legacy setter
        # is followed by reconfigure(). Reapply orientation after the restart.
        self._camera.set_frame_size(frame_size)
        self._camera.reconfigure()
        self._camera.set_vflip(CAMERA_VFLIP)
        self._camera.set_hmirror(CAMERA_HMIRROR)
        self._apply_sensor_tuning(self._camera, capture_mode)
        self._discard_warmup_frames(self._camera)
        self._capture_mode = capture_mode
        self._frame_size = frame_size
        print(
            "[CAMERA] mode={} {}x{}".format(
                label,
                self._camera.get_pixel_width(),
                self._camera.get_pixel_height(),
            )
        )

    async def prepare(self, capture_mode):
        """Power up once and select a capture mode for an operator session."""
        await self._lock.acquire()
        try:
            if self._camera is None:
                self.initialize(capture_mode)
            self._configure_capture_mode(capture_mode)
        finally:
            self._lock.release()

    async def shutdown(self):
        """Wait for an in-flight frame, then stop XCLK and the camera driver."""
        await self._lock.acquire()
        try:
            self.deinitialize()
            gc.collect()
        finally:
            self._lock.release()

    async def process_frame(self, processor, capture_mode=None):
        """Capture once, await ``processor(frame, size)``, then always free it."""
        if self._camera is None:
            raise RuntimeError("Camera is not initialized")

        await self._lock.acquire()
        frame = None
        is_live_preview = (capture_mode or self._capture_mode) == CAPTURE_MODE_TFT_PREVIEW
        try:
            if self._camera is None:
                self.initialize(capture_mode or CAPTURE_MODE_RECOGNITION)
            if capture_mode is not None:
                self._configure_capture_mode(capture_mode)
            size = 0
            for attempt in range(1, CAMERA_CAPTURE_RETRIES + 1):
                try:
                    frame = self._camera.capture()
                    size = validate_jpeg(frame)
                    break
                except (OSError, ValueError) as exc:
                    if frame is not None:
                        frame = None
                        self._camera.free_buffer()
                    if attempt >= CAMERA_CAPTURE_RETRIES:
                        raise
                    print(
                        "[CAMERA] Capture retry {}/{}: {}".format(
                            attempt,
                            CAMERA_CAPTURE_RETRIES,
                            exc,
                        )
                    )
                    _sleep_ms(CAMERA_CAPTURE_RETRY_DELAY_MS)
            if not is_live_preview:
                print("[CAMERA] Captured size={} JPEG=OK".format(size))
            return await processor(frame, size)
        finally:
            try:
                if frame is not None:
                    self._camera.free_buffer()
                    if not is_live_preview:
                        print("[CAMERA] Frame released")
                frame = None
                if not is_live_preview:
                    gc.collect()
            finally:
                # GPIO2 reset and shutdown must work even if the driver fails.
                self._lock.release()

    def deinitialize(self):
        """Release the native driver and explicitly stop ESP32-S3 XCLK."""
        deinit_error = None
        if self._camera is not None:
            try:
                self._camera.deinit()
            except Exception as exc:
                deinit_error = exc
            finally:
                self._camera = None
                self._capture_mode = None
                self._frame_size = None

        clock_stopped = self._force_xclk_low()
        print(
            "[CAMERA] Deinitialized; XCLK={}".format(
                "LOW" if clock_stopped else "UNKNOWN"
            )
        )
        if deinit_error is not None:
            raise deinit_error
