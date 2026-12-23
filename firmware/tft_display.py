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

# Legacy basic RGB565 colors (kept for backwards compatibility and smoke tests).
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

# Modern dark-slate UI palette (RGB565, native RGB byte order).
BG_DARK = 0x0884          # #0B1220 deep midnight navy
BG_SURFACE = 0x10E6       # #131E33 elevated slate card
BG_SURFACE_ALT = 0x1948   # #1B2A44 subtle pill / badge fill
BG_FOOTER = 0x08A5        # #0F172A bottom status bar
BORDER_SUBTLE = 0x29EB    # #2A3F5F crisp 1px card outline
TEXT_PRIMARY = 0xFFDF     # #F8FAFC clean off-white
TEXT_SECONDARY = 0x9517   # #94A3B8 muted slate gray
ACCENT_CYAN = 0x269D      # #22D3EE primary accent cyan
ACCENT_BLUE = 0x3C1E      # #3B82F6 royal blue accent
ACCENT_AMBER = 0xFDE4     # #FBBF24 warm amber highlight
SUCCESS_BG = 0x0164       # #062E22 deep emerald fill
SUCCESS_SURFACE = 0x0A26  # #0B4635 emerald header / pill
SUCCESS_ACCENT = 0x15D0   # #10B981 vivid emerald accent
SUCCESS_BRIGHT = 0x3693   # #34D399 mint highlight text
ERROR_BG = 0x2842         # #2F0B12 deep crimson fill
ERROR_SURFACE = 0x4883    # #4C111E crimson header / pill
ERROR_ACCENT = 0xEA28     # #EF4444 coral red accent
ERROR_BRIGHT = 0xFD34     # #FCA5A5 soft rose text
WARN_BG = 0x3921          # #382408 warm dark amber surface

CONNECTION_BAR_HEIGHT = 18
_SPI_WRITE_CHUNK_BYTES = 16384


# Compact 5x7 glyphs. Each byte is one column, least-significant bit at top.
# The UI transliterates Vietnamese text and renders uppercase ASCII only.
_FONT = {
    " ": (0x00, 0x00, 0x00, 0x00, 0x00),
    "!": (0x00, 0x00, 0x5F, 0x00, 0x00),
    "#": (0x14, 0x7F, 0x14, 0x7F, 0x14),
    "%": (0x23, 0x13, 0x08, 0x64, 0x62),
    "&": (0x36, 0x49, 0x55, 0x22, 0x50),
    "'": (0x00, 0x05, 0x03, 0x00, 0x00),
    "(": (0x00, 0x1C, 0x22, 0x41, 0x00),
    ")": (0x00, 0x41, 0x22, 0x1C, 0x00),
    "*": (0x14, 0x08, 0x3E, 0x08, 0x14),
    "+": (0x08, 0x08, 0x3E, 0x08, 0x08),
    ",": (0x00, 0x50, 0x30, 0x00, 0x00),
    "-": (0x08, 0x08, 0x08, 0x08, 0x08),
    ".": (0x00, 0x60, 0x60, 0x00, 0x00),
    "/": (0x20, 0x10, 0x08, 0x04, 0x02),
    ":": (0x00, 0x36, 0x36, 0x00, 0x00),
    "=": (0x14, 0x14, 0x14, 0x14, 0x14),
    "?": (0x02, 0x01, 0x51, 0x09, 0x06),
    "[": (0x00, 0x7F, 0x41, 0x41, 0x00),
    "]": (0x00, 0x41, 0x41, 0x7F, 0x00),
    "_": (0x40, 0x40, 0x40, 0x40, 0x40),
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

# 14x14 monochrome bitmap icons. Each tuple entry is one 14-bit row (MSB left).
_ICON_SIZE = 14

_ICON_FACE = (
    0b11110000001111,
    0b10000000000001,
    0b10000111100001,
    0b10001000010001,
    0b00001011010000,
    0b00001000010000,
    0b00000111100000,
    0b00000000000000,
    0b00011111111000,
    0b00100000000100,
    0b10100000000101,
    0b10000000000001,
    0b10000000000001,
    0b11110000001111,
)

_ICON_FINGERPRINT = (
    0b00001111110000,
    0b00110000001100,
    0b01001111110010,
    0b01010000001010,
    0b10100111100101,
    0b10101000010101,
    0b10101011010101,
    0b10101011010101,
    0b10101011010101,
    0b10010011001001,
    0b01001011010010,
    0b00100100100100,
    0b00011000011000,
    0b00000111100000,
)

_ICON_CHECK = (
    0b00001111110000,
    0b00110000001100,
    0b01000000000010,
    0b01000000001010,
    0b10000000011001,
    0b10000000110001,
    0b10010001100001,
    0b10011011000001,
    0b10001110000001,
    0b10000100000001,
    0b01000000000010,
    0b01000000000010,
    0b00110000001100,
    0b00001111110000,
)

_ICON_CROSS = (
    0b00001111110000,
    0b00110000001100,
    0b01000000000010,
    0b01001000010010,
    0b10001100110001,
    0b10000111100001,
    0b10000011000001,
    0b10000011000001,
    0b10000111100001,
    0b10001100110001,
    0b01001000010010,
    0b01000000000010,
    0b00110000001100,
    0b00001111110000,
)

_ICON_LOCK_OPEN = (
    0b00001111110000,
    0b00011000011000,
    0b00010000001000,
    0b00000000001000,
    0b00000000001000,
    0b00111111111100,
    0b01000000000010,
    0b01000011000010,
    0b01000011000010,
    0b01000011000010,
    0b01000000000010,
    0b01000000000010,
    0b00111111111100,
    0b00000000000000,
)

_ICON_LOCK_CLOSED = (
    0b00001111110000,
    0b00011000011000,
    0b00010000001000,
    0b00010000001000,
    0b00010000001000,
    0b00111111111100,
    0b01000000000010,
    0b01000011000010,
    0b01000011000010,
    0b01000011000010,
    0b01000000000010,
    0b01000000000010,
    0b00111111111100,
    0b00000000000000,
)

_ICON_ALERT = (
    0b00000011000000,
    0b00000111100000,
    0b00001100110000,
    0b00001000010000,
    0b00011011011000,
    0b00010011001000,
    0b00110011001100,
    0b00100011000100,
    0b01100011000110,
    0b01000000000010,
    0b11000011000011,
    0b10000011000001,
    0b11111111111111,
    0b01111111111110,
)

_VIETNAMESE_GROUPS = (
    ("A", "ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴàáạảãâầấậẩẫăằắặẳẵ"),
    ("D", "Đđ"),
    ("E", "ÈÉẸẺẼÊỀẾỆỂỄèéẹẻẽêềếệểễ"),
    ("I", "ÌÍỊỈĨìíịỉĩ"),
    ("O", "ÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠòóọỏõôồốộổỗơờớợởỡ"),
    ("U", "ÙÚỤỦŨƯỪỨỰỬỮùúụủũưừứựửữ"),
    ("Y", "ỲÝỴỶỸỳýỵỷỹ"),
)

_EXECUTION_LABELS = {
    "AUTHORIZED_PENDING_ACTUATOR": "DOOR AUTHORIZED",
    "LOCKED_AFTER_PULSE": "DOOR LOCKED",
    "SERVO_CLOSED_AFTER_PULSE": "DOOR CLOSED",
    "UNLOCKING": "UNLOCKING DOOR...",
    "NOT EXECUTED": "ACCESS RECORDED",
}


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


def _humanize_label(text):
    """Turn technical snake_case codes into clean uppercase display labels."""
    cleaned = _ascii_upper(text).replace("_", " ").strip()
    while "  " in cleaned:
        cleaned = cleaned.replace("  ", " ")
    return cleaned


class ILI9341Display:
    """Minimal ILI9341 driver plus modern attendance-specific screens."""

    def __init__(
        self,
        *,
        spi=None,
        pin_factory=None,
        decoder_factory=None,
        sleep_ms=None,
        rotation=3,
        camera_rotation_deg=0,
    ):
        if rotation not in (0, 1, 2, 3):
            raise ValueError("TFT rotation must be 0, 1, 2, or 3")
        if camera_rotation_deg not in (0, 90, 180, 270):
            raise ValueError("Camera rotation must be 0, 90, 180, or 270")
        self.rotation = rotation
        self.camera_rotation_deg = camera_rotation_deg
        self.width = 320 if rotation in (1, 3) else 240
        self.height = 240 if rotation in (1, 3) else 320
        # The real controller on this module applies MV opposite to the
        # documented bit: raw MV=0 produces the 320x240 address space.  Keep a
        # single hardware transform and do not transpose pixels a second time.
        self._software_landscape = False
        self._camera_quarter_turn = camera_rotation_deg in (90, 270)
        # Keep the original 224x168 TFT preview frame regardless of camera
        # rotation so the display layout stays unchanged.
        self.preview_width = 224
        self.preview_height = 168
        self.preview_x = (self.width - self.preview_width) // 2
        self.preview_y = 0 if self.width < self.height else 12
        if self._camera_quarter_turn:
            # Decode the 4:3 frame rotated to 224x296 (296x224 pre-rotation,
            # both multiples of 8 valid for VGA and QVGA), then center-slice
            # vertically to 224x168 without distorting aspect ratio.
            self._decoder_scale_width = 296
            self._decoder_scale_height = 224
            decoded_height = 296
            crop_top = (decoded_height - self.preview_height) // 2
            row_bytes = self.preview_width * 2
            self._crop_offset = crop_top * row_bytes
            self._crop_end = (crop_top + self.preview_height) * row_bytes
        else:
            self._decoder_scale_width = self.preview_width
            self._decoder_scale_height = self.preview_height
            self._crop_offset = 0
            self._crop_end = self.preview_width * self.preview_height * 2
        self._sleep_ms = sleep_ms or _sleep_ms
        self._decoder_factory = decoder_factory
        self._decoder = None
        self._framebuffer = None
        self._last_pixel_probe = None
        self._initialized = False
        self._camera_frame_visible = False
        self._connection_status = "CHECKING CONNECTION"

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
        self.fill(BG_DARK)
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
            for offset in range(0, len(view), _SPI_WRITE_CHUNK_BYTES):
                self._spi.write(view[offset:offset + _SPI_WRITE_CHUNK_BYTES])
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

    def draw_rect_border(self, x, y, width, height, color, thickness=1):
        """Draw a rectangular outline with the requested border thickness."""
        if width <= 0 or height <= 0 or thickness <= 0:
            return
        self.fill_rect(x, y, width, thickness, color)
        self.fill_rect(x, y + height - thickness, width, thickness, color)
        self.fill_rect(x, y, thickness, height, color)
        self.fill_rect(x + width - thickness, y, thickness, height, color)

    def fill_round_rect(self, x, y, width, height, color, border_color=None):
        """Draw a sleek beveled-corner rectangle using minimal SPI calls."""
        if width < 6 or height < 6:
            self.fill_rect(x, y, width, height, color)
            return
        # Fill inner rounded shape with 2px corner chamfer.
        self.fill_rect(x + 2, y, width - 4, 1, color)
        self.fill_rect(x + 1, y + 1, width - 2, 1, color)
        self.fill_rect(x, y + 2, width, height - 4, color)
        self.fill_rect(x + 1, y + height - 2, width - 2, 1, color)
        self.fill_rect(x + 2, y + height - 1, width - 4, 1, color)
        if border_color is not None:
            self.fill_rect(x + 2, y, width - 4, 1, border_color)
            self.fill_rect(x + 2, y + height - 1, width - 4, 1, border_color)
            self.fill_rect(x, y + 2, 1, height - 4, border_color)
            self.fill_rect(x + width - 1, y + 2, 1, height - 4, border_color)
            self.fill_rect(x + 1, y + 1, 1, 1, border_color)
            self.fill_rect(x + width - 2, y + 1, 1, 1, border_color)
            self.fill_rect(x + 1, y + height - 2, 1, 1, border_color)
            self.fill_rect(x + width - 2, y + height - 2, 1, 1, border_color)

    def draw_dot(self, x, y, size, color):
        """Draw a small rounded status indicator dot."""
        if size <= 3:
            self.fill_rect(x, y, size, size, color)
            return
        self.fill_rect(x + 1, y, size - 2, size, color)
        self.fill_rect(x, y + 1, size, size - 2, color)

    def draw_icon(self, icon_rows, x, y, color, background, scale=2):
        """Render one 14x14 monochrome bitmap icon in a single SPI blit."""
        if scale not in (1, 2):
            raise ValueError("Icon scale must be 1 or 2")
        width = _ICON_SIZE * scale
        height = len(icon_rows) * scale
        if x < 0 or y < 0 or x + width > self.width or y + height > self.height:
            return
        foreground = bytes(((color >> 8) & 0xFF, color & 0xFF))
        backdrop = bytes(((background >> 8) & 0xFF, background & 0xFF))
        buffer = bytearray(backdrop * (width * height))
        top_bit = 1 << (_ICON_SIZE - 1)
        for row_index, bits in enumerate(icon_rows):
            if not bits:
                continue
            for col_index in range(_ICON_SIZE):
                if not (bits & (top_bit >> col_index)):
                    continue
                px = col_index * scale
                py = row_index * scale
                for dy in range(scale):
                    line_start = ((py + dy) * width + px) * 2
                    for dx in range(scale):
                        offset = line_start + dx * 2
                        buffer[offset:offset + 2] = foreground
        self.blit_rgb565(buffer, x, y, width, height)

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

    def draw_text_centered(
        self,
        text,
        y,
        color=TEXT_PRIMARY,
        background=BG_DARK,
        scale=2,
        box_x=0,
        box_width=None,
    ):
        """Center one line horizontally inside ``[box_x, box_x + box_width)``."""
        if box_width is None:
            box_width = self.width - box_x
        rendered = _ascii_upper(text)
        max_chars = max(0, box_width // (6 * scale))
        rendered = rendered[:max_chars]
        if not rendered:
            return
        text_width = len(rendered) * 6 * scale
        x = box_x + max(0, (box_width - text_width) // 2)
        self.draw_text(rendered, x, y, color, background, scale)

    def _draw_pill(
        self,
        text,
        x,
        y,
        width,
        height,
        text_color,
        fill_color,
        border_color=None,
        scale=1,
    ):
        self.fill_round_rect(x, y, width, height, fill_color, border_color)
        text_height = 7 * scale
        text_y = y + max(1, (height - text_height) // 2)
        self.draw_text_centered(
            text,
            text_y,
            text_color,
            fill_color,
            scale=scale,
            box_x=x + 2,
            box_width=max(0, width - 4),
        )

    def _draw_header(self, title, accent_color, header_bg=BG_SURFACE, icon=None):
        """Render a uniform top header bar with top accent line and divider."""
        header_h = 44
        self.fill_rect(0, 0, self.width, header_h, header_bg)
        self.fill_rect(0, 0, self.width, 3, accent_color)
        self.fill_rect(0, header_h - 1, self.width, 1, BORDER_SUBTLE)
        clean_title = _ascii_upper(title)
        if icon is not None:
            icon_w = _ICON_SIZE
            scale = 2 if len(clean_title) * 12 + icon_w + 18 <= self.width else 1
            text_w = len(clean_title) * 6 * scale
            total_w = icon_w + 8 + text_w
            start_x = max(8, (self.width - total_w) // 2)
            self.draw_icon(
                icon,
                start_x,
                (header_h - _ICON_SIZE) // 2 + 1,
                accent_color,
                header_bg,
                scale=1,
            )
            text_y = (header_h - 7 * scale) // 2 + 1
            self.draw_text(
                clean_title,
                start_x + icon_w + 8,
                text_y,
                TEXT_PRIMARY,
                header_bg,
                scale,
            )
        else:
            scale = 2 if len(clean_title) * 12 + 16 <= self.width else 1
            text_y = (header_h - 7 * scale) // 2 + 1
            self.draw_text_centered(
                clean_title,
                text_y,
                TEXT_PRIMARY,
                header_bg,
                scale=scale,
            )
        return header_h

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

    def _draw_connection_status(self):
        """Reserve the bottom strip for the live server connection state."""
        y = self.height - CONNECTION_BAR_HEIGHT
        self.fill_rect(0, y, self.width, CONNECTION_BAR_HEIGHT, BG_FOOTER)
        self.fill_rect(0, y, self.width, 1, BORDER_SUBTLE)
        status = self._connection_status
        color = (
            SUCCESS_BRIGHT if status == "CONNECTED"
            else ERROR_ACCENT if status == "DISCONNECTED"
            else ACCENT_AMBER
        )
        dot_color = (
            SUCCESS_ACCENT if status == "CONNECTED"
            else ERROR_ACCENT if status == "DISCONNECTED"
            else ACCENT_AMBER
        )
        text_width = len(status) * 6
        dot_size = 6
        gap = 6
        start_x = max(4, (self.width - (dot_size + gap + text_width)) // 2)
        self.draw_dot(start_x, y + 6, dot_size, dot_color)
        self.draw_text(status, start_x + dot_size + gap, y + 6, color, BG_FOOTER, 1)

    def show_connection_status(self, status):
        """Update only the bottom strip, leaving the camera image untouched."""
        status = str(status or "").upper()
        if status not in ("CHECKING CONNECTION", "CONNECTED", "DISCONNECTED"):
            status = "DISCONNECTED"
        if status == self._connection_status:
            return
        self._connection_status = status
        self._draw_connection_status()

    def show_ready(self):
        self._camera_frame_visible = False
        self.fill_rect(0, 0, self.width, self.height - CONNECTION_BAR_HEIGHT, BG_DARK)
        self._draw_header("SMART ATTENDANCE", ACCENT_CYAN)

        if self.width < self.height:
            # 240x320 portrait layout: status pill + two stacked mode cards.
            self._draw_pill(
                "SYSTEM READY",
                46,
                54,
                148,
                22,
                SUCCESS_BRIGHT,
                SUCCESS_BG,
                SUCCESS_ACCENT,
                scale=1,
            )
            card_w = self.width - 24
            # Face card.
            self.fill_round_rect(12, 86, card_w, 96, BG_SURFACE, BORDER_SUBTLE)
            self.fill_rect(14, 86, card_w - 4, 3, ACCENT_CYAN)
            self.draw_icon(_ICON_FACE, 24, 118, ACCENT_CYAN, BG_SURFACE, scale=2)
            self.draw_text("FACE ID", 64, 104, TEXT_PRIMARY, BG_SURFACE, 2)
            self.draw_text("PRESS BUTTON", 64, 130, ACCENT_AMBER, BG_SURFACE, 1)
            self.draw_text("FOR ATTENDANCE", 64, 146, TEXT_SECONDARY, BG_SURFACE, 1)

            # Fingerprint card.
            self.fill_round_rect(12, 194, card_w, 96, BG_SURFACE, BORDER_SUBTLE)
            self.fill_rect(14, 194, card_w - 4, 3, SUCCESS_ACCENT)
            self.draw_icon(
                _ICON_FINGERPRINT, 24, 226, SUCCESS_BRIGHT, BG_SURFACE, scale=2
            )
            self.draw_text("FINGERPRINT", 64, 212, TEXT_PRIMARY, BG_SURFACE, 2)
            self.draw_text("TOUCH SENSOR", 64, 238, SUCCESS_BRIGHT, BG_SURFACE, 1)
            self.draw_text("TO UNLOCK DOOR", 64, 254, TEXT_SECONDARY, BG_SURFACE, 1)
        else:
            # 320x240 landscape kiosk layout: status pill + two feature cards.
            pill_w = 148
            pill_x = (self.width - pill_w) // 2
            self.fill_round_rect(pill_x, 52, pill_w, 22, SUCCESS_BG, SUCCESS_ACCENT)
            ready_label = "SYSTEM READY"
            group_w = 6 + 6 + len(ready_label) * 6
            group_x = pill_x + (pill_w - group_w) // 2
            self.draw_dot(group_x, 60, 6, SUCCESS_ACCENT)
            self.draw_text(ready_label, group_x + 12, 60, SUCCESS_BRIGHT, SUCCESS_BG, 1)

            card_y = 84
            card_h = 126
            card_w = 142

            # Left card: Face attendance.
            left_x = 12
            self.fill_round_rect(left_x, card_y, card_w, card_h, BG_SURFACE, BORDER_SUBTLE)
            self.fill_rect(left_x + 2, card_y, card_w - 4, 3, ACCENT_CYAN)
            self.draw_icon(
                _ICON_FACE,
                left_x + (card_w - 28) // 2,
                card_y + 12,
                ACCENT_CYAN,
                BG_SURFACE,
                scale=2,
            )
            self.draw_text_centered(
                "FACE ID",
                card_y + 48,
                TEXT_PRIMARY,
                BG_SURFACE,
                scale=2,
                box_x=left_x,
                box_width=card_w,
            )
            self.fill_rect(left_x + 18, card_y + 72, card_w - 36, 1, BORDER_SUBTLE)
            self.draw_text_centered(
                "PRESS BUTTON",
                card_y + 82,
                ACCENT_AMBER,
                BG_SURFACE,
                scale=1,
                box_x=left_x,
                box_width=card_w,
            )
            self.draw_text_centered(
                "FOR CHECK IN",
                card_y + 98,
                TEXT_SECONDARY,
                BG_SURFACE,
                scale=1,
                box_x=left_x,
                box_width=card_w,
            )

            # Right card: Fingerprint door access.
            right_x = 166
            self.fill_round_rect(right_x, card_y, card_w, card_h, BG_SURFACE, BORDER_SUBTLE)
            self.fill_rect(right_x + 2, card_y, card_w - 4, 3, SUCCESS_ACCENT)
            self.draw_icon(
                _ICON_FINGERPRINT,
                right_x + (card_w - 28) // 2,
                card_y + 12,
                SUCCESS_BRIGHT,
                BG_SURFACE,
                scale=2,
            )
            self.draw_text_centered(
                "FINGER",
                card_y + 48,
                TEXT_PRIMARY,
                BG_SURFACE,
                scale=2,
                box_x=right_x,
                box_width=card_w,
            )
            self.fill_rect(right_x + 18, card_y + 72, card_w - 36, 1, BORDER_SUBTLE)
            self.draw_text_centered(
                "TOUCH SENSOR",
                card_y + 82,
                SUCCESS_BRIGHT,
                BG_SURFACE,
                scale=1,
                box_x=right_x,
                box_width=card_w,
            )
            self.draw_text_centered(
                "UNLOCK DOOR",
                card_y + 98,
                TEXT_SECONDARY,
                BG_SURFACE,
                scale=1,
                box_x=right_x,
                box_width=card_w,
            )
        self._draw_connection_status()

    def show_message(self, title, message, color=CYAN):
        self._camera_frame_visible = False
        upper_title = _ascii_upper(title)
        if "RESET" in upper_title:
            accent = ACCENT_AMBER
            icon = _ICON_ALERT
            icon_color = ACCENT_AMBER
        elif "FINGER" in upper_title:
            accent = SUCCESS_ACCENT
            icon = _ICON_FINGERPRINT
            icon_color = SUCCESS_BRIGHT
        elif "FACE" in upper_title or "CAMERA" in upper_title:
            accent = ACCENT_CYAN
            icon = _ICON_FACE
            icon_color = ACCENT_CYAN
        else:
            accent = ACCENT_CYAN if color == CYAN else color
            icon = None
            icon_color = accent

        content_h = self.height - CONNECTION_BAR_HEIGHT
        self.fill_rect(0, 0, self.width, content_h, BG_DARK)
        header_h = self._draw_header(upper_title, accent, BG_SURFACE)

        card_x = 14
        card_y = header_h + 14
        card_w = self.width - 28
        card_h = content_h - card_y - 14
        self.fill_round_rect(card_x, card_y, card_w, card_h, BG_SURFACE, BORDER_SUBTLE)
        self.fill_rect(card_x, card_y + 2, 4, card_h - 4, accent)

        text_top = card_y + 18
        if icon is not None and card_h >= 110:
            self.draw_icon(
                icon,
                card_x + (card_w - 28) // 2,
                card_y + 14,
                icon_color,
                BG_SURFACE,
                scale=2,
            )
            self.fill_rect(card_x + 36, card_y + 52, card_w - 72, 1, BORDER_SUBTLE)
            text_top = card_y + 62

        inner_w = card_w - 24
        max_chars_s2 = max(1, inner_w // 12)
        lines_s2 = self._wrap(message, max_chars_s2)
        available_h = (card_y + card_h - 12) - text_top
        if len(lines_s2) <= 2 and len(lines_s2) * 24 <= available_h:
            scale = 2
            line_step = 24
            lines = lines_s2
        else:
            scale = 1
            line_step = 16
            lines = self._wrap(message, max(1, inner_w // 6))[:4]

        block_h = len(lines) * line_step - (line_step - 7 * scale)
        y = text_top + max(0, (available_h - block_h) // 2)
        for line in lines:
            self.draw_text_centered(
                line,
                y,
                TEXT_PRIMARY,
                BG_SURFACE,
                scale=scale,
                box_x=card_x + 12,
                box_width=inner_w,
            )
            y += line_step
        self._draw_connection_status()

    def _make_decoder(self):
        kwargs = {
            "pixel_format": "RGB565_BE",
            "rotation": self.camera_rotation_deg,
            "block": False,
            "scale_width": self._decoder_scale_width,
            "scale_height": self._decoder_scale_height,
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

    def start_camera_preview(self):
        """Clear the previous UI once and frame the live camera viewport."""
        self._camera_frame_visible = False
        self.fill_rect(0, 0, self.width, self.height - CONNECTION_BAR_HEIGHT, BG_DARK)
        # Subtle recessed frame around the 224x168 camera preview area.
        fx = max(0, self.preview_x - 2)
        fy = max(0, self.preview_y - 2)
        fw = min(self.width - fx, self.preview_width + 4)
        fh = min(self.height - CONNECTION_BAR_HEIGHT - fy, self.preview_height + 4)
        self.draw_rect_border(fx, fy, fw, fh, BORDER_SUBTLE, 2)
        if self.width > self.preview_width + 40:
            # Subtle side accent rails in the landscape margins.
            self.fill_rect(14, self.preview_y + 34, 3, 100, BG_SURFACE_ALT)
            self.fill_rect(14, self.preview_y + 68, 3, 32, ACCENT_CYAN)
            self.fill_rect(self.width - 17, self.preview_y + 34, 3, 100, BG_SURFACE_ALT)
            self.fill_rect(self.width - 17, self.preview_y + 68, 3, 32, ACCENT_CYAN)
        self._draw_connection_status()

    def _decode_jpeg(self, jpeg_data):
        if self._decoder is None:
            self._decoder = self._make_decoder()
        info = self._decoder.get_img_info(jpeg_data)
        if not info or len(info) < 2:
            raise TFTDisplayError("JPEG decoder could not read camera dimensions")

        expected_decoded = (
            self._decoder_scale_width * self._decoder_scale_height * 2
        )
        decode_into = getattr(self._decoder, "decode_into", None)
        if decode_into is not None:
            # Newer mp_jpeg releases can decode into one reusable Python buffer.
            if self._framebuffer is None:
                try:
                    self._framebuffer = bytearray(expected_decoded)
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
            if len(pixels) != expected_decoded:
                raise TFTDisplayError(
                    "JPEG decoder returned {} bytes, expected {}".format(
                        len(pixels), expected_decoded
                    )
                )

        return pixels

    def show_jpeg(self, jpeg_data, probe=True):
        """Scale one camera JPEG to the aspect-correct preview region."""
        try:
            pixels = self._decode_jpeg(jpeg_data)
        except Exception:
            # Discard only the failed native decoder. Keep the TFT image and
            # reusable RGB buffer until the next complete frame is available.
            self._decoder = None
            raise

        if self._crop_offset or len(pixels) != self.preview_width * self.preview_height * 2:
            pixels = memoryview(pixels)[self._crop_offset:self._crop_end]

        if probe:
            # Sample the decoded frame before SPI transfer. This is inexpensive
            # for single shots and distinguishes a real image from an all-white
            # or all-black decoder output when diagnosing a blank TFT.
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
        self._camera_frame_visible = True

    def draw_scan_region(self, color=ACCENT_CYAN):
        """Draw crisp L-shaped viewfinder corner brackets over the face region."""
        region_width = self.preview_width * 7 // 10
        region_height = self.preview_height * 7 // 10
        rx = self.preview_x + (self.preview_width - region_width) // 2
        ry = self.preview_y + (self.preview_height - region_height) // 2
        arm = 22
        thick = 3
        # Top-left bracket.
        self.fill_rect(rx, ry, arm, thick, color)
        self.fill_rect(rx, ry, thick, arm, color)
        # Top-right bracket.
        self.fill_rect(rx + region_width - arm, ry, arm, thick, color)
        self.fill_rect(rx + region_width - thick, ry, thick, arm, color)
        # Bottom-left bracket.
        self.fill_rect(rx, ry + region_height - thick, arm, thick, color)
        self.fill_rect(rx, ry + region_height - arm, thick, arm, color)
        # Bottom-right bracket.
        self.fill_rect(
            rx + region_width - arm, ry + region_height - thick, arm, thick, color
        )
        self.fill_rect(
            rx + region_width - thick, ry + region_height - arm, thick, arm, color
        )

    def _show_camera_overlay(self, text, accent=ACCENT_CYAN):
        self.draw_scan_region(color=accent)
        overlay_y = (
            self.preview_y + self.preview_height
            if self.width < self.height
            else self.height - CONNECTION_BAR_HEIGHT - 34
        )
        self.fill_rect(0, overlay_y, self.width, 34, BG_SURFACE)
        self.fill_rect(0, overlay_y, self.width, 2, accent)
        clean = _ascii_upper(text)
        text_w = len(clean) * 12
        dot_size = 8
        gap = 10
        start_x = max(8, (self.width - (dot_size + gap + text_w)) // 2)
        self.draw_dot(start_x, overlay_y + 14, dot_size, accent)
        self.draw_text(clean, start_x + dot_size + gap, overlay_y + 10, TEXT_PRIMARY, BG_SURFACE, 2)

    def show_camera_overlay(self):
        """Keep the live face visible while guiding the operator."""
        self._show_camera_overlay("FACE IN BOX", accent=ACCENT_CYAN)

    def show_face_waiting_overlay(self, message):
        """Show the latest recognition feedback without clearing live video."""
        self._show_camera_overlay(message, accent=ACCENT_AMBER)

    def show_recognizing_overlay(self):
        self._show_camera_overlay("RECOGNIZING...", accent=ACCENT_AMBER)

    def show_attendance_result(self, result, source="FACE"):
        employee = result.get("employee") or {}
        name = (
            employee.get("full_name")
            or result.get("full_name")
            or employee.get("employee_code")
            or result.get("employee_code")
            or "UNKNOWN"
        )
        emp_code = employee.get("employee_code") or result.get("employee_code") or ""
        raw_action = _ascii_upper(result.get("attendance_action") or "COMPLETED")
        action_label = _humanize_label(raw_action)
        is_checkout = "OUT" in raw_action
        badge_bg = WARN_BG if is_checkout else SUCCESS_SURFACE
        badge_border = ACCENT_AMBER if is_checkout else SUCCESS_ACCENT
        badge_fg = ACCENT_AMBER if is_checkout else SUCCESS_BRIGHT
        source_text = _humanize_label(source)

        if self._camera_frame_visible:
            # Compact emerald overlay below the captured face photo.
            footer_y = self.preview_height if self.width < self.height else self.height - 76
            footer_height = self.height - CONNECTION_BAR_HEIGHT - footer_y
            self.fill_rect(0, footer_y, self.width, footer_height, SUCCESS_BG)
            self.fill_rect(0, footer_y, self.width, 3, SUCCESS_ACCENT)
            self.fill_rect(0, footer_y, 5, footer_height, SUCCESS_ACCENT)

            if self.width < self.height:
                self.draw_icon(_ICON_CHECK, 12, footer_y + 16, SUCCESS_BRIGHT, SUCCESS_BG, scale=2)
                self.draw_text(name, 48, footer_y + 18, TEXT_PRIMARY, SUCCESS_BG, 2)
                self._draw_pill(
                    action_label,
                    14,
                    footer_y + 54,
                    124,
                    24,
                    badge_fg,
                    badge_bg,
                    badge_border,
                    scale=1,
                )
                self.draw_text(
                    source_text,
                    14,
                    footer_y + 88,
                    ACCENT_CYAN,
                    SUCCESS_BG,
                    1,
                )
            else:
                self.draw_icon(
                    _ICON_CHECK,
                    11,
                    footer_y + (footer_height - 28) // 2 + 1,
                    SUCCESS_BRIGHT,
                    SUCCESS_BG,
                    scale=2,
                )
                clean_name = _ascii_upper(name)
                name_scale = 2 if len(clean_name) <= 21 else 1
                self.draw_text(
                    clean_name,
                    46,
                    footer_y + (8 if name_scale == 2 else 12),
                    TEXT_PRIMARY,
                    SUCCESS_BG,
                    name_scale,
                )
                pill_w = min(132, max(82, len(action_label) * 6 + 18))
                self._draw_pill(
                    action_label,
                    46,
                    footer_y + 31,
                    pill_w,
                    19,
                    badge_fg,
                    badge_bg,
                    badge_border,
                    scale=1,
                )
                meta_text = (
                    "{} - {}".format(_ascii_upper(emp_code), source_text)
                    if emp_code
                    else source_text
                )
                meta_x = max(46 + pill_w + 8, self.width - len(meta_text) * 6 - 10)
                if meta_x + 12 < self.width:
                    self.draw_text(
                        meta_text,
                        meta_x,
                        footer_y + 37,
                        ACCENT_CYAN,
                        SUCCESS_BG,
                        1,
                    )
        else:
            # Full-screen polished attendance confirmation card.
            content_h = self.height - CONNECTION_BAR_HEIGHT
            self.fill_rect(0, 0, self.width, content_h, BG_DARK)
            header_h = self._draw_header(
                "ATTENDANCE OK",
                SUCCESS_ACCENT,
                SUCCESS_SURFACE,
                icon=_ICON_CHECK,
            )
            card_x = 14
            card_y = header_h + 12
            card_w = self.width - 28
            card_h = content_h - card_y - 12
            self.fill_round_rect(card_x, card_y, card_w, card_h, BG_SURFACE, SUCCESS_ACCENT)
            self.fill_rect(card_x, card_y + 2, 4, card_h - 4, SUCCESS_ACCENT)

            clean_name = _ascii_upper(name)
            name_scale = 2 if len(clean_name) * 12 <= card_w - 24 else 1
            self.draw_text_centered(
                clean_name,
                card_y + 18,
                TEXT_PRIMARY,
                BG_SURFACE,
                scale=name_scale,
                box_x=card_x + 8,
                box_width=card_w - 16,
            )
            self.fill_rect(card_x + 20, card_y + 46, card_w - 40, 1, BORDER_SUBTLE)

            pill_w = min(card_w - 40, max(136, len(action_label) * 12 + 28))
            pill_x = card_x + (card_w - pill_w) // 2
            self._draw_pill(
                action_label,
                pill_x,
                card_y + 58,
                pill_w,
                32,
                badge_fg,
                badge_bg,
                badge_border,
                scale=2 if len(action_label) * 12 + 16 <= pill_w else 1,
            )

            footer_meta = (
                "ID: {}  |  {}".format(_ascii_upper(emp_code), source_text).replace("|", "/")
                if emp_code
                else "SOURCE: {}".format(source_text)
            )
            self.draw_text_centered(
                footer_meta,
                card_y + card_h - 24,
                TEXT_SECONDARY,
                BG_SURFACE,
                scale=1,
                box_x=card_x + 8,
                box_width=card_w - 16,
            )
        self._draw_connection_status()

    def show_access_result(self, result):
        """Render a fingerprint GRANTED/DENIED decision without attendance text."""
        self._camera_frame_visible = False
        granted = str(result.get("access_result") or "DENIED").upper() == "GRANTED"
        header_bg = SUCCESS_SURFACE if granted else ERROR_SURFACE
        accent = SUCCESS_ACCENT if granted else ERROR_ACCENT
        highlight = SUCCESS_BRIGHT if granted else ERROR_BRIGHT
        icon = _ICON_LOCK_OPEN if granted else _ICON_LOCK_CLOSED

        employee_name = result.get("full_name") or "UNKNOWN"
        title = "ACCESS GRANTED" if granted else "ACCESS DENIED"
        reason = _humanize_label(result.get("reason") or "UNKNOWN")
        raw_execution = _ascii_upper(result.get("execution_status") or "NOT EXECUTED")
        execution = _EXECUTION_LABELS.get(raw_execution, _humanize_label(raw_execution))

        content_h = self.height - CONNECTION_BAR_HEIGHT
        self.fill_rect(0, 0, self.width, content_h, BG_DARK)
        header_h = self._draw_header(title, accent, header_bg, icon=icon)

        card_x = 14
        card_y = header_h + 10
        card_w = self.width - 28
        card_h = content_h - card_y - 30
        self.fill_round_rect(card_x, card_y, card_w, card_h, BG_SURFACE, accent)
        self.fill_rect(card_x, card_y + 2, 4, card_h - 4, accent)

        clean_name = _ascii_upper(employee_name)
        name_scale = 2 if len(clean_name) * 12 <= card_w - 24 else 1
        self.draw_text_centered(
            clean_name,
            card_y + 14,
            ACCENT_AMBER if granted else TEXT_PRIMARY,
            BG_SURFACE,
            scale=name_scale,
            box_x=card_x + 8,
            box_width=card_w - 16,
        )
        self.fill_rect(card_x + 20, card_y + 40, card_w - 40, 1, BORDER_SUBTLE)

        self.draw_text_centered(
            reason,
            card_y + 52,
            highlight,
            BG_SURFACE,
            scale=1,
            box_x=card_x + 10,
            box_width=card_w - 20,
        )

        pill_w = min(card_w - 36, max(136, len(execution) * 6 + 24))
        pill_x = card_x + (card_w - pill_w) // 2
        self._draw_pill(
            execution,
            pill_x,
            card_y + card_h - 32,
            pill_w,
            22,
            TEXT_PRIMARY,
            BG_SURFACE_ALT,
            BORDER_SUBTLE,
            scale=1,
        )

        self.draw_text_centered(
            "FINGERPRINT ACCESS",
            content_h - 18,
            TEXT_SECONDARY,
            BG_DARK,
            scale=1,
        )
        self._draw_connection_status()

    def show_error(self, code, message=""):
        clean_code = _humanize_label(code or "ERROR")
        clean_msg = _ascii_upper(message or "TRY AGAIN")

        if self._camera_frame_visible:
            # Compact crimson overlay preserving the captured camera image above.
            footer_y = self.preview_height if self.width < self.height else self.height - 76
            footer_height = self.height - CONNECTION_BAR_HEIGHT - footer_y
            self.fill_rect(0, footer_y, self.width, footer_height, ERROR_BG)
            self.fill_rect(0, footer_y, self.width, 3, ERROR_ACCENT)
            self.fill_rect(0, footer_y, 5, footer_height, ERROR_ACCENT)
            self.draw_icon(
                _ICON_CROSS,
                11,
                footer_y + (footer_height - 28) // 2 + 1,
                ERROR_ACCENT,
                ERROR_BG,
                scale=2,
            )
            title_max_w = self.width - 54
            title_scale = 2 if len(clean_code) * 12 <= title_max_w else 1
            self.draw_text(
                clean_code,
                46,
                footer_y + (8 if title_scale == 2 else 11),
                TEXT_PRIMARY,
                ERROR_BG,
                title_scale,
            )
            lines = self._wrap(clean_msg, max(1, title_max_w // 6))
            self.draw_text(lines[0], 46, footer_y + 35, ERROR_BRIGHT, ERROR_BG, 1)
            if len(lines) > 1 and footer_height >= 56:
                self.draw_text(lines[1], 46, footer_y + 46, TEXT_SECONDARY, ERROR_BG, 1)
        else:
            # Full-screen error card when no camera frame is shown.
            content_h = self.height - CONNECTION_BAR_HEIGHT
            self.fill_rect(0, 0, self.width, content_h, BG_DARK)
            header_h = self._draw_header(
                clean_code,
                ERROR_ACCENT,
                ERROR_SURFACE,
                icon=_ICON_CROSS,
            )
            card_x = 14
            card_y = header_h + 14
            card_w = self.width - 28
            card_h = content_h - card_y - 14
            self.fill_round_rect(card_x, card_y, card_w, card_h, BG_SURFACE, ERROR_ACCENT)
            self.fill_rect(card_x, card_y + 2, 4, card_h - 4, ERROR_ACCENT)
            self.draw_icon(
                _ICON_ALERT,
                card_x + (card_w - 28) // 2,
                card_y + 14,
                ERROR_ACCENT,
                BG_SURFACE,
                scale=2,
            )
            self.fill_rect(card_x + 36, card_y + 52, card_w - 72, 1, BORDER_SUBTLE)
            inner_w = card_w - 24
            show_hint = "TRY" not in clean_msg
            text_top = card_y + 62
            text_bottom = card_y + card_h - (28 if show_hint else 14)
            available_h = max(16, text_bottom - text_top)
            lines_s2 = self._wrap(clean_msg, max(1, inner_w // 12))
            if len(lines_s2) <= 2 and len(lines_s2) * 24 <= available_h:
                scale = 2
                line_step = 24
                lines = lines_s2
            else:
                scale = 1
                line_step = 16
                lines = self._wrap(clean_msg, max(1, inner_w // 6))[:3]
            block_h = len(lines) * line_step - (line_step - 7 * scale)
            y = text_top + max(0, (available_h - block_h) // 2)
            for index, line in enumerate(lines):
                self.draw_text_centered(
                    line,
                    y,
                    ERROR_BRIGHT if index == 0 else TEXT_PRIMARY,
                    BG_SURFACE,
                    scale=scale,
                    box_x=card_x + 12,
                    box_width=inner_w,
                )
                y += line_step
            if show_hint:
                self.draw_text_centered(
                    "PLEASE TRY AGAIN",
                    card_y + card_h - 22,
                    TEXT_SECONDARY,
                    BG_SURFACE,
                    scale=1,
                    box_x=card_x + 12,
                    box_width=inner_w,
                )
        self._draw_connection_status()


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
