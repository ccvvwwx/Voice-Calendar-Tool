from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from dataclasses import dataclass


@dataclass(frozen=True)
class DeviceLocation:
    ok: bool
    latitude: float | None = None
    longitude: float | None = None
    label: str = "当前位置"
    source: str = "windows"
    message: str = ""
    accuracy_meters: float | None = None


class WindowsLocationService:
    def __init__(self, cache_ttl_seconds: int = 30 * 60) -> None:
        self.cache_ttl_seconds = cache_ttl_seconds
        self._cached_location: DeviceLocation | None = None
        self._cached_at = 0.0

    def current_location(self) -> DeviceLocation:
        if not self._enabled():
            return DeviceLocation(False, message="Windows 本机定位未启用。")
        if sys.platform != "win32":
            return DeviceLocation(False, message="当前系统不支持 Windows 本机定位。")

        now = time.monotonic()
        if self._cached_location and now - self._cached_at < self.cache_ttl_seconds:
            return self._cached_location

        try:
            location = self._run_async(self._request_windows_location())
        except Exception as exc:
            location = DeviceLocation(False, message=f"Windows 本机定位失败：{exc}")

        if location.ok:
            self._cached_location = location
            self._cached_at = now
        return location

    def _enabled(self) -> bool:
        raw_value = os.environ.get("WEATHER_USE_WINDOWS_LOCATION", "1").strip().lower()
        return raw_value not in {"0", "false", "off", "no", "否", "关闭"}

    def _run_async(self, coroutine):
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coroutine)

        result = None
        error: BaseException | None = None

        def runner() -> None:
            nonlocal result, error
            try:
                result = asyncio.run(coroutine)
            except BaseException as exc:
                error = exc

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        thread.join()
        if error is not None:
            raise error
        return result

    async def _request_windows_location(self) -> DeviceLocation:
        try:
            from winrt.windows.devices.geolocation import (
                GeolocationAccessStatus,
                Geolocator,
                PositionAccuracy,
            )
        except ImportError:
            return DeviceLocation(
                False,
                message="缺少 Windows 定位依赖，请重新运行 pip install -r requirements.txt。",
            )

        access_status = await Geolocator.request_access_async()
        if access_status != GeolocationAccessStatus.ALLOWED:
            return DeviceLocation(
                False,
                message="Windows 定位权限未开启，请到系统设置的隐私和安全性里允许桌面应用访问位置。",
            )

        locator = Geolocator()
        locator.desired_accuracy = PositionAccuracy.DEFAULT
        position = await asyncio.wait_for(locator.get_geoposition_async(), timeout=8)
        coordinate = position.coordinate
        point_position = coordinate.point.position
        accuracy = getattr(coordinate, "accuracy", None)
        return DeviceLocation(
            True,
            latitude=float(point_position.latitude),
            longitude=float(point_position.longitude),
            accuracy_meters=float(accuracy) if accuracy is not None else None,
        )
