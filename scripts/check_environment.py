from __future__ import annotations

import importlib.util
from importlib.metadata import PackageNotFoundError, version
import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_FILES = (
    "main.py",
    "requirements.txt",
    "assets/characters/rose.png",
    "assets/characters/green.png",
    "assets/characters/yellow.png",
    "assets/characters/red.png",
    "assets/sounds/basic-alarm-ringtone.mp3",
    "vendor/webrtcvad_compat/pyproject.toml",
)
REQUIRED_MODULES = (
    ("PySide6", "PySide6"),
    ("numpy", "numpy"),
    ("resemblyzer", "resemblyzer"),
    ("webrtcvad", "webrtcvad"),
    ("winrt.windows.devices.geolocation", "winrt-Windows.Devices.Geolocation"),
)
EXPECTED_DISTRIBUTIONS = (
    ("PySide6", "6.6.3"),
    ("numpy", "1.26.4"),
)


def main() -> int:
    errors: list[str] = []
    warnings: list[str] = []

    if not ((3, 10) <= sys.version_info[:2] <= (3, 12)):
        errors.append(
            f"当前 Python 版本是 {sys.version.split()[0]}，建议使用 Python 3.10-3.12。"
        )

    for relative_path in REQUIRED_FILES:
        if not (ROOT / relative_path).exists():
            errors.append(f"缺少项目文件：{relative_path}")

    for module_name, package_name in REQUIRED_MODULES:
        if importlib.util.find_spec(module_name) is None:
            errors.append(
                f"缺少依赖：{package_name}。请在项目目录运行：python -m pip install -r requirements.txt"
            )

    for package_name, expected_version in EXPECTED_DISTRIBUTIONS:
        try:
            installed_version = version(package_name)
        except PackageNotFoundError:
            continue
        if installed_version != expected_version:
            errors.append(
                f"{package_name} 版本不匹配：当前 {installed_version}，需要 {expected_version}。"
            )

    env_path = ROOT / ".env"
    if not env_path.exists():
        warnings.append("缺少 .env。程序可以打开，但语音功能需要先复制 .env.example 为 .env 并填写 DASHSCOPE_API_KEY。")
    else:
        load_dotenv(env_path)
        if not os.environ.get("DASHSCOPE_API_KEY", "").strip():
            warnings.append(".env 中 DASHSCOPE_API_KEY 为空，语音功能无法连接 Qwen Realtime。")

    for warning in warnings:
        print(f"[提示] {warning}")

    if errors:
        for error in errors:
            print(f"[错误] {error}", file=sys.stderr)
        return 1

    print("[OK] 环境检查通过。")
    return 0


def load_dotenv(path: Path) -> None:
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


if __name__ == "__main__":
    raise SystemExit(main())
