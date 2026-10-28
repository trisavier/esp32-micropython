"""Driver LCD HD44780 1602 qua module I2C PCF8574 cho MicroPython."""

import time


_VIETNAMESE_MAP = {}
for _letters, _replacement in (
    ("àáạảãâầấậẩẫăằắặẳẵ", "a"),
    ("ÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴ", "A"),
    ("èéẹẻẽêềếệểễ", "e"),
    ("ÈÉẸẺẼÊỀẾỆỂỄ", "E"),
    ("ìíịỉĩ", "i"),
    ("ÌÍỊỈĨ", "I"),
    ("òóọỏõôồốộổỗơờớợởỡ", "o"),
    ("ÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠ", "O"),
    ("ùúụủũưừứựửữ", "u"),
    ("ÙÚỤỦŨƯỪỨỰỬỮ", "U"),
    ("ỳýỵỷỹ", "y"),
    ("ỲÝỴỶỸ", "Y"),
    ("đ", "d"),
    ("Đ", "D"),
):
    for _letter in _letters:
        _VIETNAMESE_MAP[_letter] = _replacement


class LCD1602I2C:
    # Anh xa chan pho bien cua backpack PCF8574:
    # P0=RS, P1=RW, P2=E, P3=backlight, P4..P7=D4..D7.
    _RS = 0x01
    _ENABLE = 0x04
    _BACKLIGHT = 0x08

    def __init__(self, i2c, address=0x27, columns=16, rows=2,
                 backlight=True):
        self.i2c = i2c
        self.address = address
        self.columns = columns
        self.rows = rows
        self._backlight = self._BACKLIGHT if backlight else 0
        self._initialize()

    def _write_expander(self, value):
        self.i2c.writeto(
            self.address,
            bytes(((value | self._backlight) & 0xFF,)),
        )

    def _pulse_enable(self, value):
        self._write_expander(value | self._ENABLE)
        time.sleep_us(1)
        self._write_expander(value & ~self._ENABLE)
        time.sleep_us(50)

    def _write4(self, nibble, mode=0):
        value = ((nibble & 0x0F) << 4) | mode
        self._write_expander(value)
        self._pulse_enable(value)

    def _send(self, value, mode=0):
        self._write4((value >> 4) & 0x0F, mode)
        self._write4(value & 0x0F, mode)

    def _initialize(self):
        # Trinh tu khoi tao 4-bit theo datasheet HD44780.
        time.sleep_ms(50)
        self._write4(0x03)
        time.sleep_ms(5)
        self._write4(0x03)
        time.sleep_us(150)
        self._write4(0x03)
        self._write4(0x02)

        self.command(0x28)  # 4-bit, 2 dong, font 5x8
        self.command(0x08)  # Tat hien thi trong luc cau hinh
        self.clear()
        self.command(0x06)  # Tang dia chi con tro, khong dich man hinh
        self.command(0x0C)  # Bat hien thi, tat con tro

    def command(self, value):
        self._send(value, 0)

    def write_char(self, character):
        character = _VIETNAMESE_MAP.get(character, character)
        code = ord(character)
        # LCD ky tu co ban khong hien thi duoc tieng Viet Unicode.
        if code < 32 or code > 126:
            code = ord("?")
        self._send(code, self._RS)

    def clear(self):
        self.command(0x01)
        time.sleep_ms(2)

    def home(self):
        self.command(0x02)
        time.sleep_ms(2)

    def set_cursor(self, column, row):
        row_offsets = (0x00, 0x40, 0x14, 0x54)
        row = min(max(row, 0), self.rows - 1)
        column = min(max(column, 0), self.columns - 1)
        self.command(0x80 | (row_offsets[row] + column))

    def write(self, text):
        for character in str(text):
            self.write_char(character)

    def write_line(self, row, text):
        value = str(text)[:self.columns]
        value += " " * (self.columns - len(value))
        self.set_cursor(0, row)
        self.write(value)

    def show(self, line1="", line2=""):
        self.write_line(0, line1)
        if self.rows > 1:
            self.write_line(1, line2)

    def backlight(self, enabled=True):
        self._backlight = self._BACKLIGHT if enabled else 0
        self._write_expander(0)
