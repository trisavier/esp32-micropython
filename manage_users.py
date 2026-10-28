"""Quan ly nguoi dung: mot nguoi gom mot the RFID va mot van tay."""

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

import config
from as608 import AS608
from mfrc522 import MFRC522
from mqtt_client import MQTTClient
from user_store import UserStore


def setting(name, default):
    return getattr(config, name, default)


def require_ok(sensor, status, action):
    if status != AS608.OK:
        raise RuntimeError("%s: %s" % (action, sensor.describe_status(status)))


def device_id():
    configured = setting("DEVICE_ID", None)
    if configured:
        return configured
    return "esp32-" + binascii.hexlify(machine.unique_id()).decode()


def sync_users_to_mqtt():
    """Gui snapshot retained de chuong trinh tren PC cap nhat users.json."""
    ssid = setting("WIFI_SSID", "CHANGE_ME")
    if not ssid or ssid == "CHANGE_ME":
        raise RuntimeError("hay sua WIFI_SSID trong config.py")

    wlan = network.WLAN(network.STA_IF)
    wlan.active(True)
    if not wlan.isconnected():
        print("Dang ket noi Wi-Fi de dong bo users.json...")
        wlan.connect(ssid, setting("WIFI_PASSWORD", ""))
        deadline = time.ticks_add(
            time.ticks_ms(), int(setting("WIFI_TIMEOUT_SECONDS", 15)) * 1000
        )
        while not wlan.isconnected():
            if time.ticks_diff(deadline, time.ticks_ms()) <= 0:
                raise RuntimeError("het thoi gian ket noi Wi-Fi")
            time.sleep_ms(200)

    current_device_id = device_id()
    prefix = setting("MQTT_TOPIC_PREFIX", "esp32/access").rstrip("/")
    topic = "%s/%s/users" % (prefix, current_device_id)
    client = MQTTClient(
        "admin-" + current_device_id,
        setting("MQTT_HOST", "192.x.x.x"),
        port=int(setting("MQTT_PORT", 1883)),
        user=setting("MQTT_USER", None),
        password=setting("MQTT_PASSWORD", None),
        keepalive=int(setting("MQTT_KEEPALIVE", 60)),
    )
    try:
        client.connect()
        client.publish(topic, json.dumps(UserStore().load()), retain=True)
        time.sleep_ms(100)
        print("Da dong bo users.json qua MQTT topic:", topic)
    finally:
        client.disconnect()


def try_sync_users():
    try:
        sync_users_to_mqtt()
    except Exception as error:
        print("CANH BAO: chua dong bo duoc JSON ve PC:", error)
        print("Du lieu tren ESP32 van duoc luu an toan; chon muc 4 de thu lai.")


def create_fingerprint_sensor():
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
    require_ok(sensor, sensor.verify_password(), "xac thuc AS608")
    status, parameters = sensor.read_system_parameters()
    require_ok(sensor, status, "doc tham so AS608")
    status, count = sensor.template_count()
    require_ok(sensor, status, "dem van tay")
    print("AS608 san sang. Da luu %d/%d mau." % (
        count, parameters["capacity"]
    ))
    return sensor, parameters["capacity"]


def create_rfid_reader():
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
        raise RuntimeError("RC522 khong phan hoi, kiem tra day SPI")
    print("RC522 san sang, version=0x%02X" % version)
    return reader


def wait_and_capture(sensor, buffer_id, message):
    print(message)
    while True:
        status = sensor.get_image()
        if status == AS608.NO_FINGER:
            time.sleep_ms(150)
            continue
        require_ok(sensor, status, "chup anh")
        require_ok(sensor, sensor.image_to_template(buffer_id), "tao dac trung")
        print("Da lay mau lan", buffer_id)
        return


def wait_remove(sensor):
    print("Nha ngon tay ra...")
    while sensor.get_image() != AS608.NO_FINGER:
        time.sleep_ms(150)
    time.sleep_ms(500)


def register_user():
    store = UserStore()

    # Dung dung thu tu yeu cau: quet the truoc, sau do moi lay van tay.
    reader = create_rfid_reader()
    print("\nBUOC 1/2: Dat the RFID cua nguoi can dang ky len RC522...")
    uid = None
    while uid is None:
        uid = reader.read_uid()
        time.sleep_ms(100)
    uid_text = MFRC522.uid_to_hex(uid)
    print("Da doc UID:", uid_text)
    existing = store.find_by_rfid_uid(uid_text)
    if existing:
        print("The nay da thuoc ve:", existing["name"])
        return

    name = input("Nhap ten nguoi dung: ").strip()
    if not name:
        raise ValueError("ten nguoi dung khong duoc de trong")

    sensor, capacity = create_fingerprint_sensor()
    finger_id = store.next_finger_id(capacity)
    print("He thong tu chon fingerprint ID:", finger_id)
    print("\nBUOC 2/2: Dang ky van tay cho", name)
    wait_and_capture(sensor, 1, "Dat ngon tay len AS608 (lan 1)...")
    wait_remove(sensor)
    wait_and_capture(sensor, 2, "Dat LAI CUNG ngon tay (lan 2)...")
    require_ok(sensor, sensor.create_model(), "ghep hai mau")
    require_ok(sensor, sensor.store_model(finger_id, 1), "luu mau")

    person = store.register_user(name, finger_id, uid_text)
    print("\nDANG KY THANH CONG")
    print("Ten:", person["name"])
    print("RFID UID:", person["rfid_uid"])
    print("Fingerprint ID:", person["finger_id"])
    print("Da cap nhat /users.json")
    try_sync_users()


def clear_all():
    store = UserStore()
    sensor, _ = create_fingerprint_sensor()
    data = store.load()
    print("So nguoi trong users.json:", len(data["users"]))
    confirmation = input(
        "Nhap XOA TAT CA de xoa moi nguoi, the va van tay: "
    )
    if confirmation.strip().upper() != "XOA TAT CA":
        print("Da huy, khong co du lieu nao bi xoa.")
        return
    require_ok(sensor, sensor.empty_database(), "xoa thu vien van tay")
    store.clear_all_credentials()
    print("Da xoa toan bo van tay AS608 va nguoi dung trong /users.json")
    try_sync_users()


def show_users():
    users = UserStore().load()["users"]
    if not users:
        print("Chua co nguoi dung nao.")
        return
    print("\nDANH SACH NGUOI DUNG")
    for user_id in sorted(users.keys(), key=lambda value: int(value)):
        person = users[user_id]
        print(
            "ID = %s | Ten = %s | UID = %s | Enabled = %s" % (
                person["finger_id"],
                person["name"],
                person["rfid_uid"],
                person.get("enabled", True),
            )
        )


def main():
    print("\n=== QUAN LY NGUOI DUNG ===")
    print("1. Dang ky mot nguoi (quet the -> quet van tay)")
    print("2. Xem danh sach")
    print("3. Xoa tat ca")
    print("4. Dong bo users.json ve may tinh qua MQTT")
    choice = input("Chon 1, 2, 3 hoac 4: ").strip()
    if choice == "1":
        register_user()
    elif choice == "2":
        show_users()
    elif choice == "3":
        clear_all()
    elif choice == "4":
        sync_users_to_mqtt()
    else:
        print("Lua chon khong hop le.")


if __name__ == "__main__":
    main()

