from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import urlopen

from voice.env import load_dotenv


@dataclass(frozen=True)
class WeatherResult:
    ok: bool
    message: str


class WeatherService:
    GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
    FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

    WEATHER_CODES = {
        0: "晴",
        1: "大部晴朗",
        2: "局部多云",
        3: "阴",
        45: "有雾",
        48: "有霜雾",
        51: "小毛毛雨",
        53: "中等毛毛雨",
        55: "大毛毛雨",
        61: "小雨",
        63: "中雨",
        65: "大雨",
        71: "小雪",
        73: "中雪",
        75: "大雪",
        80: "小阵雨",
        81: "中等阵雨",
        82: "强阵雨",
        95: "雷雨",
        96: "雷雨伴小冰雹",
        99: "雷雨伴大冰雹",
    }

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        load_dotenv(root_dir / ".env")

    def query(self, payload: dict[str, Any]) -> WeatherResult:
        location = str(payload.get("location") or os.environ.get("WEATHER_LOCATION") or "").strip()
        if not location:
            return WeatherResult(False, "还没有配置本地天气城市。请在 .env 里设置 WEATHER_LOCATION，例如 WEATHER_LOCATION=上海。")

        target_date = self._target_date(payload)
        try:
            place = self._geocode(location)
            forecast = self._forecast(place["latitude"], place["longitude"])
        except (OSError, TimeoutError, ValueError) as exc:
            return WeatherResult(False, f"天气信息获取失败：{exc}")

        daily = forecast.get("daily") or {}
        times = daily.get("time") or []
        date_text = target_date.isoformat()
        if date_text not in times:
            return WeatherResult(False, f"暂时没有 {target_date.strftime('%m月%d日')} 的天气预报。")

        index = times.index(date_text)
        city = str(place.get("name") or location)
        weather = self.WEATHER_CODES.get(self._daily_value(daily, "weather_code", index), "天气情况未知")
        min_temp = self._daily_value(daily, "temperature_2m_min", index)
        max_temp = self._daily_value(daily, "temperature_2m_max", index)
        rain_probability = self._daily_value(daily, "precipitation_probability_max", index)
        precipitation = self._daily_value(daily, "precipitation_sum", index)

        day_label = self._day_label(target_date)
        advice = "建议带伞。" if (rain_probability or 0) >= 40 or (precipitation or 0) > 0 else "一般不用带伞。"
        message = (
            f"{city}{day_label}天气：{weather}，"
            f"{self._format_number(min_temp)}到{self._format_number(max_temp)}度，"
            f"降水概率{self._format_number(rain_probability)}%，降水量{self._format_number(precipitation)}毫米，{advice}"
        )
        return WeatherResult(True, message)

    def _geocode(self, location: str) -> dict[str, Any]:
        data = self._get_json(
            self.GEOCODE_URL,
            {
                "name": location,
                "count": 1,
                "language": "zh",
                "format": "json",
            },
        )
        results = data.get("results") or []
        if not results:
            raise ValueError(f"没有找到城市：{location}")
        return results[0]

    def _forecast(self, latitude: float, longitude: float) -> dict[str, Any]:
        return self._get_json(
            self.FORECAST_URL,
            {
                "latitude": latitude,
                "longitude": longitude,
                "current": "temperature_2m,apparent_temperature,precipitation,weather_code,wind_speed_10m",
                "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_sum,precipitation_probability_max",
                "timezone": "auto",
                "forecast_days": 7,
            },
        )

    def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        full_url = f"{url}?{urlencode(params)}"
        with urlopen(full_url, timeout=8) as response:
            return json.loads(response.read().decode("utf-8"))

    def _target_date(self, payload: dict[str, Any]) -> date:
        raw_date = str(payload.get("date") or "").strip()
        if raw_date:
            try:
                return date.fromisoformat(raw_date)
            except ValueError:
                pass
        day = str(payload.get("day") or payload.get("target_day") or "").strip().lower()
        if day in {"tomorrow", "明天"}:
            return date.today() + timedelta(days=1)
        return date.today()

    def _daily_value(self, daily: dict[str, Any], key: str, index: int):
        values = daily.get(key) or []
        if index >= len(values):
            return None
        return values[index]

    def _day_label(self, target_date: date) -> str:
        today = date.today()
        if target_date == today:
            return "今天"
        if target_date == today + timedelta(days=1):
            return "明天"
        return target_date.strftime("%m月%d日")

    def _format_number(self, value) -> str:
        if value is None:
            return "未知"
        if isinstance(value, float):
            return f"{value:.1f}".rstrip("0").rstrip(".")
        return str(value)
