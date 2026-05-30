from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppTheme:
    id: str
    label: str
    image_path: str
    background: str
    surface: str
    surface_alt: str
    primary: str
    primary_hover: str
    primary_dark: str
    border: str
    border_strong: str
    text: str
    muted: str
    event_fill: str
    event_highlight: str
    event_selected: str
    today: str
    voice: str | None = None

    def image_file(self, root_dir: Path) -> Path:
        return root_dir / self.image_path


DEFAULT_THEME_ID = "rose"

THEMES: dict[str, AppTheme] = {
    "rose": AppTheme(
        id="rose",
        label="粉色默认",
        image_path="assets/characters/rose.png",
        background="#fff8fb",
        surface="#fff0f6",
        surface_alt="#ffe3ee",
        primary="#ef7fa8",
        primary_hover="#e56c99",
        primary_dark="#b5165a",
        border="#ebb0c7",
        border_strong="#ef7fa8",
        text="#4f3340",
        muted="#8a5a6d",
        event_fill="#fff0f6",
        event_highlight="#ffe3ee",
        event_selected="#ffd2e3",
        today="#0f766e",
        voice="Tina",
    ),
    "green": AppTheme(
        id="green",
        label="青绿形象",
        image_path="assets/characters/green.png",
        background="#fbfff6",
        surface="#f0f9df",
        surface_alt="#e5f6c8",
        primary="#69b83a",
        primary_hover="#58a62f",
        primary_dark="#347414",
        border="#acd58e",
        border_strong="#69b83a",
        text="#24381c",
        muted="#60764d",
        event_fill="#f0f9df",
        event_highlight="#e5f6c8",
        event_selected="#d4efa8",
        today="#b7791f",
        voice="Momo",
    ),
    "yellow": AppTheme(
        id="yellow",
        label="金色形象",
        image_path="assets/characters/yellow.png",
        background="#fffdf4",
        surface="#fff4cc",
        surface_alt="#ffe9a3",
        primary="#f2b819",
        primary_hover="#d99c0b",
        primary_dark="#9a6400",
        border="#e9c86e",
        border_strong="#f2b819",
        text="#3c2f12",
        muted="#7f6730",
        event_fill="#fff4cc",
        event_highlight="#ffe9a3",
        event_selected="#ffdd78",
        today="#1f7a73",
        voice="Katerina",
    ),
    "red": AppTheme(
        id="red",
        label="红色形象",
        image_path="assets/characters/red.png",
        background="#fff8f7",
        surface="#ffeceb",
        surface_alt="#ffd9d6",
        primary="#d82424",
        primary_hover="#bd1818",
        primary_dark="#8b0f0f",
        border="#e9a29e",
        border_strong="#d82424",
        text="#3f2321",
        muted="#7f504c",
        event_fill="#ffeceb",
        event_highlight="#ffd9d6",
        event_selected="#ffc3bf",
        today="#0f766e",
        voice="Cindy",
    ),
}


def get_theme(theme_id: str | None) -> AppTheme:
    return THEMES.get(theme_id or "", THEMES[DEFAULT_THEME_ID])
