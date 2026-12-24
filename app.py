#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SnipAI v3.2 — Matte Obsidian Desktop Screen-Snip AI Assistant
Requirements: pip install PyQt6 pynput
Run: python app.py
"""

from __future__ import annotations

import base64
import html
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from PyQt6.QtCore import (
    QByteArray, QBuffer, QEasingCurve, QEvent, QIODevice, QLockFile, QObject,
    QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRect, QRectF,
    QSize, QThread, QTimer,QUrl, Qt, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QCursor, QFont, QFontMetrics,
    QIcon, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame,
    QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QSizeGrip, QSystemTrayIcon, QTextEdit,QTextBrowser, QVBoxLayout, QWidget,
)

# --------------------------------------------------------------------------- #
#  Configuration
# --------------------------------------------------------------------------- #

CONFIG_PATH = Path.home() / ".snipai" / "config.json"
LOCK_PATH = Path.home() / ".snipai" / "snipai.lock"

DEFAULT_MODEL = "gemini-3.5-flash-lite"
MODEL_PRESETS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-pro",
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
]

DEFAULT_PROMPT = (
    "You are a concise visual assistant. Look at this screenshot and:\n"
    "1. In one short sentence, say what it shows.\n"
    "2. List up to five key details, values or code snippets worth noting.\n"
    "Be brief, clean, and direct."
)

CHIP_PROMPTS = [
    ("Explain",      "Explain what is shown in this screenshot in clear, simple terms."),
    ("Solve",        "Solve the problem shown in this screenshot. Show brief steps and the final answer."),
    ("Extract Text", "Extract all text from this screenshot cleanly preserving layout. Return only the text."),
    ("Translate",    "Translate all text in this screenshot into English. If already English, translate into Hindi."),
]

ACCENT_A = "#00E5FF"
ACCENT_B = "#7C5CFF"
ACCENT_C = "#FF3D9A"
ACCENT_D = "#FFC24B"


def load_config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_config(cfg: dict) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    except Exception as exc:
        print("[SnipAI] could not save config:", exc)


def get_api_key() -> str:
    cfg_key = load_config().get("api_key", "").strip()
    if cfg_key:
        return cfg_key
    return os.environ.get("GEMINI_API_KEY", "").strip()


def get_model() -> str:
    cfg_model = load_config().get("model", "").strip()
    if cfg_model:
        return cfg_model
    return os.environ.get("GEMINI_MODEL", "").strip() or DEFAULT_MODEL


# --------------------------------------------------------------------------- #
#  Markdown -> Clean HTML (for in-session multi-turn chat thread)
# --------------------------------------------------------------------------- #

# Exact Gemini-style minimalist SVG icons (light gray #C4C7C5, transparent bg)
ICON_DOWNLOAD_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" '
        b'fill="none" stroke="#C4C7C5" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        b'<circle cx="12" cy="12" r="9.5"/>'
        b'<path d="M12 7.5v8"/>'
        b'<path d="M8.8 12.3L12 15.5l3.2-3.2"/>'
        b'</svg>'
    ).decode("ascii")
)

ICON_COPY_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(
        b'<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 24 24" '
        b'fill="none" stroke="#C4C7C5" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
        b'<rect x="9" y="9" width="11" height="11" rx="2.5"/>'
        b'<path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>'
        b'</svg>'
    ).decode("ascii")
)


def md_to_html(text: str, blocks_out: list[tuple[str, str]] | None = None) -> str:
    """Converts markdown to HTML with Gemini-style cards and crisp SVG Download/Copy icons."""
    code_blocks: list[str] = []

    def _stash_code(match: re.Match) -> str:
        raw_lang = match.group(1).strip()
        lang_label = raw_lang.capitalize() if raw_lang else "Plaintext"
        raw_code = match.group(2).rstrip("\n")
        esc_code = html.escape(raw_code)

        idx = len(blocks_out) if blocks_out is not None else len(code_blocks)
        if blocks_out is not None:
            blocks_out.append((raw_lang.lower(), raw_code))

        card = (
            "<table width='100%' cellspacing='0' cellpadding='0' "
            "style='background-color:#0B0C0E; border:1px solid #2A2B2E; margin:8px 0;'>"
            "<tr style='background-color:#16171A;'>"
            f"<td style='padding:6px 12px; color:#9AA0A6; font-size:11px; font-weight:600; vertical-align:middle;'>{html.escape(lang_label)}</td>"
            "<td align='right' style='padding:6px 12px; vertical-align:middle;'>"
            f"<a href='snipai://dl/{idx}' style='text-decoration:none;'>"
            f"<img src='{ICON_DOWNLOAD_URI}' width='16' height='16' style='vertical-align:middle;'></a>"
            "&nbsp;&nbsp;&nbsp;"
            f"<a href='snipai://copy/{idx}' style='text-decoration:none;'>"
            f"<img src='{ICON_COPY_URI}' width='16' height='16' style='vertical-align:middle;'></a>"
            "</td></tr>"
            "<tr><td colspan='2' style='padding:10px 12px; color:#E3E3E3; "
            "font-family:\"Cascadia Code\",\"Consolas\",monospace; font-size:12px;'>"
            f"<pre style='margin:0;'>{esc_code}</pre></td></tr></table>"
        )
        code_blocks.append(card)
        return f"@@CODEBLOCK_{len(code_blocks) - 1}@@"

    s = re.sub(r"```([a-zA-Z0-9_+#-]*)\n?(.*?)```", _stash_code, text, flags=re.DOTALL)
    s = html.escape(s)

    s = re.sub(
        r"`([^`\n]+)`",
        r"<code style='background-color:#1E1F20; color:#A8C7FA; "
        r"font-family:\"Cascadia Code\",\"Consolas\",monospace; font-size:12px;'>\1</code>",
        s,
    )
    s = re.sub(r"\*\*([^*]+)\*\*", r"<b style='color:#FFFFFF;'>\1</b>", s)
    s = re.sub(r"\*([^*\n]+)\*", r"<i>\1</i>", s)

    lines = []
    for line in s.splitlines():
        if line.startswith("### "):
            lines.append(f"<div style='color:#E3E3E3; font-size:13px; font-weight:600; margin:6px 0 2px 0;'>{line[4:]}</div>")
        elif line.startswith("## "):
            lines.append(f"<div style='color:#F1F3F4; font-size:14px; font-weight:600; margin:7px 0 3px 0;'>{line[3:]}</div>")
        elif line.startswith("# "):
            lines.append(f"<div style='color:#FFFFFF; font-size:15px; font-weight:600; margin:8px 0 4px 0;'>{line[2:]}</div>")
        elif re.match(r"^\s*[-*]\s+", line):
            content = re.sub(r"^\s*[-*]\s+", "", line)
            lines.append(f"<div style='margin:2px 0 2px 12px;'>• {content}</div>")
        elif line.strip() == "":
            lines.append("<div style='height:4px;'></div>")
        else:
            lines.append(f"<div style='margin:2px 0;'>{line}</div>")

    out = "\n".join(lines)
    for idx, block in enumerate(code_blocks):
        out = out.replace(f"@@CODEBLOCK_{idx}@@", block)
    return out


# --------------------------------------------------------------------------- #
#  Helpers
# --------------------------------------------------------------------------- #

def pixmap_to_png_b64(pix: QPixmap, max_side: int = 1600) -> str:
    if pix.isNull():
        return ""
    if max(pix.width(), pix.height()) > max_side:
        pix = pix.scaled(
            max_side, max_side,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    buf.close()
    return base64.b64encode(bytes(ba)).decode("ascii")


def grab_virtual_desktop() -> tuple[QPixmap, QRect]:
    screens = QApplication.screens()
    if not screens:
        return QPixmap(), QRect()

    virtual = QRect()
    for s in screens:
        virtual = virtual.united(s.geometry())

    dpr = max((s.devicePixelRatio() for s in screens), default=1.0)
    dpr = max(1.0, dpr)
    w = max(1, int(round(virtual.width() * dpr)))
    h = max(1, int(round(virtual.height() * dpr)))

    canvas = QPixmap(w, h)
    canvas.fill(QColor(0, 0, 0))
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    for s in screens:
        shot = s.grabWindow(0)
        if shot.isNull():
            continue
        g = s.geometry()
        target = QRect(
            int(round((g.x() - virtual.x()) * dpr)),
            int(round((g.y() - virtual.y()) * dpr)),
            int(round(g.width() * dpr)),
            int(round(g.height() * dpr)),
        )
        painter.drawPixmap(target, shot, QRect(0, 0, shot.width(), shot.height()))
    painter.end()
    return canvas, virtual


# --------------------------------------------------------------------------- #
#  Windows Startup Shortcut Helpers
# --------------------------------------------------------------------------- #

def get_startup_shortcut_path() -> Path | None:
    appdata = os.environ.get("APPDATA", "")
    if not appdata:
        return None
    return (
        Path(appdata) / "Microsoft" / "Windows" / "Start Menu"
        / "Programs" / "Startup" / "SnipAI.lnk"
    )


def is_launch_at_startup() -> bool:
    p = get_startup_shortcut_path()
    return p is not None and p.exists()


def _ps_quote(s: str) -> str:
    return "'" + s.replace("'", "''") + "'"


def set_launch_at_startup(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    shortcut = get_startup_shortcut_path()
    if shortcut is None:
        return False
    try:
        shortcut.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        return False

    if not enabled:
        try:
            if shortcut.exists():
                shortcut.unlink()
            return True
        except Exception:
            return False

    if getattr(sys, "frozen", False):
        target = str(Path(sys.executable).resolve())
        arguments = ""
        working_dir = str(Path(sys.executable).resolve().parent)
    else:
        py_exe = Path(sys.executable).resolve()
        pyw = py_exe.with_name("pythonw.exe")
        target = str(pyw if pyw.exists() else py_exe)
        try:
            script_path = str(Path(__file__).resolve())
        except Exception:
            script_path = sys.argv[0]
        arguments = f'"{script_path}"'
        working_dir = str(Path(script_path).parent)

    ps_script = (
        "$ErrorActionPreference = 'Stop'\n"
        "$WshShell = New-Object -ComObject WScript.Shell\n"
        f"$Shortcut = $WshShell.CreateShortcut({_ps_quote(str(shortcut))})\n"
        f"$Shortcut.TargetPath = {_ps_quote(target)}\n"
        f"$Shortcut.Arguments = {_ps_quote(arguments)}\n"
        f"$Shortcut.WorkingDirectory = {_ps_quote(working_dir)}\n"
        "$Shortcut.WindowStyle = 7\n"
        "$Shortcut.Description = 'SnipAI - Double-Shift to Snip'\n"
        "$Shortcut.Save()\n"
    )
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".ps1", delete=False, encoding="utf-8") as f:
            f.write(ps_script)
            ps_path = f.name
    except Exception:
        return False

    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps_path],
            capture_output=True, timeout=15, creationflags=creation_flags,
        )
        return result.returncode == 0 and shortcut.exists()
    except Exception:
        return False
    finally:
        try:
            os.unlink(ps_path)
        except Exception:
            pass


# --------------------------------------------------------------------------- #
#  Global Double-Shift Hotkey
# --------------------------------------------------------------------------- #

class HotkeyListener(QThread):
    triggered = pyqtSignal()
    WINDOW = 0.45

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._last = 0.0
        self._armed = False
        self._pressed: set = set()
        self._listener = None

    def run(self) -> None:
        try:
            from pynput import keyboard as kb
        except Exception as exc:
            print("[SnipAI] pynput not available:", exc)
            return

        shift_keys = {kb.Key.shift, kb.Key.shift_l, kb.Key.shift_r}

        def on_press(key):
            if key in shift_keys:
                if key in self._pressed:
                    return
                self._pressed.add(key)
                now = time.monotonic()
                if self._armed and (now - self._last) <= self.WINDOW:
                    self._armed = False
                    self._last = 0.0
                    self.triggered.emit()
                else:
                    self._armed = True
                    self._last = now
            else:
                self._armed = False

        def on_release(key):
            if key in shift_keys:
                self._pressed.discard(key)

        try:
            self._listener = kb.Listener(on_press=on_press, on_release=on_release)
            self._listener.daemon = True
            self._listener.start()
            self._listener.join()
        except Exception as exc:
            print("[SnipAI] hotkey listener stopped:", exc)

    def stop(self) -> None:
        try:
            if self._listener is not None:
                self._listener.stop()
        except Exception:
            pass


# --------------------------------------------------------------------------- #
#  Snip Overlay
# --------------------------------------------------------------------------- #

class SnipOverlay(QWidget):
    snip_completed = pyqtSignal(QPixmap, QRect)
    cancelled = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        self._bg: QPixmap | None = None
        self._virtual = QRect()
        self._start = QPoint()
        self._end = QPoint()
        self._dragging = False
        self._angle = 0.0

        self._anim = QTimer(self)
        self._anim.setInterval(16)
        self._anim.timeout.connect(self._tick)

    def begin(self) -> None:
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._bg, self._virtual = grab_virtual_desktop()
        self._start = self._end = QPoint()
        self._dragging = False
        self._angle = 0.0

        self.setGeometry(self._virtual)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        self._anim.start()
        self.update()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self.grabKeyboard()

    def hideEvent(self, event) -> None:
        try:
            self._anim.stop()
        except Exception:
            pass
        try:
            self.releaseKeyboard()
        except Exception:
            pass
        super().hideEvent(event)

    def _tick(self) -> None:
        self._angle = (self._angle + 1.8) % 360.0
        self.update()

    def _teardown(self) -> None:
        try:
            self._anim.stop()
        except Exception:
            pass
        self._dragging = False
        self._start = QPoint()
        self._end = QPoint()
        self._bg = None

        for fn in (self.releaseKeyboard, self.releaseMouse, self.unsetCursor, self.clearFocus):
            try:
                fn()
            except Exception:
                pass

        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.hide()
        for _ in range(3):
            QApplication.processEvents()

    def _selection(self) -> QRect:
        return QRect(self._start, self._end).normalized().intersected(self.rect())

    def _crop(self, rect: QRect) -> QPixmap:
        if self._bg is None or self._virtual.isEmpty():
            return QPixmap()
        sx = self._bg.width() / max(1, self._virtual.width())
        sy = self._bg.height() / max(1, self._virtual.height())
        source = QRect(
            int(rect.x() * sx),
            int(rect.y() * sy),
            max(1, int(rect.width() * sx)),
            max(1, int(rect.height() * sy)),
        ).intersected(QRect(0, 0, self._bg.width(), self._bg.height()))
        return self._bg.copy(source)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._start = event.position().toPoint()
            self._end = self._start
            self._dragging = True
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancel()

    def mouseMoveEvent(self, event) -> None:
        if self._dragging:
            self._end = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton or not self._dragging:
            return
        self._dragging = False
        self._end = event.position().toPoint()
        rect = self._selection()
        if rect.width() < 6 or rect.height() < 6:
            self.cancel()
            return

        pix = self._crop(rect)
        screen_rect = QRect(
            self._virtual.x() + rect.x(),
            self._virtual.y() + rect.y(),
            rect.width(),
            rect.height(),
        )
        self._teardown()
        QTimer.singleShot(0, lambda: self.snip_completed.emit(pix, screen_rect))

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
        else:
            super().keyPressEvent(event)

    def cancel(self) -> None:
        self._teardown()
        self.cancelled.emit()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        if self._bg is not None:
            painter.drawPixmap(self.rect(), self._bg)
        else:
            painter.fillRect(self.rect(), QColor(14, 15, 20))

        if not self._dragging:
            painter.fillRect(self.rect(), QColor(6, 8, 12, 145))
            self._paint_hint(painter)
            painter.end()
            return

        selection = self._selection()
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(QRectF(self.rect()))
        path.addRoundedRect(QRectF(selection), 6, 6)
        painter.fillPath(path, QColor(6, 8, 12, 155))

        if selection.width() > 2 and selection.height() > 2:
            self._paint_glow(painter, QRectF(selection))
        if selection.width() >= 20 and selection.height() >= 20:
            self._paint_size_pill(painter, selection)
        painter.end()

    def _paint_glow(self, painter: QPainter, rect: QRectF) -> None:
        r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        gradient = QConicalGradient(QPointF(r.center()), -self._angle)
        gradient.setColorAt(0.00, QColor(ACCENT_A))
        gradient.setColorAt(0.25, QColor(ACCENT_B))
        gradient.setColorAt(0.50, QColor(ACCENT_C))
        gradient.setColorAt(0.75, QColor(ACCENT_D))
        gradient.setColorAt(1.00, QColor(ACCENT_A))
        brush = QBrush(gradient)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for width, opacity in ((14, 0.05), (9, 0.10), (5, 0.20)):
            pen = QPen(brush, width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.setOpacity(opacity)
            painter.drawRoundedRect(r, 6, 6)

        painter.setOpacity(1.0)
        painter.setPen(QPen(brush, 2.0))
        painter.drawRoundedRect(r, 6, 6)

    def _paint_size_pill(self, painter: QPainter, sel: QRect) -> None:
        text = f"{sel.width()} × {sel.height()}"
        font = QFont(self.font())
        font.setPointSize(9)
        font.setWeight(QFont.Weight.DemiBold)
        metrics = QFontMetrics(font)

        w = metrics.horizontalAdvance(text) + 20
        h = metrics.height() + 8
        x = max(4, min(sel.left(), self.width() - w - 6))
        y = sel.bottom() + 8 if sel.bottom() + 8 + h <= self.height() else sel.top() - h - 8
        pill = QRect(x, y, w, h)

        path = QPainterPath()
        path.addRoundedRect(QRectF(pill), h / 2.0, h / 2.0)
        painter.fillPath(path, QColor(19, 19, 20, 225))
        painter.setPen(QPen(QColor(255, 255, 255, 36), 1))
        painter.drawPath(path)

        painter.setPen(QColor(227, 227, 227))
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_hint(self, painter: QPainter) -> None:
        text = "Drag to snip  ·  Esc to cancel"
        font = QFont(self.font())
        font.setPointSize(10)
        metrics = QFontMetrics(font)
        w = metrics.horizontalAdvance(text) + 40
        h = 36
        pill = QRect(0, 0, w, h)
        pill.moveCenter(QPoint(self.width() // 2, 62))

        path = QPainterPath()
        path.addRoundedRect(QRectF(pill), h / 2.0, h / 2.0)
        painter.fillPath(path, QColor(19, 19, 20, 220))
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
        painter.drawPath(path)
        painter.setPen(QColor(227, 227, 227))
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)


# --------------------------------------------------------------------------- #
#  Compact Thumbnail Widget
# --------------------------------------------------------------------------- #

class Thumbnail(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(148, 108)
        self._pix: QPixmap | None = None

    def set_pixmap(self, pix: QPixmap) -> None:
        self._pix = pix
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 10, 10)
        painter.fillPath(path, QColor("#1E1F20"))

        painter.save()
        painter.setClipPath(path)
        if self._pix is not None and not self._pix.isNull():
            scaled = self._pix.scaled(
                self.size() - QSize(8, 8),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(
                (self.width() - scaled.width()) // 2,
                (self.height() - scaled.height()) // 2,
                scaled,
            )
        painter.restore()

        painter.setPen(QPen(QColor(255, 255, 255, 20), 1))
        painter.drawPath(path)
        painter.end()


# --------------------------------------------------------------------------- #
#  Gemini-Style Send Button & Pill Input Bar
# --------------------------------------------------------------------------- #

class SendButton(QPushButton):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(32, 32)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Send (Enter)")
        self._hovered = False

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        bg = (
            QColor("#3C4043")
            if not self.isEnabled()
            else (QColor("#FFFFFF") if self._hovered else QColor("#E3E3E3"))
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawEllipse(QRectF(0, 0, self.width(), self.height()))

        fg = QColor("#70757A") if not self.isEnabled() else QColor("#131314")
        pen = QPen(fg, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx, cy = self.width() / 2.0, self.height() / 2.0
        p.drawLine(QPointF(cx, cy + 5.5), QPointF(cx, cy - 5.5))
        p.drawLine(QPointF(cx - 4.8, cy - 1.0), QPointF(cx, cy - 5.5))
        p.drawLine(QPointF(cx + 4.8, cy - 1.0), QPointF(cx, cy - 5.5))
        p.end()


class PillInput(QFrame):
    submitted = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pillInput")
        self.setFixedHeight(42)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 4, 5, 4)
        layout.setSpacing(6)

        self.line = QLineEdit()
        self.line.setObjectName("pillLine")
        self.line.setPlaceholderText("Ask a follow-up…")
        self.line.returnPressed.connect(self._submit)
        self.line.installEventFilter(self)
        layout.addWidget(self.line, 1)

        self.send = SendButton()
        self.send.clicked.connect(self._submit)
        layout.addWidget(self.send)

    def _submit(self) -> None:
        text = self.line.text().strip()
        if text:
            self.line.clear()
            self.submitted.emit(text)

    def set_enabled(self, enabled: bool) -> None:
        self.line.setEnabled(enabled)
        self.send.setEnabled(enabled)

    def eventFilter(self, obj, event) -> bool:
        if obj is self.line:
            if event.type() == QEvent.Type.FocusIn:
                self.setProperty("focused", True)
                self.style().polish(self)
            elif event.type() == QEvent.Type.FocusOut:
                self.setProperty("focused", False)
                self.style().polish(self)
        return super().eventFilter(obj, event)


# --------------------------------------------------------------------------- #
#  Gemini API Worker
# --------------------------------------------------------------------------- #

class _RetryableError(Exception):
    pass


class GeminiWorker(QThread):
    ok = pyqtSignal(str)
    err = pyqtSignal(str)
    status = pyqtSignal(str)

    MAX_RETRIES = 2
    RETRY_DELAY = 1.5

    def __init__(self, api_key: str, model: str, contents: list) -> None:
        super().__init__()
        self._key = api_key
        self._model = model
        self._contents = contents
        self._stop = False

    def request_stop(self) -> None:
        self._stop = True

    def _sleep_interruptible(self, seconds: float) -> None:
        waited = 0.0
        while waited < seconds and not self._stop:
            time.sleep(0.1)
            waited += 0.1

    def run(self) -> None:
        last_exc: Exception | None = None
        for attempt in range(self.MAX_RETRIES + 1):
            if self._stop:
                return
            try:
                text = self._call_api()
                if not self._stop:
                    self.ok.emit(text)
                return
            except _RetryableError as exc:
                last_exc = exc
                if attempt < self.MAX_RETRIES and not self._stop:
                    self.status.emit(f"Server busy, retrying ({attempt + 1}/{self.MAX_RETRIES})…")
                    self._sleep_interruptible(self.RETRY_DELAY)
                    continue
                break
            except Exception as exc:
                if not self._stop:
                    self.err.emit(str(exc))
                return

        if not self._stop:
            self.err.emit(f"Request failed after retries.\n{last_exc or ''}")

    def _call_api(self) -> str:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent"
        payload = {
            "contents": self._contents,
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 900},
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._key},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "ignore")
            if exc.code in (429, 503) or "UNAVAILABLE" in body.upper() or "HIGH DEMAND" in body.upper():
                raise _RetryableError(f"HTTP {exc.code}: server busy")
            raise RuntimeError(f"Gemini API error {exc.code}\n{body[:360]}")
        except urllib.error.URLError as exc:
            raise _RetryableError(f"Network error: {exc.reason}")
        except TimeoutError:
            raise _RetryableError("Request timed out")

        candidates = data.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(p.get("text", "") for p in parts).strip()
        if not text:
            raise RuntimeError("Gemini returned an empty response.")
        return text


# --------------------------------------------------------------------------- #
#  Matte Obsidian Gemini Stylesheet
# --------------------------------------------------------------------------- #

WINDOW_QSS = """
* { font-family: "Segoe UI", "Inter", Arial, sans-serif; }

QLabel#title { color: #E3E3E3; font-size: 13px; font-weight: 600; letter-spacing: 0.2px; }
QLabel#dot   { color: #A8C7FA; font-size: 11px; }
QLabel#section { color: #C4C7C5; font-size: 12px; font-weight: 500; }
QLabel#hint  { color: #8E918F; font-size: 11px; }

QTextEdit {
    background: transparent;
    border: none;
    color: #E3E3E3;
    font-size: 13px;
    font-weight: 400;
    selection-background-color: #2A4365;
    selection-color: #FFFFFF;
}

QLineEdit {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    padding: 8px 12px;
    color: #E3E3E3;
    font-size: 12px;
}
QLineEdit:focus { border: 1px solid #A8C7FA; }

QLineEdit#pillLine {
    background: transparent;
    border: none;
    padding: 0px 2px;
    color: #E3E3E3;
    font-size: 13px;
}

QComboBox {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    padding: 8px 12px;
    color: #E3E3E3;
    font-size: 12px;
}
QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #1E1F20;
    color: #E3E3E3;
    border: 1px solid rgba(255, 255, 255, 0.12);
    selection-background-color: #2A4365;
}

QCheckBox { color: #E3E3E3; font-size: 12px; spacing: 8px; }
QCheckBox::indicator {
    width: 15px; height: 15px;
    border-radius: 4px;
    border: 1px solid rgba(255, 255, 255, 0.25);
    background: #1E1F20;
}
QCheckBox::indicator:checked { background: #A8C7FA; border: 1px solid #A8C7FA; }

QPushButton { border: none; }

QPushButton#primary {
    color: #131314;
    font-size: 12px;
    font-weight: 600;
    padding: 7px 16px;
    border-radius: 10px;
    background: #A8C7FA;
}
QPushButton#primary:hover { background: #C2D7FC; }

QPushButton#ghost {
    color: #C4C7C5;
    font-size: 12px;
    padding: 7px 14px;
    border-radius: 10px;
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#ghost:hover { background: #28292A; color: #FFFFFF; }

QPushButton#chip {
    color: #C4C7C5;
    font-size: 11px;
    font-weight: 500;
    padding: 4px 11px;
    border-radius: 12px;
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#chip:hover {
    background: #282A2D;
    border: 1px solid rgba(168, 199, 250, 0.45);
    color: #E3E3E3;
}
QPushButton#chip:disabled { color: #5F6368; }

/* Curved pill buttons everywhere (Copy image, New snip, Copy, Copy code, Download, Retry) */
QPushButton#actionBtn {
    color: #C4C7C5;
    font-size: 11px;
    font-weight: 500;
    padding: 4px 11px;
    border-radius: 11px;
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#actionBtn:hover {
    background: #282A2D;
    border: 1px solid rgba(168, 199, 250, 0.45);
    color: #FFFFFF;
}

QPushButton#close {
    color: #9AA0A6;
    font-size: 13px;
    font-weight: 500;
    background: transparent;
    border-radius: 7px;
    min-width: 26px; max-width: 26px;
    min-height: 24px; max-height: 24px;
}
QPushButton#close:hover { background: rgba(255, 90, 95, 0.20); color: #FF7B7F; }

QFrame#pillInput {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 21px;
}
QFrame#pillInput[focused="true"] {
    background: #242527;
    border: 1px solid rgba(168, 199, 250, 0.55);
}

QScrollBar:vertical { background: transparent; width: 7px; margin: 2px 0; }
QScrollBar::handle:vertical { background: rgba(255, 255, 255, 0.14); border-radius: 3px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.25); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
"""


# --------------------------------------------------------------------------- #
#  Result Window (v3.2 — In-session live chat thread + smart code actions)
# --------------------------------------------------------------------------- #

class ResultWindow(QWidget):
    re_snip = pyqtSignal()

    DEFAULT_SIZE = QSize(800, 340)
    HEADER_HEIGHT = 40

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(660, 280)
        self.resize(self.DEFAULT_SIZE)
        self.setStyleSheet(WINDOW_QSS)

        self._pixmap: QPixmap | None = None
        self._worker: GeminiWorker | None = None
        self._drag_offset: QPoint | None = None
        self._anim_group: QParallelAnimationGroup | None = None
        self._spin_index = 0
        self._status_text = "Thinking"
        self._pinned = True

        # In-session memory only (never saved to disk)
        self._history: list = []
        self._history_before_last: list = []
        self._thread: list[tuple[str, str]] = []  # [("user"|"assistant", text)]
        self._last_turn: dict | None = None
        self._pending_user_turn: dict | None = None
        self._pending_user_label: str = ""
        self._last_answer_md: str = ""
        self._last_code: str = ""
        self._last_code_lang: str = ""
        self._card_blocks: list[tuple[str, str]] = []

        self._spin_timer = QTimer(self)
        self._spin_timer.timeout.connect(self._spin_tick)

        self._build_ui()
        self._install_shortcuts()

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(14, 14)
        self._grip.setStyleSheet("background: transparent;")
        self._grip.raise_()

        self._update_pin_button()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 10, 16, 14)
        root.setSpacing(8)

        # Header
        header = QHBoxLayout()
        header.setSpacing(8)
        dot = QLabel("✦")
        dot.setObjectName("dot")
        title = QLabel("Snip AI")
        title.setObjectName("title")
        header.addWidget(dot)
        header.addWidget(title)
        header.addStretch(1)

        self.btn_pin = QPushButton("Pinned")
        self.btn_pin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_pin.setFixedHeight(24)
        self.btn_pin.clicked.connect(self._toggle_pin)
        header.addWidget(self.btn_pin)

        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("close")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Close (Esc)")
        self.btn_close.pressed.connect(self.hide)
        self.btn_close.clicked.connect(self.hide)
        header.addWidget(self.btn_close)
        root.addLayout(header)

        # Body
        body = QHBoxLayout()
        body.setSpacing(14)

        # Compact left sidebar
        left = QVBoxLayout()
        left.setSpacing(6)
        self.thumb = Thumbnail()
        left.addWidget(self.thumb)

        self.btn_copy_img = QPushButton("Copy image")
        self.btn_copy_img.setObjectName("actionBtn")
        self.btn_copy_img.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_img.clicked.connect(self._copy_image)
        left.addWidget(self.btn_copy_img)

        self.btn_new = QPushButton("New snip")
        self.btn_new.setObjectName("actionBtn")
        self.btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new.setToolTip("New snip (Ctrl+R)")
        self.btn_new.clicked.connect(self._request_new_snip)
        left.addWidget(self.btn_new)

        left.addStretch(1)
        body.addLayout(left)

        # Right column: live multi-turn thread + smart action bar + pill input
        right = QVBoxLayout()
        right.setSpacing(6)

        self.answer = QTextBrowser()
        self.answer.setOpenLinks(False)
        self.answer.setOpenExternalLinks(False)
        self.answer.anchorClicked.connect(self._on_card_action)
        self.answer.setReadOnly(True)
        self.answer.setFrameShape(QFrame.Shape.NoFrame)
        self.answer.setPlaceholderText("Analyzing snip…")
        self.answer.document().setDocumentMargin(4)
        self.answer.viewport().setAutoFillBackground(False)
        right.addWidget(self.answer, 1)

        chips_bar = QHBoxLayout()
        chips_bar.setSpacing(6)
        chips_bar.setContentsMargins(0, 2, 0, 2)
        self._chips: list[QPushButton] = []
        for label, prompt in CHIP_PROMPTS:
            btn = QPushButton(label)
            btn.setObjectName("chip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(lambda _c=False, p=prompt, l=label: self._run_chip(p, l))
            chips_bar.addWidget(btn)
            self._chips.append(btn)

        chips_bar.addStretch(1)

        self.btn_copy_text = QPushButton("Copy")
        self.btn_copy_text.setObjectName("actionBtn")
        self.btn_copy_text.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_text.clicked.connect(self._copy_answer)
        chips_bar.addWidget(self.btn_copy_text)

        self.btn_copy_code = QPushButton("Copy code")
        self.btn_copy_code.setObjectName("actionBtn")
        self.btn_copy_code.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_code.clicked.connect(self._copy_code)
        self.btn_copy_code.hide()
        chips_bar.addWidget(self.btn_copy_code)

        self.btn_download = QPushButton("Download")
        self.btn_download.setObjectName("actionBtn")
        self.btn_download.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_download.clicked.connect(self._download_output)
        self.btn_download.hide()
        chips_bar.addWidget(self.btn_download)

        self.btn_regen = QPushButton("Retry")
        self.btn_regen.setObjectName("actionBtn")
        self.btn_regen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_regen.clicked.connect(self._regenerate)
        chips_bar.addWidget(self.btn_regen)

        right.addLayout(chips_bar)

        self.pill_input = PillInput()
        self.pill_input.submitted.connect(self._on_pill_submit)
        right.addWidget(self.pill_input)

        body.addLayout(right, 1)
        root.addLayout(body, 1)

    def _install_shortcuts(self) -> None:
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self._request_new_snip)
        QShortcut(QKeySequence("Esc"), self, activated=self.hide)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        painter.fillPath(path, QColor(19, 19, 20, 248))
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1.0))
        painter.drawPath(path)
        painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._grip.move(self.width() - 16, self.height() - 16)
        self._grip.raise_()

    def mousePressEvent(self, event) -> None:
        if not self.isActiveWindow():
            self.raise_()
            self.activateWindow()
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= self.HEADER_HEIGHT:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    # -- Thread Rendering -------------------------------------------------- #

    def _render_thread(self, status_line: str = "") -> None:
        self._card_blocks = []
        blocks: list[str] = []
        for i, (role, content) in enumerate(self._thread):
            if role == "user":
                esc = html.escape(content)
                blocks.append(
                    "<div style='margin:8px 0 4px 0; padding:6px 10px; "
                    "background-color:#1E1F20; color:#A8C7FA; font-size:12px;'>"
                    f"<b>You:</b> {esc}</div>"
                )
            else:
                if i > 0 and self._thread[i - 1][0] == "assistant":
                    blocks.append("<hr style='color:#2A2B2E;'>")
                blocks.append(
                    f"<div style='color:#E3E3E3; font-size:13px; margin:2px 0 6px 0;'>{md_to_html(content, self._card_blocks)}</div>"
                )
        if status_line:
            blocks.append(
                f"<div style='color:#8E918F; font-size:12px; font-style:italic; margin:6px 0;'>{html.escape(status_line)}</div>"
            )
        self.answer.setHtml("".join(blocks))
        sb = self.answer.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_card_action(self, url: QUrl) -> None:
        if url.scheme() != "snipai":
            return
        action = url.host()
        try:
            idx = int(url.path().lstrip("/"))
            lang, content = self._card_blocks[idx]
        except Exception:
            return

        if action == "copy":
            QApplication.clipboard().setText(content)
            self._flash_button(self.btn_copy_text, "Copied")
        elif action == "dl":
            ext_map = {
                "python": "py", "py": "py", "cpp": "cpp", "c++": "cpp",
                "c": "c", "java": "java", "javascript": "js", "js": "js",
                "html": "html", "css": "css", "json": "json", "sql": "sql",
            }
            ext = ext_map.get(lang, "txt")
            path, _ = QFileDialog.getSaveFileName(self, "Save snippet", f"snippet.{ext}", f"*.{ext};;All Files (*)")
            if path:
                Path(path).write_text(content, encoding="utf-8")

    # -- Public API -------------------------------------------------------- #

    def show_snip(self, pixmap: QPixmap, snip_rect: QRect | None = None) -> None:
        self._history = []
        self._history_before_last = []
        self._thread = []
        self._last_turn = None
        self._pending_user_turn = None
        self._pending_user_label = ""
        self._last_answer_md = ""
        self._last_code = ""
        self._last_code_lang = ""
        self.btn_copy_code.hide()
        self.btn_download.hide()

        self._pixmap = pixmap
        self.thumb.set_pixmap(pixmap)
        self.answer.clear()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)
        self.pill_input.line.clear()

        self._position_near_snip(snip_rect)
        self._fade_in()
        self._ask(DEFAULT_PROMPT, user_label="", include_image=True, reset_history=False)

    def _position_near_snip(self, snip_rect: QRect | None) -> None:
        screen = (
            QApplication.screenAt(snip_rect.center())
            if snip_rect is not None and not snip_rect.isEmpty()
            else QApplication.screenAt(QCursor.pos())
        ) or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        w = min(self.width(), max(660, avail.width() - 40))
        h = min(self.height(), max(280, avail.height() - 40))
        self.resize(w, h)

        if snip_rect is None or snip_rect.isEmpty():
            self.move(avail.x() + (avail.width() - w) // 2, avail.y() + (avail.height() - h) // 2)
            return

        gap = 12
        x = max(avail.left(), min(snip_rect.x(), avail.right() - w + 1))
        y = snip_rect.bottom() + gap
        if y + h > avail.bottom() + 1:
            y = snip_rect.top() - h - gap
        y = max(avail.top(), min(y, avail.bottom() - h + 1))
        self.move(x, y)

    def _fade_in(self) -> None:
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        target = self.pos()
        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(160)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(190)
        slide.setStartValue(target + QPoint(0, 12))
        slide.setEndValue(target)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.start()
        self._anim_group = group

    def _toggle_pin(self) -> None:
        self._pinned = not self._pinned
        geom = self.geometry()
        was_visible = self.isVisible()
        if was_visible:
            self.hide()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self._pinned)
        if was_visible:
            self.setGeometry(geom)
            self.show()
            if self._pinned:
                self.raise_()
                self.activateWindow()
        self._update_pin_button()

    def _update_pin_button(self) -> None:
        if self._pinned:
            self.btn_pin.setText("Pinned")
            self.btn_pin.setStyleSheet(
                "QPushButton { color: #A8C7FA; font-size: 11px; font-weight: 500; "
                "background: rgba(168, 199, 250, 0.14); "
                "border: 1px solid rgba(168, 199, 250, 0.35); "
                "border-radius: 7px; padding: 2px 9px; }"
                "QPushButton:hover { background: rgba(168, 199, 250, 0.22); }"
            )
        else:
            self.btn_pin.setText("Pin")
            self.btn_pin.setStyleSheet(
                "QPushButton { color: #9AA0A6; font-size: 11px; font-weight: 500; "
                "background: transparent; border: 1px solid rgba(255,255,255,0.10); "
                "border-radius: 7px; padding: 2px 9px; }"
                "QPushButton:hover { background: rgba(255,255,255,0.08); color: #E3E3E3; }"
            )

    # -- AI Flow ----------------------------------------------------------- #

    def _run_chip(self, prompt: str, label: str) -> None:
        if self._pixmap and not (self._worker and self._worker.isRunning()):
            self._ask(prompt, user_label=label, include_image=True, reset_history=False)

    def _on_pill_submit(self, question: str) -> None:
        if self._pixmap and not (self._worker and self._worker.isRunning()):
            self._ask(question, user_label=question, include_image=(len(self._history) == 0), reset_history=False)

    def _regenerate(self) -> None:
        if self._last_turn and not (self._worker and self._worker.isRunning()):
            self._history = list(self._history_before_last)
            if self._thread and self._thread[-1][0] == "assistant":
                self._thread.pop()
            if self._thread and self._thread[-1][0] == "user" and self._last_turn["label"]:
                self._thread.pop()
            self._ask(
                self._last_turn["prompt"],
                user_label=self._last_turn["label"],
                include_image=self._last_turn["include_image"],
                reset_history=False,
            )

    def _ask(self, prompt: str, user_label: str = "", include_image: bool = True, reset_history: bool = False) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        key = get_api_key()
        if not key:
            key, ok = QInputDialog.getText(
                self, "Gemini API key", "Paste your Google Gemini API key:", QLineEdit.EchoMode.Password
            )
            key = key.strip()
            if not (ok and key):
                self.answer.setHtml(self._html_notice("API key missing", "Open Settings from the tray icon to add your key."))
                return
            cfg = load_config()
            cfg["api_key"] = key
            save_config(cfg)

        if reset_history:
            self._history = []
            self._thread = []

        self._history_before_last = list(self._history)
        self._last_turn = {"prompt": prompt, "label": user_label, "include_image": include_image}
        self._pending_user_label = user_label

        if user_label:
            self._thread.append(("user", user_label))

        user_parts = []
        if include_image:
            user_parts.append({"inline_data": {"mime_type": "image/png", "data": pixmap_to_png_b64(self._pixmap)}})
        user_parts.append({"text": prompt})

        contents = list(self._history) + [{"role": "user", "parts": user_parts}]
        self._pending_user_turn = {"role": "user", "parts": user_parts}

        self._start_spinner("Thinking")
        self._set_chips_enabled(False)
        self.pill_input.set_enabled(False)

        self._worker = GeminiWorker(key, get_model(), contents)
        self._worker.ok.connect(self._on_answer)
        self._worker.err.connect(self._on_error)
        self._worker.status.connect(self._on_status)
        self._worker.start()

    def _set_chips_enabled(self, enabled: bool) -> None:
        for btn in self._chips:
            btn.setEnabled(enabled)

    def _start_spinner(self, text: str = "Thinking") -> None:
        self._status_text = text
        self._spin_index = 0
        self._spin_timer.start(360)
        self._spin_tick()

    def _spin_tick(self) -> None:
        base = self._status_text or "Thinking"
        msg = base if base.endswith("…") else base + "." * (self._spin_index % 4)
        if self._thread:
            self._render_thread(status_line=msg)
        else:
            self.answer.setPlaceholderText(msg)
        self._spin_index += 1

    def _stop_spinner(self) -> None:
        self._spin_timer.stop()
        self.answer.setPlaceholderText("")

    def _on_status(self, msg: str) -> None:
        self._status_text = msg
        self._spin_tick()

    @staticmethod
    def _extract_code(markdown_text: str) -> tuple[str, str]:
        match = re.search(r"```([a-zA-Z0-9_+#-]*)\n?(.*?)```", markdown_text, re.DOTALL)
        if not match:
            return "", ""
        return match.group(1).strip().lower(), match.group(2).strip()

    def _on_answer(self, text: str) -> None:
        self._stop_spinner()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)

        self._last_answer_md = text
        self._thread.append(("assistant", text))
        self._render_thread()

        lang, code = self._extract_code(text)
        self._last_code_lang, self._last_code = lang, code
        has_code = bool(code)
        self.btn_copy_code.setVisible(has_code)
        self.btn_download.setVisible(has_code)

        if self._pending_user_turn is not None:
            self._history.append(self._pending_user_turn)
            self._history.append({"role": "model", "parts": [{"text": text}]})
            self._pending_user_turn = None

    def _on_error(self, message: str) -> None:
        self._stop_spinner()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)
        self._thread.append(("assistant", f"**Error:** {message}"))
        self._render_thread()

    @staticmethod
    def _html_notice(title: str, body: str) -> str:
        return (
            f"<div style='color:#F28B82; font-weight:600; font-size:13px;'>{title}</div>"
            f"<div style='color:#9AA0A6; font-size:12px; margin-top:6px;'>{body.replace(chr(10), '<br>')}</div>"
        )

    def _copy_image(self) -> None:
        if self._pixmap and not self._pixmap.isNull():
            QApplication.clipboard().setPixmap(self._pixmap)
            self._flash_button(self.btn_copy_img, "Copied")

    def _copy_answer(self) -> None:
        text = self._last_answer_md.strip() or self.answer.toPlainText().strip()
        if text:
            QApplication.clipboard().setText(text)
            self._flash_button(self.btn_copy_text, "Copied")

    def _copy_code(self) -> None:
        if self._last_code:
            QApplication.clipboard().setText(self._last_code)
            self._flash_button(self.btn_copy_code, "Copied")

    def _download_output(self) -> None:
        ext_map = {
            "python": "py", "py": "py", "cpp": "cpp", "c++": "cpp",
            "c": "c", "java": "java", "javascript": "js", "js": "js",
            "html": "html", "css": "css", "json": "json", "sql": "sql",
        }
        ext = ext_map.get(self._last_code_lang, "txt")
        content = self._last_code or self._last_answer_md.strip()
        if not content:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save snippet", f"snippet.{ext}", f"*.{ext};;All Files (*)")
        if path:
            Path(path).write_text(content, encoding="utf-8")
            self._flash_button(self.btn_download, "Saved")

    def _flash_button(self, button: QPushButton, text: str) -> None:
        original = button.text()
        button.setText(text)
        QTimer.singleShot(1000, lambda: button.setText(original))

    def _request_new_snip(self) -> None:
        self.hide()
        self.re_snip.emit()

    def shutdown(self) -> None:
        self._spin_timer.stop()
        if self._worker and self._worker.isRunning():
            self._worker.request_stop()
            self._worker.wait(1200)
        self._history.clear()
        self._history_before_last.clear()
        self._thread.clear()
        self._last_turn = None
        self._pending_user_turn = None


# --------------------------------------------------------------------------- #
#  Settings Dialog
# --------------------------------------------------------------------------- #

class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedSize(480, 390)
        self.setStyleSheet(WINDOW_QSS)
        self._drag_offset: QPoint | None = None
        self._build_ui()
        self._load_current()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(22, 16, 22, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.addWidget(QLabel("SnipAI Settings", objectName="title"))
        header.addStretch(1)
        btn_close = QPushButton("✕", objectName="close")
        btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_close.clicked.connect(self.reject)
        header.addWidget(btn_close)
        root.addLayout(header)

        root.addWidget(QLabel("Gemini API Key", objectName="section"))
        key_row = QHBoxLayout()
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("Paste your Google Gemini API key")
        key_row.addWidget(self.key_input, 1)
        toggle = QPushButton("Show", objectName="ghost")
        toggle.setCheckable(True)
        toggle.toggled.connect(
            lambda v: (
                self.key_input.setEchoMode(QLineEdit.EchoMode.Normal if v else QLineEdit.EchoMode.Password),
                toggle.setText("Hide" if v else "Show"),
            )
        )
        key_row.addWidget(toggle)
        root.addLayout(key_row)

        root.addWidget(QLabel("Gemini Model", objectName="section"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItems(MODEL_PRESETS)
        root.addWidget(self.model_combo)

        root.addWidget(QLabel("Startup", objectName="section"))
        self.startup_check = QCheckBox("Launch SnipAI automatically at Windows startup")
        root.addWidget(self.startup_check)

        root.addWidget(QLabel("Saved locally in ~/.snipai/config.json", objectName="hint"))
        root.addStretch(1)

        footer = QHBoxLayout()
        footer.addStretch(1)
        footer.addWidget(QPushButton("Cancel", objectName="ghost", clicked=self.reject))
        footer.addWidget(QPushButton("Save", objectName="primary", clicked=self._save))
        root.addLayout(footer)

    def _load_current(self) -> None:
        cfg = load_config()
        self.key_input.setText(cfg.get("api_key", "").strip() or os.environ.get("GEMINI_API_KEY", ""))
        self.model_combo.setCurrentText(cfg.get("model", "").strip() or DEFAULT_MODEL)
        self.startup_check.setChecked(is_launch_at_startup())

    def _save(self) -> None:
        cfg = load_config()
        key = self.key_input.text().strip()
        if key:
            cfg["api_key"] = key
        else:
            cfg.pop("api_key", None)
        cfg["model"] = self.model_combo.currentText().strip() or DEFAULT_MODEL
        save_config(cfg)

        if not set_launch_at_startup(self.startup_check.isChecked()):
            QMessageBox.warning(self, "SnipAI", "Could not update startup shortcut.")
            return
        self.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        path = QPainterPath()
        path.addRoundedRect(rect, 16, 16)
        painter.fillPath(path, QColor(19, 19, 20, 252))
        painter.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        painter.drawPath(path)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 48:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None


# --------------------------------------------------------------------------- #
#  Tray Icon + Controller
# --------------------------------------------------------------------------- #

def make_app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(6, 6, 52, 52), 14, 14)
    painter.fillPath(path, QColor("#A8C7FA"))
    pen = QPen(QColor("#131314"), 5)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(32, 18, 32, 46)
    painter.drawLine(18, 32, 46, 32)
    painter.end()
    return QIcon(pixmap)


class SnipAIApp(QObject):
    def __init__(self, app: QApplication) -> None:
        super().__init__()
        self.app = app
        self._last_trigger = 0.0

        self.overlay = SnipOverlay()
        self.overlay.snip_completed.connect(self._on_snip)

        self.result = ResultWindow()
        self.result.re_snip.connect(self.start_snip)

        self.listener = HotkeyListener()
        self.listener.triggered.connect(self.start_snip)
        self.listener.start()

        self.tray: QSystemTrayIcon | None = None
        self._setup_tray()

    def _setup_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = make_app_icon()
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip(f"SnipAI — Double-Shift to snip\nModel: {get_model()}")

        menu = QMenu()
        menu.addAction("Snip now (Double Shift)", self.start_snip)
        menu.addAction("Show last result", self._show_result)
        menu.addSeparator()
        menu.addAction("Settings…", self._open_settings)
        menu.addSeparator()
        menu.addAction("Quit", self.quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(
            lambda r: self.start_snip() if r == QSystemTrayIcon.ActivationReason.DoubleClick else None
        )
        self.tray.show()
        self.app.setWindowIcon(icon)

    def _show_result(self) -> None:
        if self.result._pixmap is not None:
            self.result.show()
            self.result.raise_()
            self.result.activateWindow()
        else:
            QMessageBox.information(None, "SnipAI", "No snip yet. Press Shift twice to snip.")

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.result if self.result.isVisible() else None)
        if dialog.exec() == QDialog.DialogCode.Accepted and self.tray is not None:
            self.tray.setToolTip(f"SnipAI — Double-Shift to snip\nModel: {get_model()}")
            self.tray.showMessage("SnipAI", "Settings saved.", QSystemTrayIcon.MessageIcon.Information, 1800)

    def start_snip(self) -> None:
        if self.overlay.isVisible():
            return
        now = time.monotonic()
        if now - self._last_trigger < 0.30:
            return
        self._last_trigger = now
        if self.result.isVisible():
            self.result.hide()
        QApplication.processEvents()
        QTimer.singleShot(120, self.overlay.begin)

    def _on_snip(self, pixmap: QPixmap, rect: QRect) -> None:
        if not pixmap.isNull():
            QApplication.clipboard().setPixmap(pixmap)
            self.result.show_snip(pixmap, rect)

    def quit(self) -> None:
        self.listener.stop()
        self.listener.wait(800)
        self.result.shutdown()
        self.overlay.hide()
        self.result.hide()
        if self.tray:
            self.tray.hide()
        self.app.quit()


# --------------------------------------------------------------------------- #
#  Entry Point
# --------------------------------------------------------------------------- #

def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SnipAI")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")

    try:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    lock_file = QLockFile(str(LOCK_PATH))
    if not lock_file.tryLock(100):
        print("[SnipAI] Already running.")
        return 0
    app._snipai_lock = lock_file

    controller = SnipAIApp(app)
    app.aboutToQuit.connect(controller.listener.stop)
    print("[SnipAI] running — press Shift twice to snip.")

    try:
        return app.exec()
    finally:
        try:
            lock_file.unlock()
        except Exception:
            pass
        controller.listener.stop()


if __name__ == "__main__":
    sys.exit(main())