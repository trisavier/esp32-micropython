"""Finite-timeout Wi-Fi connection and reconnect for MicroPython."""

import time

try:
    import uasyncio as asyncio
except ImportError:  # Allows host-side contract tests.
    import asyncio

try:
    import network
except ImportError:  # The module exists only on MicroPython hardware.
    network = None


async def _sleep_ms(milliseconds):
    sleep_ms = getattr(asyncio, "sleep_ms", None)
    if sleep_ms is not None:
        await sleep_ms(milliseconds)
    else:
        await asyncio.sleep(milliseconds / 1000.0)


def _ticks_ms():
    ticks_ms = getattr(time, "ticks_ms", None)
    if ticks_ms is not None:
        return ticks_ms()
    return int(time.monotonic() * 1000)


def _elapsed_ms(start):
    ticks_diff = getattr(time, "ticks_diff", None)
    now = _ticks_ms()
    if ticks_diff is not None:
        return ticks_diff(now, start)
    return now - start


class WiFiManager:
    """Manage one station interface without logging the Wi-Fi password."""

    def __init__(self, ssid, password, timeout_seconds=20, wlan=None):
        if not ssid or not password:
            raise ValueError("WIFI_SSID and WIFI_PASSWORD must be configured")
        self.ssid = ssid
        self._password = password
        self.timeout_seconds = int(timeout_seconds)
        self._low_latency = False
        self._connect_lock = asyncio.Lock()
        if wlan is not None:
            self.wlan = wlan
        else:
            if network is None:
                raise RuntimeError("network module is unavailable outside MicroPython")
            station_id = getattr(network, "STA_IF", None)
            if station_id is None:
                station_id = network.WLAN.IF_STA
            self.wlan = network.WLAN(station_id)

    def is_connected(self):
        return self.wlan.isconnected()

    def _apply_power_mode(self):
        """Apply the requested mode when this MicroPython port exposes it."""
        attribute = "PM_NONE" if self._low_latency else "PM_PERFORMANCE"
        power_mode = getattr(self.wlan, attribute, None)
        if power_mode is None:
            return False
        try:
            self.wlan.config(pm=power_mode)
        except (AttributeError, ValueError, OSError):
            return False
        print(
            "[WIFI] mode={}".format(
                "low-latency" if self._low_latency else "balanced"
            )
        )
        return True

    def set_low_latency(self, enabled):
        """Use ``PM_NONE`` temporarily, otherwise return to balanced mode."""
        enabled = bool(enabled)
        if enabled == self._low_latency:
            return True
        self._low_latency = enabled
        return self._apply_power_mode()

    async def connect(self):
        """Connect once or fail after the configured finite timeout."""
        # MQTT and face uploads share the same radio. A second caller must
        # wait, not toggle the interface while the first is associating.
        await self._connect_lock.acquire()
        try:
            return await self._connect_station()
        finally:
            self._connect_lock.release()

    async def _connect_station(self):
        self.wlan.active(True)
        self._apply_power_mode()
        if self.wlan.isconnected():
            print("[WIFI] Connected ip={}".format(self.wlan.ifconfig()[0]))
            return self.wlan.ifconfig()[0]

        print("[WIFI] Connecting to SSID={!r}".format(self.ssid))
        # Clear a previous association attempt before retrying. ESP32-S3 can
        # otherwise return "sta is connecting" and remain stuck after timeout.
        try:
            self.wlan.disconnect()
        except Exception:
            pass
        try:
            self.wlan.active(False)
            await _sleep_ms(120)
            self.wlan.active(True)
            self._apply_power_mode()
        except Exception:
            # Some MicroPython ports do not permit toggling the interface;
            # continue with the regular disconnect/connect path there.
            pass
        self.wlan.connect(self.ssid, self._password)
        started = _ticks_ms()
        while not self.wlan.isconnected():
            if _elapsed_ms(started) >= self.timeout_seconds * 1000:
                status = None
                status_reader = getattr(self.wlan, "status", None)
                if status_reader is not None:
                    try:
                        status = status_reader()
                    except Exception:
                        status = None
                raise OSError(
                    "Wi-Fi connection timed out after {} seconds (status={})".format(
                        self.timeout_seconds, status
                    )
                )
            await _sleep_ms(200)

        ip_address = self.wlan.ifconfig()[0]
        print("[WIFI] Connected ip={}".format(ip_address))
        return ip_address

    async def ensure_connected(self):
        if self.wlan.isconnected():
            return self.wlan.ifconfig()[0]
        print("[WIFI] Link lost; reconnecting")
        return await self.connect()

    async def reconnect(self):
        """Force a clean reconnect for a bounded HTTP retry."""
        try:
            self.wlan.disconnect()
        except Exception:
            pass
        await _sleep_ms(250)
        return await self.connect()
