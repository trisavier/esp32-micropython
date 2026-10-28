"""Driver RC522/MFRC522 toi gian, chi doc UID the ISO/IEC 14443A."""

import time


class MFRC522:
    OK = 0
    NOTAG = 1
    ERROR = 2

    # PCD commands
    PCD_IDLE = 0x00
    PCD_CALC_CRC = 0x03
    PCD_TRANSCEIVE = 0x0C
    PCD_SOFT_RESET = 0x0F

    # PICC commands
    PICC_REQIDL = 0x26
    PICC_ANTICOLL_CL1 = 0x93
    PICC_ANTICOLL_CL2 = 0x95
    PICC_ANTICOLL_CL3 = 0x97
    PICC_HALT = 0x50

    # Registers
    COMMAND_REG = 0x01
    COM_I_EN_REG = 0x02
    COM_IRQ_REG = 0x04
    DIV_IRQ_REG = 0x05
    ERROR_REG = 0x06
    STATUS2_REG = 0x08
    FIFO_DATA_REG = 0x09
    FIFO_LEVEL_REG = 0x0A
    CONTROL_REG = 0x0C
    BIT_FRAMING_REG = 0x0D
    MODE_REG = 0x11
    TX_CONTROL_REG = 0x14
    TX_ASK_REG = 0x15
    CRC_RESULT_H_REG = 0x21
    CRC_RESULT_L_REG = 0x22
    T_MODE_REG = 0x2A
    T_PRESCALER_REG = 0x2B
    T_RELOAD_H_REG = 0x2C
    T_RELOAD_L_REG = 0x2D
    VERSION_REG = 0x37

    def __init__(self, spi, cs_pin, rst_pin):
        self.spi = spi
        self.cs = cs_pin
        self.rst = rst_pin
        self.cs.init(self.cs.OUT, value=1)
        self.rst.init(self.rst.OUT, value=1)
        self._reset()
        self._write_reg(self.T_MODE_REG, 0x8D)
        self._write_reg(self.T_PRESCALER_REG, 0x3E)
        self._write_reg(self.T_RELOAD_L_REG, 30)
        self._write_reg(self.T_RELOAD_H_REG, 0)
        self._write_reg(self.TX_ASK_REG, 0x40)
        self._write_reg(self.MODE_REG, 0x3D)
        self.antenna_on()

    def _write_reg(self, register, value):
        self.cs.off()
        self.spi.write(bytes((((register << 1) & 0x7E), value & 0xFF)))
        self.cs.on()

    def _read_reg(self, register):
        self.cs.off()
        self.spi.write(bytes((((register << 1) & 0x7E) | 0x80,)))
        value = self.spi.read(1)[0]
        self.cs.on()
        return value

    def _set_mask(self, register, mask):
        self._write_reg(register, self._read_reg(register) | mask)

    def _clear_mask(self, register, mask):
        self._write_reg(register, self._read_reg(register) & (~mask & 0xFF))

    def _reset(self):
        self.rst.off()
        time.sleep_ms(2)
        self.rst.on()
        time.sleep_ms(50)
        self._write_reg(self.COMMAND_REG, self.PCD_SOFT_RESET)
        time.sleep_ms(50)

    def antenna_on(self):
        if (self._read_reg(self.TX_CONTROL_REG) & 0x03) != 0x03:
            self._set_mask(self.TX_CONTROL_REG, 0x03)

    def version(self):
        return self._read_reg(self.VERSION_REG)

    def _communicate(self, command, data):
        if command == self.PCD_TRANSCEIVE:
            irq_enable = 0x77
            wait_irq = 0x30
        else:
            irq_enable = 0x12
            wait_irq = 0x10

        self._write_reg(self.COM_I_EN_REG, irq_enable | 0x80)
        self._clear_mask(self.COM_IRQ_REG, 0x80)
        self._set_mask(self.FIFO_LEVEL_REG, 0x80)
        self._write_reg(self.COMMAND_REG, self.PCD_IDLE)

        for value in data:
            self._write_reg(self.FIFO_DATA_REG, value)

        self._write_reg(self.COMMAND_REG, command)
        if command == self.PCD_TRANSCEIVE:
            self._set_mask(self.BIT_FRAMING_REG, 0x80)

        loops = 2000
        irq = 0
        while loops:
            irq = self._read_reg(self.COM_IRQ_REG)
            loops -= 1
            if (irq & 0x01) or (irq & wait_irq):
                break

        self._clear_mask(self.BIT_FRAMING_REG, 0x80)
        if not loops or (irq & 0x01):
            return self.NOTAG, [], 0
        if self._read_reg(self.ERROR_REG) & 0x1B:
            return self.ERROR, [], 0

        result = []
        bit_length = 0
        if command == self.PCD_TRANSCEIVE:
            fifo_count = self._read_reg(self.FIFO_LEVEL_REG)
            last_bits = self._read_reg(self.CONTROL_REG) & 0x07
            bit_length = ((fifo_count - 1) * 8 + last_bits) if last_bits else fifo_count * 8
            fifo_count = max(1, min(fifo_count, 64))
            for _ in range(fifo_count):
                result.append(self._read_reg(self.FIFO_DATA_REG))
        return self.OK, result, bit_length

    def request(self, request_mode=PICC_REQIDL):
        self._write_reg(self.BIT_FRAMING_REG, 0x07)
        status, data, bits = self._communicate(
            self.PCD_TRANSCEIVE, [request_mode]
        )
        if status != self.OK or bits != 0x10:
            return self.NOTAG, None
        return self.OK, data

    def _anticollision_level(self, select_code):
        self._write_reg(self.BIT_FRAMING_REG, 0x00)
        status, data, _ = self._communicate(
            self.PCD_TRANSCEIVE, [select_code, 0x20]
        )
        if status != self.OK or len(data) != 5:
            return self.ERROR, None

        check = 0
        for value in data[:4]:
            check ^= value
        if check != data[4]:
            return self.ERROR, None
        return self.OK, bytes(data)

    def anticollision(self):
        """Doc block cascade level 1; giu API don gian cho code cu."""
        status, block = self._anticollision_level(self.PICC_ANTICOLL_CL1)
        if status != self.OK:
            return status, None
        return self.OK, block[:4]

    def _select_level(self, select_code, block):
        frame = [select_code, 0x70]
        frame.extend(block)
        frame.extend(self._calculate_crc(frame))
        status, response, bits = self._communicate(self.PCD_TRANSCEIVE, frame)
        if status != self.OK or bits != 0x18 or len(response) < 1:
            return self.ERROR, None
        return self.OK, response[0]  # SAK

    def _calculate_crc(self, data):
        self._clear_mask(self.DIV_IRQ_REG, 0x04)
        self._set_mask(self.FIFO_LEVEL_REG, 0x80)
        for value in data:
            self._write_reg(self.FIFO_DATA_REG, value)
        self._write_reg(self.COMMAND_REG, self.PCD_CALC_CRC)

        deadline = time.ticks_add(time.ticks_ms(), 100)
        while time.ticks_diff(deadline, time.ticks_ms()) > 0:
            if self._read_reg(self.DIV_IRQ_REG) & 0x04:
                return [
                    self._read_reg(self.CRC_RESULT_L_REG),
                    self._read_reg(self.CRC_RESULT_H_REG),
                ]
        return [0, 0]

    def halt(self):
        frame = [self.PICC_HALT, 0x00]
        frame.extend(self._calculate_crc(frame))
        self._communicate(self.PCD_TRANSCEIVE, frame)

    def read_uid(self):
        status, _ = self.request()
        if status != self.OK:
            return None

        uid = bytearray()
        for select_code in (
            self.PICC_ANTICOLL_CL1,
            self.PICC_ANTICOLL_CL2,
            self.PICC_ANTICOLL_CL3,
        ):
            status, block = self._anticollision_level(select_code)
            if status != self.OK:
                return None
            status, sak = self._select_level(select_code, block)
            if status != self.OK:
                return None

            # 0x88 la Cascade Tag, khong phai mot byte cua UID.
            if block[0] == 0x88:
                uid.extend(block[1:4])
            else:
                uid.extend(block[:4])

            if not (sak & 0x04):
                break
        else:
            return None

        self.halt()
        return bytes(uid)

    @staticmethod
    def uid_to_hex(uid):
        return ":".join("%02X" % value for value in uid)
