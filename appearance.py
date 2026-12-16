"""Application themes for Qt widgets and custom-painted controls."""

from pathlib import Path
import re

from PySide6.QtGui import QColor, QPalette


THEMES = {
    # window, sidebar, card, field, hover, border, text, muted, accent,
    # selection, action, action text, action hover, error, error fill, muted text for disabled controls
    "dark": ("#191918", "#151514", "#222220", "#1b1b1a", "#2d2c28", "#3b3a36",
             "#f2f0eb", "#bcb7ad", "#e7b796", "#47382b", "#edbc9c", "#29190f",
             "#ffd0b0", "#ffb2a5", "#422926", "#928d84"),
    "light": ("#f7f5f0", "#eeeae2", "#fffdfa", "#fbf8f2", "#efe9de", "#d9d2c6",
              "#292620", "#635b50", "#8e482c", "#f0daca", "#9d5033", "#ffffff",
              "#82402a", "#9a342c", "#f9e3dc", "#777168"),
    "gray": ("#34383f", "#2e3238", "#3e434b", "#333840", "#4b515c", "#59606b",
             "#f5f6f7", "#d2d7df", "#c5d6ef", "#4b5a71", "#c3d4ee", "#222d40",
             "#d9e7fc", "#ffc5c1", "#5a4248", "#b4bbc6"),
}
THEME_LABELS = {"dark": "Тёмная", "light": "Светлая", "gray": "Серая"}
ROLES = ("window", "sidebar", "card", "field", "hover", "border", "text", "muted",
         "accent", "selection", "action", "on_action", "action_hover", "error", "error_fill", "disabled")
STYLESHEET = Path(__file__).with_name("app.qss").read_text(encoding="utf-8")


def apply_theme(app, theme):
    colors = dict(zip(ROLES, THEMES[theme]))
    palette = QPalette()
    for role, name in {
        "Window": "window", "WindowText": "text", "Base": "field", "AlternateBase": "card",
        "ToolTipBase": "card", "ToolTipText": "text", "Text": "text", "Button": "card",
        "ButtonText": "text", "BrightText": "error", "Highlight": "selection",
        "HighlightedText": "text", "Link": "accent", "PlaceholderText": "muted",
        "Light": "hover", "Midlight": "hover", "Mid": "border", "Dark": "border", "Shadow": "sidebar",
    }.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(colors[name]))
    for role in (QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText, QPalette.ColorRole.WindowText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colors["disabled"]))
    app.setPalette(palette)
    app.setStyleSheet(re.sub(r"@([a-z_]+)", lambda match: colors[match[1]], STYLESHEET))
