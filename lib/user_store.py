"""Doc/ghi danh sach nguoi dung trong /users.json tren ESP32."""

try:
    import ujson as json
except ImportError:
    import json

try:
    import uos as os
except ImportError:
    import os


DEFAULT_PATH = "/users.json"


def _exists(path):
    try:
        os.stat(path)
        return True
    except OSError:
        return False


def _remove_if_exists(path):
    if _exists(path):
        os.remove(path)


def _pretty_json(value, level=0):
    """Tao JSON co xuong dong vi ujson tren MicroPython khong co indent."""
    indent = "  " * level
    child_indent = "  " * (level + 1)
    if isinstance(value, dict):
        if not value:
            return "{}"
        parts = []
        for key in sorted(value.keys()):
            parts.append(
                child_indent + json.dumps(str(key)) + ": " +
                _pretty_json(value[key], level + 1)
            )
        return "{\n" + ",\n".join(parts) + "\n" + indent + "}"
    if isinstance(value, list):
        if not value:
            return "[]"
        parts = [child_indent + _pretty_json(item, level + 1) for item in value]
        return "[\n" + ",\n".join(parts) + "\n" + indent + "]"
    return json.dumps(value)


class UserStore:
    def __init__(self, path=DEFAULT_PATH):
        self.path = path
        self.temp_path = path + ".tmp"
        self.backup_path = path + ".bak"

    @staticmethod
    def empty_data():
        return {"schema_version": 3, "users": {}}

    @staticmethod
    def _migrate_legacy(data):
        """Ghep schema cu theo ten neu mot nguoi co ca the va van tay."""
        fingerprints = data.get("fingerprints", {})
        rfid_cards = data.get("rfid_cards", {})
        if not isinstance(fingerprints, dict) or not isinstance(rfid_cards, dict):
            return {"schema_version": 2, "users": {}}

        users = {}
        used_uids = {}
        for finger_key in fingerprints:
            finger = fingerprints[finger_key]
            if not isinstance(finger, dict):
                continue
            name = finger.get("name", "")
            matched_uid = None
            matched_card = None
            for uid in rfid_cards:
                card = rfid_cards[uid]
                if (uid not in used_uids and isinstance(card, dict) and
                        card.get("name", "") == name):
                    matched_uid = uid.upper()
                    matched_card = card
                    break
            if matched_uid is None:
                continue
            used_uids[uid] = True
            try:
                finger_id = int(finger_key)
            except (TypeError, ValueError):
                continue
            users[str(finger_id)] = {
                "name": name or ("Nguoi dung %d" % finger_id),
                "finger_id": finger_id,
                "rfid_uid": matched_uid,
                "enabled": bool(
                    finger.get("enabled", True) and
                    matched_card.get("enabled", True)
                ),
            }
        return {"schema_version": 3, "users": users}

    def load(self):
        if not _exists(self.path):
            # Neu mat dien dung luc doi file, khoi phuc ban cu an toan.
            if _exists(self.backup_path):
                os.rename(self.backup_path, self.path)
            else:
                _remove_if_exists(self.temp_path)
                return self.empty_data()
        if not _exists(self.path):
            return self.empty_data()

        handle = open(self.path, "r")
        try:
            content = handle.read()
        finally:
            handle.close()
        try:
            data = json.loads(content)
        except Exception as error:
            raise ValueError("users.json khong hop le: %s" % error)
        if not isinstance(data, dict):
            raise ValueError("users.json phai la mot JSON object")
        if not isinstance(data.get("users"), dict):
            data = self._migrate_legacy(data)
            self.save(data)
        data["schema_version"] = 3
        for user_id in data["users"]:
            person = data["users"][user_id]
            if isinstance(person, dict) and not person.get("employee_id"):
                person["employee_id"] = str(user_id)
        return data

    def save(self, data):
        # Ghi xong file tam truoc, sau do moi thay file chinh.
        handle = open(self.temp_path, "w")
        try:
            handle.write(_pretty_json(data))
            handle.write("\n")
            try:
                handle.flush()
            except AttributeError:
                pass
        finally:
            handle.close()

        _remove_if_exists(self.backup_path)
        had_original = _exists(self.path)
        try:
            if had_original:
                os.rename(self.path, self.backup_path)
            os.rename(self.temp_path, self.path)
            _remove_if_exists(self.backup_path)
        except Exception:
            # Neu thay file that bai, khoi phuc file cu neu co.
            if not _exists(self.path) and _exists(self.backup_path):
                os.rename(self.backup_path, self.path)
            raise

    def register_user(self, name, finger_id, rfid_uid, enabled=True,
                      employee_id=None):
        data = self.load()
        uid = rfid_uid.upper()
        if uid and self._find_in_data_by_rfid(data, uid):
            raise ValueError("the RFID da duoc dang ky")
        if str(finger_id) in data["users"]:
            raise ValueError("finger ID da duoc dang ky")
        data["users"][str(finger_id)] = {
            "name": name,
            "employee_id": str(employee_id or finger_id),
            "finger_id": int(finger_id),
            "rfid_uid": uid,
            "enabled": bool(enabled),
        }
        self.save(data)
        return data["users"][str(finger_id)]

    def register_fingerprint_user(self, name, employee_id, finger_id,
                                  enabled=True):
        if self.find_by_employee_id(employee_id):
            raise ValueError("ma nhan vien da duoc dang ky")
        return self.register_user(
            name,
            finger_id,
            "",
            enabled=enabled,
            employee_id=employee_id,
        )

    @staticmethod
    def _with_user_id(user_id, person):
        result = dict(person)
        result["user_id"] = str(user_id)
        return result

    @classmethod
    def _find_in_data_by_rfid(cls, data, uid):
        uid = uid.upper()
        for user_id in data["users"]:
            person = data["users"][user_id]
            if person.get("rfid_uid", "").upper() == uid:
                return cls._with_user_id(user_id, person)
        return None

    def find_by_rfid_uid(self, uid):
        return self._find_in_data_by_rfid(self.load(), uid)

    def find_by_finger_id(self, finger_id):
        data = self.load()
        person = data["users"].get(str(finger_id))
        if person is None:
            return None
        return self._with_user_id(str(finger_id), person)

    def find_by_employee_id(self, employee_id):
        expected = str(employee_id).strip().lower()
        data = self.load()
        for user_id in data["users"]:
            person = data["users"][user_id]
            actual = str(person.get("employee_id", user_id)).strip().lower()
            if actual == expected:
                return self._with_user_id(user_id, person)
        return None

    def assign_rfid(self, employee_id, rfid_uid):
        """Gan hoac thay the the RFID cho mot nhan vien da ton tai."""
        expected = str(employee_id).strip().lower()
        uid = str(rfid_uid).strip().upper()
        if not expected:
            raise ValueError("ma nhan vien khong hop le")
        if not uid:
            raise ValueError("UID the RFID khong hop le")

        data = self.load()
        existing = self._find_in_data_by_rfid(data, uid)
        if existing:
            existing_id = str(
                existing.get("employee_id", existing["user_id"])
            ).strip().lower()
            if existing_id != expected:
                raise ValueError("the RFID da thuoc nhan vien khac")

        for user_id in data["users"]:
            person = data["users"][user_id]
            actual = str(person.get("employee_id", user_id)).strip().lower()
            if actual == expected:
                person["rfid_uid"] = uid
                self.save(data)
                return self._with_user_id(user_id, person)
        raise ValueError("khong tim thay nhan vien")

    def set_employee_enabled(self, employee_id, enabled):
        data = self.load()
        expected = str(employee_id).strip().lower()
        for user_id in data["users"]:
            person = data["users"][user_id]
            actual = str(person.get("employee_id", user_id)).strip().lower()
            if actual == expected:
                person["enabled"] = bool(enabled)
                self.save(data)
                return self._with_user_id(user_id, person)
        raise ValueError("khong tim thay nhan vien")

    def delete_employee(self, employee_id):
        data = self.load()
        expected = str(employee_id).strip().lower()
        for user_id in list(data["users"].keys()):
            person = data["users"][user_id]
            actual = str(person.get("employee_id", user_id)).strip().lower()
            if actual == expected:
                removed = self._with_user_id(user_id, person)
                del data["users"][user_id]
                self.save(data)
                return removed
        raise ValueError("khong tim thay nhan vien")

    def next_finger_id(self, capacity):
        data = self.load()
        used = {}
        for person in data["users"].values():
            used[int(person.get("finger_id", -1))] = True
        for finger_id in range(1, capacity):
            if finger_id not in used:
                return finger_id
        if 0 not in used and capacity > 0:
            return 0
        raise ValueError("khong con vi tri van tay trong users.json")

    def clear_all_credentials(self):
        """Xoa moi nguoi dung va lien ket the/van tay khoi users.json."""
        data = self.empty_data()
        self.save(data)
        return data
