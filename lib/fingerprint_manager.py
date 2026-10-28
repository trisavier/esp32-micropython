"""Xu ly lenh quan ly van tay va the RFID nhan tu MQTT."""

import time

from as608 import AS608
from mfrc522 import MFRC522


class FingerprintManager:
    def __init__(self, sensor, store, display, network, rfid=None,
                 timeout_seconds=90):
        self.sensor = sensor
        self.rfid = rfid
        self.store = store
        self.display = display
        self.network = network
        self.timeout_seconds = timeout_seconds
        self.pending = None
        self.current = None
        self.state = "idle"
        self.deadline_ms = 0
        self.step_ready_ms = 0

    @property
    def active(self):
        return self.current is not None

    def queue_command(self, action, data):
        if self.pending is not None:
            self._publish_status("busy", "Dang xu ly mot lenh khac", data)
            return
        if self.active:
            self._publish_status("busy", "Dang dang ky thong tin", data)
            return
        self.pending = (action, data)

    def _publish_status(self, state, message, data=None):
        source = data or self.current or {}
        payload = {
            "state": state,
            "message": message,
            "employee_id": source.get("employee_id", ""),
            "name": source.get("name", ""),
            "command_id": source.get("command_id", ""),
        }
        if source.get("finger_id") is not None:
            payload["finger_id"] = source["finger_id"]
        self.network.publish_enrollment_status(payload)

    def _fail(self, message, data=None):
        print("[ENROLL] Loi:", message)
        self._publish_status("error", message, data)
        self.display.show("THEM THAT BAI", message, hold_ms=3500)
        self.current = None
        self.state = "idle"

    def _validate_identity(self, data):
        employee_id = str(data.get("employee_id", "")).strip()
        name = str(data.get("name", "")).strip()
        if not employee_id or len(employee_id) > 32:
            raise ValueError("ma nhan vien khong hop le")
        if not name or len(name) > 64:
            raise ValueError("ten nhan vien khong hop le")
        data["employee_id"] = employee_id
        data["name"] = name

    def _start_enrollment(self, data):
        if not self.sensor:
            raise RuntimeError("cam bien AS608 khong san sang")
        self._validate_identity(data)
        if self.store.find_by_employee_id(data["employee_id"]):
            raise ValueError("ma nhan vien da ton tai")
        data["finger_id"] = self.store.next_finger_id(self.sensor.capacity)
        self.current = data
        self.state = "intro"
        now = time.ticks_ms()
        self.step_ready_ms = time.ticks_add(now, 1500)
        self.deadline_ms = time.ticks_add(
            now, int(self.timeout_seconds) * 1000
        )
        self.display.show(
            "BAT DAU THEM MOI",
            "VAN TAY " + data["name"],
            hold_ms=120000,
        )
        self._publish_status("started", "Bat dau them moi van tay")
        print("[ENROLL] Bat dau:", data["employee_id"], data["name"])

    def _delete_employee(self, data):
        employee_id = str(data.get("employee_id", "")).strip()
        person = self.store.find_by_employee_id(employee_id)
        if not person:
            raise ValueError("khong tim thay nhan vien")
        if self.sensor:
            status = self.sensor.delete_model(int(person["finger_id"]), 1)
            if status != AS608.OK:
                raise RuntimeError("AS608: " + AS608.describe_status(status))
        removed = self.store.delete_employee(employee_id)
        self.network.publish_users_snapshot()
        self._publish_status("deleted", "Da xoa nhan vien", removed)
        self.display.show("DA XOA NHAN VIEN", removed["name"], hold_ms=2500)

    def _start_rfid_enrollment(self, data):
        if not self.rfid:
            raise RuntimeError("cam bien RC522 khong san sang")
        employee_id = str(data.get("employee_id", "")).strip()
        person = self.store.find_by_employee_id(employee_id)
        if not person:
            raise ValueError("khong tim thay nhan vien")
        data["employee_id"] = person.get("employee_id", employee_id)
        data["name"] = person["name"]
        self.current = data
        self.state = "rfid"
        now = time.ticks_ms()
        self.deadline_ms = time.ticks_add(
            now, int(self.timeout_seconds) * 1000
        )
        self.display.show("DAT THE RFID", person["name"], hold_ms=120000)
        self._publish_status("waiting_rfid", "Dat the RFID len RC522")
        print("[RFID] Cho the cua:", data["employee_id"], data["name"])

    def _finish_rfid_enrollment(self, uid):
        uid_text = MFRC522.uid_to_hex(uid)
        person = self.store.assign_rfid(
            self.current["employee_id"], uid_text
        )
        result = dict(self.current)
        result.update(person)
        self.network.publish_users_snapshot()
        self._publish_status("rfid_success", "Luu the RFID thanh cong", result)
        self.display.show("DA LUU THE RFID", person["name"], hold_ms=3500)
        print("[RFID] Da gan the:", uid_text, person["name"])
        self.current = None
        self.state = "idle"

    def _set_enabled(self, data):
        employee_id = str(data.get("employee_id", "")).strip()
        enabled = data.get("enabled") is True
        person = self.store.set_employee_enabled(employee_id, enabled)
        self.network.publish_users_snapshot()
        message = "Da kich hoat" if enabled else "Da khoa nhan vien"
        self._publish_status("updated", message, person)
        self.display.show(
            "DA KICH HOAT" if enabled else "DA KHOA",
            person["name"],
            hold_ms=2000,
        )

    def _process_pending(self):
        if self.pending is None:
            return
        action, data = self.pending
        self.pending = None
        try:
            if action == "enroll":
                self._start_enrollment(data)
            elif action == "enroll_rfid":
                self._start_rfid_enrollment(data)
            elif action == "delete":
                self._delete_employee(data)
            elif action == "set_enabled":
                self._set_enabled(data)
            else:
                raise ValueError("lenh khong duoc ho tro: " + action)
        except Exception as error:
            self._fail(str(error), data)

    def _capture(self, buffer_id):
        status = self.sensor.get_image()
        if status == AS608.NO_FINGER:
            return False
        if status in (AS608.IMAGE_FAIL, AS608.IMAGE_MESSY,
                      AS608.FEATURE_FAIL, AS608.IMAGE_INVALID):
            self.display.show("VAN TAY CHUA RO", "Hay dat lai...", hold_ms=120000)
            self._publish_status("retry", "Van tay chua ro, hay thu lai")
            return False
        if status != AS608.OK:
            raise RuntimeError("AS608: " + AS608.describe_status(status))
        status = self.sensor.image_to_template(buffer_id)
        if status != AS608.OK:
            raise RuntimeError("AS608: " + AS608.describe_status(status))
        return True

    def _finish_enrollment(self):
        status = self.sensor.create_model()
        if status != AS608.OK:
            raise RuntimeError("hai lan quet khong trung nhau")
        finger_id = self.current["finger_id"]
        status = self.sensor.store_model(finger_id, 1)
        if status != AS608.OK:
            raise RuntimeError("AS608: " + AS608.describe_status(status))
        try:
            person = self.store.register_fingerprint_user(
                self.current["name"],
                self.current["employee_id"],
                finger_id,
            )
        except Exception:
            try:
                self.sensor.delete_model(finger_id, 1)
            except Exception:
                pass
            raise
        result = dict(self.current)
        result.update(person)
        self.network.publish_users_snapshot()
        self._publish_status("success", "Luu van tay thanh cong", result)
        self.display.show("DA LUU VAN TAY", person["name"], hold_ms=3500)
        print("[ENROLL] Thanh cong:", person)
        self.current = None
        self.state = "idle"

    def service(self):
        self._process_pending()
        if not self.active:
            return
        now = time.ticks_ms()
        if time.ticks_diff(now, self.deadline_ms) >= 0:
            if self.state == "rfid":
                self._fail("het thoi gian cho the RFID")
            else:
                self._fail("het thoi gian cho van tay")
            return
        try:
            if self.state == "rfid":
                uid = self.rfid.read_uid()
                if uid:
                    self._finish_rfid_enrollment(uid)
            elif self.state == "intro":
                if time.ticks_diff(now, self.step_ready_ms) >= 0:
                    self.state = "finger_1"
                    self.display.show("DAT NGON TAY", "LAN 1/2", hold_ms=120000)
                    self._publish_status("waiting_finger_1", "Dat ngon tay lan 1")
            elif self.state == "finger_1" and self._capture(1):
                self.state = "remove"
                self.display.show("DA LAY MAU 1", "Nha ngon tay ra", hold_ms=120000)
                self._publish_status("remove_finger", "Nha ngon tay ra")
            elif self.state == "remove":
                if self.sensor.get_image() == AS608.NO_FINGER:
                    self.state = "finger_2_delay"
                    self.step_ready_ms = time.ticks_add(now, 500)
            elif self.state == "finger_2_delay":
                if time.ticks_diff(now, self.step_ready_ms) >= 0:
                    self.state = "finger_2"
                    self.display.show("DAT LAI NGON TAY", "LAN 2/2", hold_ms=120000)
                    self._publish_status("waiting_finger_2", "Dat lai ngon tay lan 2")
            elif self.state == "finger_2" and self._capture(2):
                self._finish_enrollment()
        except Exception as error:
            self._fail(str(error))
