"""Chuong trinh chinh: doc AS608/RC522 va gui su kien len MQTT."""

import gc
import time
import machine
import network

try:
    import ujson as json
except ImportError:
    import json

try:
    import ubinascii as binascii
except ImportError:
    import binascii

import config as cfg
from as608 import AS608, AS608CommunicationError
from fingerprint_manager import FingerprintManager
from lcd1602_i2c import LCD1602I2C
from mfrc522 import MFRC522
from mqtt_client import MQTTClient
from user_store import UserStore


def setting(name, default=None):
    return getattr(cfg, name, default)


def make_device_id():
    configured = setting("DEVICE_ID")
    if configured:
        return configured
    return "esp32-" + binascii.hexlify(machine.unique_id()).decode()


class AccessDisplay:
    """Quan ly noi dung LCD va tranh ghi lai man hinh lien tuc."""

    def __init__(self, lcd):
        self.lcd = lcd
        self.last_lines = None
        self.hold_until_ms = None

    def show(self, line1, line2="", hold_ms=0):
        if not self.lcd:
            return
        now = time.ticks_ms()
        self.hold_until_ms = (
            time.ticks_add(now, hold_ms) if hold_ms > 0 else None
        )
        lines = (line1, line2)
        if lines == self.last_lines:
            return
        try:
            self.lcd.show(line1, line2)
            self.last_lines = lines
        except Exception as error:
            print("[LCD] Mat ket noi:", error)
            self.lcd = None

    def show_access_result(self, granted, person=None, source=""):
        if granted:
            detail = person.get("name", "Xin chao") if person else "Xin chao"
            self.show("DIEM DANH OK", detail, hold_ms=3000)
            return
        if source == "rfid":
            detail = "The chua dang ky"
        else:
            detail = "Van tay khong co"
        self.show("TU CHOI", detail, hold_ms=2500)

    def service(self, net):
        if not self.lcd:
            return
        now = time.ticks_ms()
        if (self.hold_until_ms is not None and
                time.ticks_diff(now, self.hold_until_ms) < 0):
            return
        self.hold_until_ms = None

        if net.client:
            self.show("SAN SANG", "Quet the/van tay")
        elif net.wlan.isconnected():
            self.show("WIFI DA KET NOI", "Dang noi MQTT...")
        elif net.wifi_connecting:
            self.show("DANG NOI WIFI", "Vui long cho...")
        else:
            self.show("CHUA KET NOI", "WiFi / MQTT")


class AccessLEDs:
    """Bat LED xanh/do theo ket qua ma khong chan vong lap chinh."""

    def __init__(self, green_pin, red_pin, active_high=True,
                 duration_ms=1500):
        self.active_value = 1 if active_high else 0
        self.inactive_value = 0 if active_high else 1
        self.duration_ms = int(duration_ms)
        self.green = (
            machine.Pin(green_pin, machine.Pin.OUT)
            if green_pin is not None else None
        )
        self.red = (
            machine.Pin(red_pin, machine.Pin.OUT)
            if red_pin is not None else None
        )
        self.off_at_ms = None
        self.off()

    def _write(self, pin, active):
        if pin:
            pin.value(self.active_value if active else self.inactive_value)

    def off(self):
        self._write(self.green, False)
        self._write(self.red, False)
        self.off_at_ms = None

    def show_result(self, granted):
        self._write(self.green, bool(granted))
        self._write(self.red, not granted)
        self.off_at_ms = time.ticks_add(time.ticks_ms(), self.duration_ms)

    def service(self):
        if (self.off_at_ms is not None and
                time.ticks_diff(time.ticks_ms(), self.off_at_ms) >= 0):
            self.off()


class NetworkManager:
    def __init__(self, device_id):
        self.device_id = device_id
        self.wlan = network.WLAN(network.STA_IF)
        self.client = None
        self.next_retry_ms = 0
        self.last_ping_ms = time.ticks_ms()
        self.wifi_deadline_ms = 0
        self.wifi_connecting = False
        self.wifi_reported = False
        self.command_handler = None
        prefix = setting("MQTT_TOPIC_PREFIX", "esp32/access").rstrip("/")
        self.event_topic = "%s/%s/events" % (prefix, device_id)
        self.status_topic = "%s/%s/status" % (prefix, device_id)
        self.users_topic = "%s/%s/users" % (prefix, device_id)
        self.command_topic = "%s/%s/commands/#" % (prefix, device_id)
        self.enrollment_status_topic = "%s/%s/enroll/status" % (
            prefix, device_id
        )

    def set_command_handler(self, handler):
        self.command_handler = handler

    def _on_mqtt_message(self, topic, payload):
        try:
            topic_text = topic.decode()
            action = topic_text.rsplit("/", 1)[-1]
            data = json.loads(payload.decode()) if payload else {}
            if not isinstance(data, dict):
                raise ValueError("payload lenh phai la JSON object")
            print("[MQTT] Lenh:", action, data)
            if self.command_handler:
                self.command_handler(action, data)
        except Exception as error:
            print("[MQTT] Lenh khong hop le:", error)

    def _wifi_connect(self):
        ssid = setting("WIFI_SSID", "CHANGE_ME")
        if not ssid or ssid == "CHANGE_ME":
            raise RuntimeError("hay sua WIFI_SSID trong config.py")
        self.wlan.active(True)
        if self.wlan.isconnected():
            self.wifi_connecting = False
            if not self.wifi_reported:
                print("[WiFi] IP:", self.wlan.ifconfig()[0])
                self.wifi_reported = True
            return True

        now = time.ticks_ms()
        if not self.wifi_connecting:
            print("[WiFi] Dang ket noi", ssid)
            self.wlan.connect(ssid, setting("WIFI_PASSWORD", ""))
            self.wifi_deadline_ms = time.ticks_add(
                now, int(setting("WIFI_TIMEOUT_SECONDS", 15)) * 1000
            )
            self.wifi_connecting = True
            return False
        if time.ticks_diff(self.wifi_deadline_ms, now) <= 0:
            self.wlan.disconnect()
            self.wifi_connecting = False
            self.wifi_reported = False
            raise RuntimeError("het thoi gian ket noi Wi-Fi")
        return False

    def _mqtt_connect(self):
        client = MQTTClient(
            self.device_id,
            setting("MQTT_HOST"),
            port=setting("MQTT_PORT", 1883),
            user=setting("MQTT_USER"),
            password=setting("MQTT_PASSWORD"),
            keepalive=setting("MQTT_KEEPALIVE", 60),
        )
        client.set_callback(self._on_mqtt_message)
        offline = json.dumps({"state": "offline", "device_id": self.device_id})
        client.set_last_will(self.status_topic, offline, retain=True)
        client.connect()
        client.subscribe(self.command_topic)
        online = json.dumps({"state": "online", "device_id": self.device_id})
        client.publish(self.status_topic, online, retain=True)
        # Snapshot retained giup chuong trinh PC tu dong dong bo users.json.
        client.publish(
            self.users_topic,
            json.dumps(UserStore().load()),
            retain=True,
        )
        self.client = client
        self.last_ping_ms = time.ticks_ms()
        print("[MQTT] Da ket noi:", setting("MQTT_HOST"))
        print("[MQTT] Topic su kien:", self.event_topic)
        print("[MQTT] Nhan lenh:", self.command_topic)

    def _drop_client(self):
        if self.client:
            self.client.disconnect()
        self.client = None

    def service(self):
        now = time.ticks_ms()
        if self.client and not self.wlan.isconnected():
            print("[NET] Mat Wi-Fi")
            self._drop_client()
            self.wifi_reported = False

        if self.client:
            try:
                self.client.check_msg()
            except Exception as error:
                print("[MQTT] Loi nhan lenh:", error)
                self._drop_client()
                self.next_retry_ms = time.ticks_add(now, 5000)
                return
            ping_after_ms = max(10, setting("MQTT_KEEPALIVE", 60) // 2) * 1000
            if time.ticks_diff(now, self.last_ping_ms) >= ping_after_ms:
                try:
                    self.client.ping()
                    self.last_ping_ms = now
                except Exception as error:
                    print("[MQTT] Mat ket noi:", error)
                    self._drop_client()
                    self.next_retry_ms = time.ticks_add(now, 5000)
            return

        if time.ticks_diff(now, self.next_retry_ms) < 0:
            return
        try:
            if not self._wifi_connect():
                return
            self._mqtt_connect()
        except Exception as error:
            print("[NET] Chua ket noi duoc:", error)
            self._drop_client()
            self.next_retry_ms = time.ticks_add(time.ticks_ms(), 10000)

    def publish_event(self, event):
        event["device_id"] = self.device_id
        event["uptime_ms"] = time.ticks_ms()
        payload = json.dumps(event)
        print("[EVENT]", payload)
        if not self.client:
            print("[MQTT] Dang offline, su kien chi duoc in ra REPL")
            return False
        try:
            self.client.publish(self.event_topic, payload)
            return True
        except Exception as error:
            print("[MQTT] Gui that bai:", error)
            self._drop_client()
            self.next_retry_ms = time.ticks_add(time.ticks_ms(), 5000)
            return False

    def publish_users_snapshot(self):
        if not self.client:
            return False
        try:
            self.client.publish(
                self.users_topic,
                json.dumps(UserStore().load()),
                retain=True,
            )
            return True
        except Exception as error:
            print("[MQTT] Gui users that bai:", error)
            self._drop_client()
            return False

    def publish_enrollment_status(self, status):
        if not self.client:
            print("[ENROLL] MQTT offline, status:", status)
            return False
        try:
            self.client.publish(
                self.enrollment_status_topic,
                json.dumps(status),
                retain=True,
            )
            return True
        except Exception as error:
            print("[MQTT] Gui trang thai dang ky that bai:", error)
            self._drop_client()
            return False


def create_fingerprint_sensor():
    if not setting("ENABLE_FINGERPRINT", True):
        return None
    uart = machine.UART(
        setting("AS608_UART_ID", 2),
        baudrate=setting("AS608_BAUDRATE", 57600),
        bits=8,
        parity=None,
        stop=1,
        tx=machine.Pin(setting("AS608_TX_PIN", 17)),
        rx=machine.Pin(setting("AS608_RX_PIN", 16)),
        timeout=100,
    )
    sensor = AS608(
        uart,
        password=setting("AS608_PASSWORD", 0),
        search_capacity=setting("AS608_SEARCH_CAPACITY", 300),
    )
    status = sensor.verify_password()
    if status != AS608.OK:
        raise RuntimeError("AS608: " + AS608.describe_status(status))
    status, parameters = sensor.read_system_parameters()
    if status == AS608.OK:
        print("[AS608] San sang, suc chua:", parameters["capacity"])
        sensor.capacity = parameters["capacity"]
    status, count = sensor.template_count()
    if status == AS608.OK:
        print("[AS608] So van tay da luu:", count)
    return sensor


def create_rfid_reader():
    if not setting("ENABLE_RFID", True):
        return None
    spi = machine.SPI(
        setting("RFID_SPI_ID", 2),
        baudrate=setting("RFID_SPI_BAUDRATE", 1_000_000),
        polarity=0,
        phase=0,
        sck=machine.Pin(setting("RFID_SCK_PIN", 18)),
        mosi=machine.Pin(setting("RFID_MOSI_PIN", 23)),
        miso=machine.Pin(setting("RFID_MISO_PIN", 19)),
    )
    reader = MFRC522(
        spi,
        machine.Pin(setting("RFID_CS_PIN", 5)),
        machine.Pin(setting("RFID_RST_PIN", 4)),
    )
    version = reader.version()
    if version in (0x00, 0xFF):
        raise RuntimeError(
            "RC522 khong phan hoi (version=0x%02X), kiem tra day SPI" % version
        )
    print("[RC522] San sang, version=0x%02X" % version)
    return reader


def create_lcd():
    if not setting("ENABLE_LCD", True):
        return None
    i2c = machine.SoftI2C(
        scl=machine.Pin(setting("LCD_SCL_PIN", 22)),
        sda=machine.Pin(setting("LCD_SDA_PIN", 21)),
        freq=setting("LCD_I2C_FREQUENCY", 100_000),
    )
    address = setting("LCD_I2C_ADDRESS", 0x27)
    devices = i2c.scan()
    if address not in devices:
        found = ", ".join(["0x%02X" % item for item in devices]) or "khong co"
        raise RuntimeError(
            "khong tim thay dia chi 0x%02X; I2C scan: %s" % (address, found)
        )
    lcd = LCD1602I2C(i2c, address=address, columns=16, rows=2)
    print("[LCD] San sang, dia chi 0x%02X" % address)
    return lcd


def create_access_leds():
    if not setting("ENABLE_STATUS_LEDS", True):
        return None
    leds = AccessLEDs(
        setting("GREEN_LED_PIN", 25),
        setting("RED_LED_PIN", 26),
        active_high=setting("LED_ACTIVE_HIGH", True),
        duration_ms=setting("LED_RESULT_DURATION_MS", 1500),
    )
    print("[LED] Xanh GPIO%s, do GPIO%s" % (
        setting("GREEN_LED_PIN", 25),
        setting("RED_LED_PIN", 26),
    ))
    return leds


def safe_create(name, creator):
    try:
        return creator()
    except Exception as error:
        print("[%s] Khoi tao that bai: %s" % (name, error))
        return None


def main():
    print("\n=== ESP32 AS608 + RC522 + LCD + MQTT ===")
    device_id = make_device_id()
    print("Device ID:", device_id)

    lcd = safe_create("LCD", create_lcd)
    access_leds = safe_create("LED", create_access_leds)
    display = AccessDisplay(lcd)
    display.show("DANG KHOI DONG", "Kiem tra...")

    fingerprint = safe_create("AS608", create_fingerprint_sensor)
    rfid = safe_create("RC522", create_rfid_reader)
    users = UserStore()
    net = NetworkManager(device_id)
    fingerprint_manager = FingerprintManager(
        fingerprint,
        users,
        display,
        net,
        rfid=rfid,
        timeout_seconds=setting("ENROLL_TIMEOUT_SECONDS", 90),
    )
    net.set_command_handler(fingerprint_manager.queue_command)

    if not fingerprint and not rfid:
        print("Khong co cam bien nao hoat dong; chuong trinh van thu ket noi MQTT.")
        display.show("LOI CAM BIEN", "Kiem tra ket noi", hold_ms=3000)

    finger_wait_remove = False
    last_finger_scan = time.ticks_ms()
    last_rfid_uid = None
    last_rfid_publish = time.ticks_add(time.ticks_ms(), -2000)
    last_gc = time.ticks_ms()

    while True:
        net.service()
        fingerprint_manager.service()
        display.service(net)
        if access_leds:
            access_leds.service()

        if rfid and not fingerprint_manager.active:
            try:
                uid = rfid.read_uid()
                if uid:
                    uid_text = MFRC522.uid_to_hex(uid)
                    now = time.ticks_ms()
                    # Chong lap neu the duoc giu sat anten hoac doc bi chap chon.
                    if (uid_text != last_rfid_uid or
                            time.ticks_diff(now, last_rfid_publish) >= 1500):
                        last_rfid_uid = uid_text
                        last_rfid_publish = now
                        person = users.find_by_rfid_uid(uid_text)
                        granted = bool(person and person.get("enabled", False))
                        event = {
                            "source": "rfid",
                            "result": "granted" if granted else "denied",
                            "uid": uid_text,
                        }
                        if person:
                            event["user_id"] = person["user_id"]
                            event["name"] = person["name"]
                            event["employee_id"] = person.get(
                                "employee_id", person["user_id"]
                            )
                        net.publish_event(event)
                        display.show_access_result(granted, person, "rfid")
                        if access_leds:
                            access_leds.show_result(granted)
            except Exception as error:
                print("[RC522] Loi khi doc:", error)

        now = time.ticks_ms()
        if (fingerprint and not fingerprint_manager.active and
                time.ticks_diff(now, last_finger_scan) >= setting(
            "FINGER_SCAN_INTERVAL_MS", 250
                )):
            last_finger_scan = now
            try:
                if finger_wait_remove:
                    if fingerprint.get_image() == AS608.NO_FINGER:
                        finger_wait_remove = False
                else:
                    status, finger_id, score = fingerprint.capture_and_search()
                    if status == AS608.OK:
                        finger_wait_remove = True
                        person = users.find_by_finger_id(finger_id)
                        granted = bool(person and person.get("enabled", False))
                        event = {
                            "source": "fingerprint",
                            "result": "granted" if granted else "denied",
                            "finger_id": finger_id,
                            "score": score,
                        }
                        if person:
                            event["user_id"] = person["user_id"]
                            event["name"] = person["name"]
                            event["employee_id"] = person.get(
                                "employee_id", person["user_id"]
                            )
                        net.publish_event(event)
                        display.show_access_result(
                            granted, person, "fingerprint"
                        )
                        if access_leds:
                            access_leds.show_result(granted)
                    elif status == AS608.NOT_FOUND:
                        finger_wait_remove = True
                        net.publish_event({
                            "source": "fingerprint",
                            "result": "not_found",
                        })
                        display.show_access_result(
                            False, None, "fingerprint"
                        )
                        if access_leds:
                            access_leds.show_result(False)
                    elif status not in (AS608.NO_FINGER, AS608.IMAGE_MESSY,
                                       AS608.FEATURE_FAIL, AS608.IMAGE_INVALID):
                        print("[AS608]", AS608.describe_status(status))
            except AS608CommunicationError as error:
                print("[AS608] Loi giao tiep:", error)
            except Exception as error:
                print("[AS608] Loi khi doc:", error)

        if time.ticks_diff(time.ticks_ms(), last_gc) >= 5000:
            gc.collect()
            last_gc = time.ticks_ms()
        time.sleep_ms(40)


if __name__ == "__main__":
    main()
