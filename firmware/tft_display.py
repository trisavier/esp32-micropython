"""Allocation-conscious ILI9341 UI for the ESP32-S3-CAM attendance device.

The 2.8-inch TFT is used in 320x240 landscape mode. Touch and microSD are
deliberately outside the MVP.

Camera firmware from ``micropython-camera-API`` includes the native ``jpeg``
module. A VGA/QVGA JPEG is decoded directly to a reusable RGB565 big-endian
framebuffer before being sent to the ILI9341. Attendance must keep working when
the display is absent, so callers should use the fail-open wrapper in main.py.
"""

import time

try:
    from machine import Pin, SPI
except ImportError:  # Host-side tests inject fake pins/SPI.
    Pin = None
    SPI = None

from hardware_config import (
    TFT_BACKLIGHT_PIN,
    TFT_CS_PIN,
    TFT_DC_PIN,
    TFT_MISO_PIN,
    TFT_MOSI_PIN,
    TFT_RESET_PIN,
    TFT_SCK_PIN,
    TFT_SPI_BAUDRATE,
    TFT_SPI_ID,
)


class TFTDisplayError(RuntimeError):
    """Raised when the TFT or JPEG decoder cannot complete an operation."""


# ILI9341 commands.
_SWRESET = 0x01
_SLPOUT = 0x11
_DISPOFF = 0x28
_DISPON = 0x29
_CASET = 0x2A
_PASET = 0x2B
_RAMWR = 0x2C
_MADCTL = 0x36
_PIXFMT = 0x3A
_IFCTL = 0xF6

# RGB565 colors.
BLACK = 0x0000
WHITE = 0xFFFF
RED = 0xF800
GREEN = 0x07E0
BLUE = 0x001F
YELLOW = 0xFFE0
CYAN = 0x07FF
ORANGE = 0xFD20
DARK_BLUE = 0x0010
DARK_GREEN = 0x0320
DARK_RED = 0x7800
DARK_GRAY = 0x4208


# Compact 5x7 glyphs. Each byte is one column, least-significant bit at top.
# The UI transliterates Vietnamese text and renders uppercase ASCII only.
_FONT = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00),
    "!": (0x00, 0x00, 0x5F, 0x00, 0x00),
    "-": (0x08, 0x08, 0x08, 0x08, 0x08),
    ".": (0x00, 0x60, 0x60, 0x00, 0x00),
    "/": (0x20, 0x10, 0x08, 0x04, 0x02),
    ":": (0x00, 0x36, 0x36, 0x00, 0x00),
    "?": (0x02, 0x01, 0x51, 0x09, 0x06),
    "0": (0x3E, 0x51, 0x49, 0x45, 0x3E),
    "1": (0x00, 0x42, 0x7F, 0x40, 0x00),
    "2": (0x42, 0x61, 0x51, 0x49, 0x46),
    "3": (0x21, 0x41, 0x45, 0x4B, 0x31),
    "4": (0x18, 0x14, 0x12, 0x7F, 0x10),
    "5": (0x27, 0x45, 0x45, 0x45, 0x39),
    "6": (0x3C, 0x4A, 0x49, 0x49, 0x30),
    "7": (0x01, 0x71, 0x09, 0x05, 0x03),
    "8": (0x36, 0x49, 0x49, 0x49, 0x36),
    "9": (0x06, 0x49, 0x49, 0x29, 0x1E),
    "A": (0x7E, 0x11, 0x11, 0x11, 0x7E),
    "B": (0x7F, 0x49, 0x49, 0x49, 0x36),
    "C": (0x3E, 0x41, 0x41, 0x41, 0x22),
    "D": (0x7F, 0x41, 0x41, 0x22, 0x1C),
    "E": (0x7F, 0x49, 0x49, 0x49, 0x41),
    "F": (0x7F, 0x09, 0x09, 0x09, 0x01),
    "G": (0x3E, 0x41, 0x49, 0x49, 0x7A),
    "H": (0x7F, 0x08, 0x08, 0x08, 0x7F),
    "I": (0x00, 0x41, 0x7F, 0x41, 0x00),
    "J": (0x20, 0x40, 0x41, 0x3F, 0x01),
    "K": (0x7F, 0x08, 0x14, 0x22, 0x41),
    "L": (0x7F, 0x40, 0x40, 0x40, 0x40),
    "M": (0x7F, 0x02, 0x0C, 0x02, 0x7F),
    "N": (0x7F, 0x04, 0x08, 0x10, 0x7F),
    "O": (0x3E, 0x41, 0x41, 0x41, 0x3E),
    "P": (0x7F, 0x09, 0x09, 0x09, 0x06),
    "Q": (0x3E, 0x41, 0x51, 0x21, 0x5E),
    "R": (0x7F, 0x09, 0x19, 0x29, 0x46),
    "S": (0x46, 0x49, 0x49, 0x49, 0x31),
    "T": (0x01, 0x01, 0x7F, 0x01, 0x01),
    "U": (0x3F, 0x40, 0x40, 0x40, 0x3F),
    "V": (0x1F, 0x20, 0x40, 0x20, 0x1F),
    "W": (0x3F, 0x40, 0x38, 0x40, 0x3F),
    "X": (0x63, 0x14, 0x08, 0x14, 0x63),
    "Y": (0x07, 0x08, 0x70, 0x08, 0x07),
    "Z": (0x61, 0x51, 0x49, 0x45, 0x43),
}

_VIETNAMESE_GROUPS = (
    ("A", "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴàáạảãâầấậẩẫăằắặẳẵ"),
    ("D", "Đđ"),
    ("E", "ÈÉẸẺẼÊỀẾỆỂỄèéẹẻẽêềếệểễ"),
    ("I", "ÌÍỊỈĨìíịỉĩ"),
    ("O", "ÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠòóọỏõôồốộổỗơờớợởỡ"),
    ("U", "ÙÚỤỦŨƯỪỨỰỬỮùúụủũưừứựửữ"),
    ("Y", "ỲÝỴỶỸỳýỵỷỹ"),
)


def _sleep_ms(milliseconds):
    sleep_ms = getattr(time, "sleep_ms", None)
    if sleep_ms is not None:
        sleep_ms(milliseconds)
    else:
        time.sleep(milliseconds / 1000)


def _ascii_upper(text):
    """Return display-safe uppercase ASCII without requiring unicodedata."""
    text = str(text or "")
    output = []
    for character in text:
        replacement = None
        for base, characters in _VIETNAMESE_GROUPS:
            if character in characters:
                replacement = base
                break
        if replacement is not None:
            output.append(replacement)
        elif "a" <= character <= "z":
            output.append(chr(ord(character) - 32))
        elif character in _FONT:
            output.append(character)
        elif 32 <= ord(character) <= 126:
            output.append(character.upper())
        else:
            output.append("?")
    return "".join(output)


class ILI9341Display:
    """Minimal ILI9341 driver plus attendance-specific screens."""

    def __init__(
        self,
        *,
        spi=None,
        pin_factory=None,
        decoder_factory=None,
        sleep_ms=None,
        rotation=3,
    ):
        if rotation not in (0, 1, 2, 3):
            raise ValueError("TFT rotation must be 0, 1, 2, or 3")
        self.rotation = rotation
        self.width = 320 if rotation in (1, 3) else 240
        self.height = 240 if rotation in (1, 3) else 320
        # The real controller on this module applies MV opposite to the
        # documented bit: raw MV=0 produces the 320x240 address space.  Keep a
        # single hardware transform and do not transpose pixels a second time.
        self._software_landscape = False
        if self.width < self.height:
            # Preserve the camera's 4:3 aspect ratio and keep both dimensions
            # divisible by eight for the native JPEG scaler.
            self.preview_width = 224
            self.preview_height = 168
            self.preview_x = (self.width - self.preview_width) // 2
            self.preview_y = 0
        else:
            self.preview_width = self.width
            self.preview_height = self.height
            self.preview_x = 0
            self.preview_y = 0
        self._sleep_ms = sleep_ms or _sleep_ms
        self._decoder_factory = decoder_factory
        self._decoder = None
        self._framebuffer = None
        self._last_pixel_probe = None
        self._initialized = False

        if pin_factory is None:
            if Pin is None:
                raise TFTDisplayError("machine.Pin is unavailable")
            pin_factory = Pin
        self._pin_factory = pin_factory
        output_mode = getattr(pin_factory, "OUT", 1)
        self._cs = pin_factory(TFT_CS_PIN, output_mode, value=1)
        self._dc = pin_factory(TFT_DC_PIN, output_mode, value=1)
        self._reset = (
            pin_factory(TFT_RESET_PIN, output_mode, value=1)
            if TFT_RESET_PIN is not None
            else None
        )
        self._backlight = (
            pin_factory(TFT_BACKLIGHT_PIN, output_mode, value=0)
            if TFT_BACKLIGHT_PIN is not None
            else None
        )

        if spi is None:
            if SPI is None or Pin is None:
                raise TFTDisplayError("machine.SPI is unavailable")
            if TFT_MISO_PIN is None:
                spi = SPI(
                    TFT_SPI_ID,
                    baudrate=TFT_SPI_BAUDRATE,
                    polarity=0,
                    phase=0,
                    bits=8,
                    firstbit=SPI.MSB,
                    sck=Pin(TFT_SCK_PIN),
                    mosi=Pin(TFT_MOSI_PIN),
                    miso=None,
                )
            else:
                spi = SPI(
                    TFT_SPI_ID,
                    baudrate=TFT_SPI_BAUDRATE,
                    polarity=0,
                    phase=0,
                    bits=8,
                    firstbit=SPI.MSB,
                    sck=Pin(TFT_SCK_PIN),
                    mosi=Pin(TFT_MOSI_PIN),
                    miso=Pin(TFT_MISO_PIN),
                )
        self._spi = spi

    def _select(self):
        self._cs.value(0)

    def _deselect(self):
        self._cs.value(1)

    def _write(self, command, data=None):
        self._select()
        try:
            self._dc.value(0)
            self._spi.write(bytes((command,)))
            if data:
                self._dc.value(1)
                self._spi.write(data)
        finally:
            self._deselect()

    def initialize(self):
        """Reset and configure the ILI9341 in RGB565 landscape mode."""
        if self._initialized:
            return self
        if self._reset is not None:
            # SPI is constructed after the GPIO objects. Re-assert GPIO40 as
            # an output here so a port-specific SPI pin setup cannot leave the
            # display reset line floating.
            try:
                self._reset.init(
                    mode=getattr(self._pin_factory, "OUT", 1),
                    value=1,
                )
            except (AttributeError, TypeError):
                self._reset.value(1)
            self._reset.value(1)
            self._sleep_ms(5)
            self._reset.value(0)
            self._sleep_ms(20)
            self._reset.value(1)
            self._sleep_ms(120)

        self._write(_SWRESET)
        self._sleep_ms(50)

        # The MSP2807/ILI9341 module requires Interface Control before MADCTL.
        # In particular MV_EOR must be cleared; otherwise the controller XORs
        # away MADCTL.MV and every requested 320x240 rotation stays 240x320.
        self._write(_DISPOFF)
        self._write(_IFCTL, b"\x01\x01\x00")
        initialization = (
            (0xCF, b"\x00\xC1\x30"),
            (0xED, b"\x64\x03\x12\x81"),
            (0xE8, b"\x85\x00\x78"),
            (0xCB, b"\x39\x2C\x00\x34\x02"),
            (0xF7, b"\x20"),
            (0xEA, b"\x00\x00"),
            (0xC0, b"\x23"),
            (0xC1, b"\x10"),
            (0xC5, b"\x3E\x28"),
            (0xC7, b"\x86"),
            (0xB1, b"\x00\x18"),
            (0xB6, b"\x08\x82\x27"),
            (0xF2, b"\x00"),
            (0x26, b"\x01"),
            (0xE0, b"\x0F\x31\x2B\x0C\x0E\x08\x4E\xF1\x37\x07\x10\x03\x0E\x09\x00"),
            (0xE1, b"\x00\x0E\x14\x03\x11\x07\x31\xC1\x48\x08\x0F\x0C\x31\x36\x0F"),
        )
        for command, data in initialization:
            self._write(command, data)
        self._write(_SLPOUT)
        self._sleep_ms(120)
        # Some ILI9341-compatible panels ignore MADCTL/PIXFMT while still in
        # sleep mode. Apply both after SLPOUT so 320x240 addressing is active
        # before any full-screen pixel transfer.
        self._write(_MADCTL, bytes((self._madctl_value(),)))
        self._write(_PIXFMT, b"\x55")
        self._write(_DISPON)
        self._sleep_ms(20)
        if self._backlight is not None:
            self._backlight.value(1)
        self._initialized = True
        self.fill(BLACK)
        return self

    def _madctl_value(self):
        if self.rotation == 1:
            # This panel's effective MV is inverted by its interface-control
            # state. Clearing raw MV selects landscape; MX corrects the
            # vertical mirror seen with the pin header mounted on the left.
            return 0x40
        if self.rotation == 3:
            return 0xC0
        # This panel uses native RGB order. Enabling MADCTL_BGR swaps red/blue,
        # which was confirmed visually on the real module.
        return (0x40, 0x20, 0x80, 0xE0)[self.rotation]

    def _set_native_window(self, x, y, width, height):
        native_width = 240 if self._software_landscape else self.width
        native_height = 320 if self._software_landscape else self.height
        if (
            x < 0
            or y < 0
            or x + width > native_width
            or y + height > native_height
        ):
            raise ValueError("TFT native window is outside the display")
        x_end = x + width - 1
        y_end = y + height - 1
        self._write(_CASET, bytes((x >> 8, x & 0xFF, x_end >> 8, x_end & 0xFF)))
        self._write(_PASET, bytes((y >> 8, y & 0xFF, y_end >> 8, y_end & 0xFF)))
        self._write(_RAMWR)

    def _set_window(self, x, y, width, height):
        if width <= 0 or height <= 0:
            raise ValueError("TFT window dimensions must be positive")
        if x < 0 or y < 0 or x + width > self.width or y + height > self.height:
            raise ValueError("TFT window is outside the display")
        if not self._software_landscape:
            self._set_native_window(x, y, width, height)
            return width, height
        if self.rotation == 1:
            # Header/pin row is on the left, matching the requested mounting.
            native_x = y
            native_y = 320 - x - width
        else:
            # Opposite landscape mounting, with the header/pin row on right.
            native_x = 240 - y - height
            native_y = x
        self._set_native_window(native_x, native_y, height, width)
        return height, width

    def _write_pixels(self, data):
        view = memoryview(data)
        self._select()
        try:
            self._dc.value(1)
            for offset in range(0, len(view), 4096):
                self._spi.write(view[offset:offset + 4096])
        finally:
            self._deselect()

    def blit_rgb565(self, data, x, y, width, height):
        """Write an RGB565 big-endian buffer to one rectangular region."""
        expected = width * height * 2
        if len(data) != expected:
            raise ValueError(
                "RGB565 buffer length {} does not match {}".format(len(data), expected)
            )
        self._set_window(x, y, width, height)
        if self._software_landscape:
            self._write_rotated_rgb565(data, width, height)
        else:
            self._write_pixels(data)

    def _write_rotated_rgb565(self, data, width, height):
        """Transpose one logical rectangle into native portrait GRAM rows."""
        source = memoryview(data)
        native_row = bytearray(height * 2)
        self._select()
        try:
            self._dc.value(1)
            if self.rotation == 1:
                columns = range(width - 1, -1, -1)
                rows = range(height)
            else:
                columns = range(width)
                rows = range(height - 1, -1, -1)
            for column in columns:
                destination = 0
                for row in rows:
                    source_offset = (row * width + column) * 2
                    native_row[destination] = source[source_offset]
                    native_row[destination + 1] = source[source_offset + 1]
                    destination += 2
                self._spi.write(native_row)
        finally:
            self._deselect()

    def fill_rect(self, x, y, width, height, color):
        """Fill a clipped rectangle without allocating a full-screen buffer."""
        if x < 0:
            width += x
            x = 0
        if y < 0:
            height += y
            y = 0
        width = min(width, self.width - x)
        height = min(height, self.height - y)
        if width <= 0 or height <= 0:
            return
        pixel = bytes(((color >> 8) & 0xFF, color & 0xFF))
        native_width, native_height = self._set_window(x, y, width, height)
        row = pixel * native_width
        self._select()
        try:
            self._dc.value(1)
            for _row in range(native_height):
                self._spi.write(row)
        finally:
            self._deselect()

    def fill(self, color):
        self.fill_rect(0, 0, self.width, self.height, color)

    def draw_text(self, text, x, y, color=WHITE, background=BLACK, scale=2):
        """Render one ASCII line into a temporary RGB565 buffer."""
        if scale not in (1, 2, 3):
            raise ValueError("Text scale must be 1, 2, or 3")
        text = _ascii_upper(text)
        if not text:
            return
        max_characters = max(0, (self.width - x) // (6 * scale))
        text = text[:max_characters]
        if not text:
            return
        width = len(text) * 6 * scale
        height = 8 * scale
        foreground = bytes(((color >> 8) & 0xFF, color & 0xFF))
        backdrop = bytes(((background >> 8) & 0xFF, background & 0xFF))
        buffer = bytearray(backdrop * (width * height))
        for character_index, character in enumerate(text):
            glyph = _FONT.get(character, _FONT["?"])
            origin_x = character_index * 6 * scale
            for column, bits in enumerate(glyph):
                for row in range(7):
                    if not bits & (1 << row):
                        continue
                    pixel_x = origin_x + column * scale
                    pixel_y = row * scale
                    for dy in range(scale):
                        line_start = ((pixel_y + dy) * width + pixel_x) * 2
                        for dx in range(scale):
                            offset = line_start + dx * 2
                            buffer[offset:offset + 2] = foreground
        self.blit_rgb565(buffer, x, y, width, height)

    def _wrap(self, text, max_characters):
        words = _ascii_upper(text).split()
        lines = []
        current = ""
        for word in words:
            candidate = word if not current else current + " " + word
            if len(candidate) <= max_characters:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = word[:max_characters]
        if current:
            lines.append(current)
        return lines or [""]

    def show_ready(self):
        self.fill(DARK_BLUE)
        if self.width < self.height:
            self.draw_text("SMART ATTENDANCE", 24, 42, CYAN, DARK_BLUE, 2)
            self.draw_text("CAMERA READY", 48, 116, WHITE, DARK_BLUE, 2)
            self.draw_text("LOOK AT CAMERA", 36, 166, YELLOW, DARK_BLUE, 2)
            self.draw_text("OR USE FINGERPRINT", 12, 226, WHITE, DARK_BLUE, 2)
        else:
            self.draw_text("SMART ATTENDANCE", 58, 36, CYAN, DARK_BLUE, 2)
            self.draw_text("CAMERA READY", 82, 92, WHITE, DARK_BLUE, 2)
            self.draw_text("LOOK AT CAMERA", 70, 132, YELLOW, DARK_BLUE, 2)
            self.draw_text("OR USE FINGERPRINT", 49, 174, WHITE, DARK_BLUE, 2)

    def show_message(self, title, message, color=CYAN):
        self.fill(BLACK)
        self.fill_rect(0, 0, self.width, 40, color)
        self.draw_text(title, 10, 12, BLACK, color, 2)
        y = 68
        for line in self._wrap(message, 25)[:5]:
            self.draw_text(line, 10, y, WHITE, BLACK, 2)
            y += 30

    def _make_decoder(self):
        kwargs = {
            "pixel_format": "RGB565_BE",
            "rotation": 0,
            "block": False,
            "scale_width": self.preview_width,
            "scale_height": self.preview_height,
            "clipper_width": 0,
            "clipper_height": 0,
            "return_bytes": False,
        }
        if self._decoder_factory is not None:
            return self._decoder_factory(**kwargs)
        try:
            import jpeg
        except ImportError as exc:
            raise TFTDisplayError(
                "Native jpeg module is unavailable in this MicroPython build"
            ) from exc
        return jpeg.Decoder(**kwargs)

    def show_jpeg(self, jpeg_data):
        """Scale one camera JPEG to the aspect-correct preview region."""
        if self._decoder is None:
            self._decoder = self._make_decoder()
        info = self._decoder.get_img_info(jpeg_data)
        if not info or len(info) < 2:
            raise TFTDisplayError("JPEG decoder could not read camera dimensions")

        decode_into = getattr(self._decoder, "decode_into", None)
        if decode_into is not None:
            # Newer mp_jpeg releases can decode into one reusable Python buffer.
            if self._framebuffer is None:
                try:
                    self._framebuffer = bytearray(
                        self.preview_width * self.preview_height * 2
                    )
                except MemoryError as exc:
                    raise TFTDisplayError(
                        "Not enough memory for TFT framebuffer"
                    ) from exc
            completed = decode_into(jpeg_data, self._framebuffer)
            if completed is not True:
                raise TFTDisplayError("JPEG decoder did not complete the frame")
            pixels = self._framebuffer
        else:
            # Camera firmware v0.5.0 bundles the older API. With
            # return_bytes=False, decode() yields the decoder's memoryview.
            pixels = self._decoder.decode(jpeg_data)
            if pixels is None:
                raise TFTDisplayError("JPEG decoder returned no frame")
            expected = self.preview_width * self.preview_height * 2
            if len(pixels) != expected:
                raise TFTDisplayError(
                    "JPEG decoder returned {} bytes, expected {}".format(
                        len(pixels), expected
                    )
                )

        # Sample the decoded frame before SPI transfer. This is inexpensive and
        # distinguishes a real image from an all-white/all-black decoder output
        # when diagnosing a physical TFT that remains blank.
        step = max(2, (len(pixels) // 64) & ~1)
        samples = []
        for offset in range(0, len(pixels) - 1, step):
            samples.append((pixels[offset] << 8) | pixels[offset + 1])
            if len(samples) >= 64:
                break
        self._last_pixel_probe = (
            min(samples),
            max(samples),
            len(set(samples)),
        )
        print(
            "[TFT] RGB565 min={:04X} max={:04X} unique={}".format(
                self._last_pixel_probe[0],
                self._last_pixel_probe[1],
                self._last_pixel_probe[2],
            )
        )
        self.blit_rgb565(
            pixels,
            self.preview_x,
            self.preview_y,
            self.preview_width,
            self.preview_height,
        )

    def _show_camera_overlay(self, text):
        overlay_y = (
            self.preview_y + self.preview_height
            if self.width < self.height
            else self.height - 34
        )
        text_x = max(0, (self.width - len(text) * 12) // 2)
        self.fill_rect(0, overlay_y, self.width, 34, DARK_BLUE)
        self.draw_text(text, text_x, overlay_y + 9, WHITE, DARK_BLUE, 2)

    def show_camera_overlay(self):
        """Keep the live face visible while guiding the operator."""
        self._show_camera_overlay("LOOK AT CAMERA")

    def show_recognizing_overlay(self):
        self._show_camera_overlay("RECOGNIZING...")

    def show_attendance_result(self, result, source="FACE"):
        employee = result.get("employee") or {}
        name = (
            employee.get("full_name")
            or result.get("full_name")
            or employee.get("employee_code")
            or result.get("employee_code")
            or "UNKNOWN"
        )
        action = result.get("attendance_action") or "COMPLETED"
        background = DARK_GREEN
        footer_y = self.preview_height if self.width < self.height else self.height - 76
        footer_height = self.height - footer_y
        self.fill_rect(0, footer_y, self.width, footer_height, background)
        if self.width < self.height:
            name_y = footer_y + 12
            action_y = footer_y + 48
            source_y = footer_y + 82
        else:
            name_y = footer_y + 6
            action_y = footer_y + 34
            source_y = footer_y + 58
        self.draw_text(name, 8, name_y, WHITE, background, 2)
        self.draw_text(action, 8, action_y, YELLOW, background, 2)
        source_text = _ascii_upper(source)
        source_x = max(8, self.width - len(source_text) * 6 - 8)
        self.draw_text(source_text, source_x, source_y, CYAN, background, 1)

    def show_access_result(self, result):
        """Render a fingerprint GRANTED/DENIED decision without attendance text."""
        granted = str(result.get("access_result") or "DENIED").upper() == "GRANTED"
        background = DARK_GREEN if granted else DARK_RED
        employee_name = result.get("full_name") or "UNKNOWN"
        title = "ACCESS GRANTED" if granted else "ACCESS DENIED"
        reason = result.get("reason") or "UNKNOWN"
        execution = result.get("execution_status") or "NOT EXECUTED"
        self.fill(background)
        self.draw_text(title, 58 if granted else 70, 42, WHITE, background, 2)
        self.draw_text(employee_name, 16, 92, YELLOW, background, 2)
        self.draw_text(reason, 16, 132, CYAN, background, 1)
        self.draw_text(execution, 16, 162, WHITE, background, 1)
        self.draw_text("FINGERPRINT", 124, 205, WHITE, background, 1)

    def show_error(self, code, message=""):
        footer_y = self.preview_height if self.width < self.height else self.height - 76
        footer_height = self.height - footer_y
        self.fill_rect(0, footer_y, self.width, footer_height, DARK_RED)
        self.draw_text(code or "ERROR", 8, footer_y + 12, WHITE, DARK_RED, 2)
        lines = self._wrap(message or "TRY AGAIN", 48)
        self.draw_text(lines[0], 8, footer_y + 50, YELLOW, DARK_RED, 1)


def display_smoke_test(display=None):
    """REPL helper that proves SPI/init/text before camera integration."""
    display = display or ILI9341Display()
    display.initialize()
    for color in (RED, GREEN, BLUE, WHITE, BLACK):
        display.fill(color)
        display._sleep_ms(250)
    display.show_ready()
    return True


def display_rotation_calibration(display=None):
    """Cycle raw MADCTL candidates so the real panel orientation can be chosen."""
    display = display or ILI9341Display(rotation=1)
    display.initialize()
    cases = (
        (0x20, RED, "MADCTL 20"),
        (0x60, GREEN, "MADCTL 60"),
        (0xA0, BLUE, "MADCTL A0"),
        (0xE0, YELLOW, "MADCTL E0"),
    )
    for value, color, label in cases:
        print("[TFT] ROTATION_TEST {}".format(label))
        display._write(_MADCTL, bytes((value,)))
        display.fill(color)
        text_color = BLACK if color in (GREEN, YELLOW) else WHITE
        display.draw_text(label, 55, 90, text_color, color, 3)
        display.draw_text("PINS ON RIGHT", 44, 132, text_color, color, 2)
        display._sleep_ms(4000)
    print("[RESULT] TFT_ROTATION_CALIBRATION=DONE")
    return True
