"""Stage 0 hardware test for ESP32-S3-CAM N16R8 and OV5640.

Required firmware: micropython-camera-API for ESP32_GENERIC_S3-SPIRAM_OCT.
The test keeps only one camera frame checked out at a time and never uses SD.
"""

import gc
import os
import socket
import sys
import time

import esp
import esp32
import network
import camera
from camera import Camera, FrameSize, GrabMode, PixelFormat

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
from secrets import SERVER_URL, WIFI_PASSWORD, WIFI_SSID


DEVICE_ID = "esp32-s3-cam-01"
CAPTURE_COUNT = 100
UPLOAD_COUNT = 20
WIFI_TIMEOUT_SECONDS = 20
HTTP_TIMEOUT_SECONDS = 15

EXPECTED_FLASH_BYTES = 16 * 1024 * 1024
MIN_EXPECTED_HEAP_BYTES = 4 * 1024 * 1024

JPEG_SOI = b"\xff\xd8"
JPEG_EOI = b"\xff\xd9"

CAMERA_XCLK_HZ = 20_000_000

def _print_exception(exc):
    print("[FAIL] {}: {}".format(type(exc).__name__, exc))
    try:
        sys.print_exception(exc)
    except AttributeError:
        pass

def _heap_free(label):
    gc.collect()
    free_bytes = gc.mem_free()
    allocated_bytes = gc.mem_alloc()
    print(
        "[MEM] {} free={} allocated={} total={}".format(
            label, free_bytes, allocated_bytes, free_bytes + allocated_bytes
        )
    )
    return free_bytes

def _print_and_validate_platform():
    gc.collect()
    flash_bytes = esp.flash_size()
    python_heap_bytes = gc.mem_free() + gc.mem_alloc()
    idf_regions = esp32.idf_heap_info(esp32.HEAP_DATA)
    idf_heap_bytes = sum(region[0] for region in idf_regions)

    print("[INFO] uname={}".format(os.uname()))
    version_function = getattr(camera, "Version", None)
    camera_api_version = version_function() if version_function else "unavailable"
    print("[INFO] camera_api_version={}".format(camera_api_version))
    print("[INFO] flash_bytes={}".format(flash_bytes))
    print("[INFO] python_heap_bytes={}".format(python_heap_bytes))
    print("[INFO] idf_heap_data_bytes={}".format(idf_heap_bytes))
    print("[INFO] idf_heap_regions={}".format(idf_regions))

    if flash_bytes != EXPECTED_FLASH_BYTES:
        raise RuntimeError(
            "Expected 16 MiB flash, firmware reports {} bytes".format(flash_bytes)
        )
    if python_heap_bytes < MIN_EXPECTED_HEAP_BYTES:
        raise RuntimeError(
            "Python heap is too small for an 8 MiB PSRAM build: {} bytes".format(
                python_heap_bytes
            )
        )

    print(
        "[INFO] PSRAM sanity check passed; confirm the 8 MiB Octal PSRAM line "
        "in the complete boot log"
    )

def _create_camera():
    print("[INFO] Initializing OV5640 for JPEG VGA with fixed project pinout")
    cam = Camera(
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
        frame_size=FrameSize.VGA,
        jpeg_quality=85,
        fb_count=1,
        grab_mode=GrabMode.WHEN_EMPTY,
    )
    try:
        sensor_name = cam.get_sensor_name()
        print("[INFO] camera_sensor={}".format(sensor_name))
        if "OV5640" not in str(sensor_name).upper():
            raise RuntimeError("Expected OV5640, camera reports {}".format(sensor_name))
    except Exception:
        cam.deinit()
        raise
    print("[INFO] Camera initialized and OV5640 confirmed")
    return cam

def _validate_jpeg(frame):
    if frame is None:
        raise ValueError("Camera returned None")
    size = len(frame)
    if size < 4:
        raise ValueError("Camera returned an empty or truncated frame")
    # The camera API returns a signed-byte memoryview on some releases, so
    # indexing FF/D8 yields -1/-40. Convert only the two marker slices to bytes
    # to keep validation portable without copying the complete JPEG frame.
    if bytes(frame[:2]) != JPEG_SOI:
        raise ValueError("JPEG SOI marker FF D8 is missing")
    if bytes(frame[-2:]) != JPEG_EOI:
        raise ValueError("JPEG EOI marker FF D9 is missing")
    return size

def _free_frame(cam, frame):
    if frame is not None:
        cam.free_buffer()

def capture_100(cam):
    memory_samples = [0] * (CAPTURE_COUNT // 10)

    for index in range(1, CAPTURE_COUNT + 1):
        frame = None
        try:
            frame = cam.capture()
            size = _validate_jpeg(frame)
            print("[CAPTURE] {}/{} size={} bytes JPEG=OK".format(index, CAPTURE_COUNT, size))
        except Exception as exc:
            raise RuntimeError("Capture {}/{} failed: {}".format(index, CAPTURE_COUNT, exc))
        finally:
            _free_frame(cam, frame)
            frame = None

        if index % 10 == 0:
            memory_samples[(index // 10) - 1] = _heap_free(
                "after capture {}/{}".format(index, CAPTURE_COUNT)
            )

    continuously_decreasing = all(
        memory_samples[position] < memory_samples[position - 1]
        for position in range(1, len(memory_samples))
    )
    print("[MEM] capture_samples={}".format(memory_samples))
    if continuously_decreasing:
        raise MemoryError("gc.mem_free() decreased at every 10-frame sample")

    print("[RESULT] CAPTURE=100/100")

def _station_interface():
    station_id = getattr(network, "STA_IF", None)
    if station_id is None:
        station_id = network.WLAN.IF_STA
    return network.WLAN(station_id)

def _wait_for_connection(wlan, timeout_seconds):
    deadline = time.ticks_add(time.ticks_ms(), timeout_seconds * 1000)
    while not wlan.isconnected():
        if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
            raise OSError("Wi-Fi connection timed out after {} seconds".format(timeout_seconds))
        time.sleep_ms(200)

def connect_wifi(wlan):
    wlan.active(True)
    if not wlan.isconnected():
        print("[WIFI] Connecting to SSID={!r}".format(WIFI_SSID))
        wlan.connect(WIFI_SSID, WIFI_PASSWORD)
        _wait_for_connection(wlan, WIFI_TIMEOUT_SECONDS)
    print("[WIFI] Connected ip={}".format(wlan.ifconfig()[0]))

def verify_wifi_reconnect(wlan):
    print("[WIFI] Starting forced disconnect/reconnect check")
    wlan.disconnect()

    deadline = time.ticks_add(time.ticks_ms(), 5_000)
    while wlan.isconnected() and time.ticks_diff(deadline, time.ticks_ms()) > 0:
        time.sleep_ms(100)
    if wlan.isconnected():
        raise OSError("Wi-Fi did not disconnect during reconnect test")

    wlan.connect(WIFI_SSID, WIFI_PASSWORD)
    _wait_for_connection(wlan, WIFI_TIMEOUT_SECONDS)
    print("[RESULT] WIFI_RECONNECT=1/1 ip={}".format(wlan.ifconfig()[0]))

def _parse_http_url(url):
    prefix = "http://"
    if not url.startswith(prefix):
        raise ValueError("Only plain HTTP URLs are supported in Stage 0")

    remainder = url[len(prefix) :]
    slash_index = remainder.find("/")
    if slash_index < 0:
        authority = remainder
        path = "/"
    else:
        authority = remainder[:slash_index]
        path = remainder[slash_index:]

    if not authority:
        raise ValueError("SERVER_URL has no host")
    if ":" in authority:
        host, port_text = authority.rsplit(":", 1)
        port = int(port_text)
    else:
        host = authority
        port = 80
    return host, port, path

def _send_all(sock, data):
    view = memoryview(data)
    sent_total = 0
    while sent_total < len(view):
        sent = sock.send(view[sent_total:])
        if sent is None or sent <= 0:
            raise OSError("Socket closed while sending multipart body")
        sent_total += sent

def _read_http_status_line(sock):
    response_head = bytearray()
    while b"\r\n" not in response_head and len(response_head) < 256:
        chunk = sock.recv(64)
        if not chunk:
            break
        response_head.extend(chunk)
    if not response_head:
        raise OSError("Mock server closed without an HTTP response")
    return bytes(response_head).split(b"\r\n", 1)[0]

def upload_jpeg(frame, filename):
    host, port, path = _parse_http_url(SERVER_URL)
    boundary = "----mpy-camera-stage0-boundary"
    multipart_head = (
        "--{0}\r\n"
        'Content-Disposition: form-data; name="device_id"\r\n\r\n'
        "{1}\r\n"
        "--{0}\r\n"
        'Content-Disposition: form-data; name="file"; filename="{2}"\r\n'
        "Content-Type: image/jpeg\r\n\r\n"
    ).format(boundary, DEVICE_ID, filename).encode()
    multipart_tail = "\r\n--{}--\r\n".format(boundary).encode()
    content_length = len(multipart_head) + len(frame) + len(multipart_tail)
    request_head = (
        "POST {} HTTP/1.1\r\n"
        "Host: {}:{}\r\n"
        "Content-Type: multipart/form-data; boundary={}\r\n"
        "Content-Length: {}\r\n"
        "Connection: close\r\n\r\n"
    ).format(path, host, port, boundary, content_length).encode()

    address = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0][-1]
    sock = socket.socket()
    try:
        sock.settimeout(HTTP_TIMEOUT_SECONDS)
        sock.connect(address)
        _send_all(sock, request_head)
        _send_all(sock, multipart_head)
        _send_all(sock, frame)
        _send_all(sock, multipart_tail)

        status_line = _read_http_status_line(sock)
        if b" 200 " not in status_line:
            raise OSError("Mock server returned {}".format(status_line))
        return status_line
    finally:
        sock.close()

def upload_20(cam, wlan):
    for index in range(1, UPLOAD_COUNT + 1):
        if not wlan.isconnected():
            print("[WIFI] Link lost before upload {}; reconnecting".format(index))
            connect_wifi(wlan)

        frame = None
        try:
            frame = cam.capture()
            size = _validate_jpeg(frame)
            filename = "capture_{:03d}.jpg".format(index)
            status_line = upload_jpeg(frame, filename)
            print(
                "[UPLOAD] {}/{} filename={} size={} status={}".format(
                    index, UPLOAD_COUNT, filename, size, status_line
                )
            )
        except Exception as exc:
            raise RuntimeError("Upload {}/{} failed: {}".format(index, UPLOAD_COUNT, exc))
        finally:
            _free_frame(cam, frame)
            frame = None

        if index % 10 == 0:
            _heap_free("after upload {}/{}".format(index, UPLOAD_COUNT))

    print("[RESULT] UPLOAD=20/20")

def main():
    cam = None
    try:
        print("[STAGE0] Starting MicroPython camera feasibility test")
        _print_and_validate_platform()
        cam = _create_camera()
        capture_100(cam)

        wlan = _station_interface()
        connect_wifi(wlan)
        verify_wifi_reconnect(wlan)
        upload_20(cam, wlan)

        _heap_free("final")
        print("[RESULT] HARDWARE_TEST_SEQUENCE=COMPLETED")
    finally:
        if cam is not None:
            try:
                cam.deinit()
                print("[INFO] Camera deinitialized")
            except Exception as exc:
                print("[WARN] Camera deinit failed: {}".format(exc))

if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        _print_exception(error)
        raise
