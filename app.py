#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SnipAI v3.0 — Single-file desktop Screen-Snip AI assistant.

Gemini-style dark palette, minimal chrome, clean typography.

Requirements
------------
    pip install PyQt6 pynput

Run
---
    python app.py

Trigger
-------
    Double-tap SHIFT  (global hotkey)
    Or double-click the tray icon.

Shortcuts (ResultWindow focused)
--------------------------------
    Ctrl+R   New snip
    Esc      Close ResultWindow
"""

from __future__ import annotations

import base64
import json
import os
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
    QSize, QThread, QTimer, Qt, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QCursor, QFont, QFontMetrics,
    QIcon, QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QShortcut,
)
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QHBoxLayout,
    QInputDialog, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton,
    QSizeGrip, QSystemTrayIcon, QTextEdit, QVBoxLayout, QWidget,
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
    "2. List up to five key details, values or pieces of text worth noting.\n"
    "Be brief — no preamble, no markdown headers."
)

CHIP_PROMPTS = [
    ("Explain",   "Explain what is shown in this screenshot in clear, simple terms."),
    ("Solve",     "Solve the problem shown in this screenshot. Explain your reasoning briefly and give the final answer."),
    ("OCR",       "Extract all the text from this screenshot. Preserve line breaks, headings and layout as much as possible. Return only the extracted text, no commentary."),
    ("Translate", "Translate all the text in this screenshot into English. If the text is already in English, translate it into Hindi."),
]

# Gemini dark palette
BG_TOP       = "#18181B"
BG_BOTTOM    = "#131314"
SURFACE      = "#1E1F20"
SURFACE_HI   = "#202124"
SURFACE_EL   = "#2A2B2D"
CODE_BG      = "#0D0F12"
TEXT_PRIMARY = "#E3E3E3"
TEXT_MUTED   = "#9AA0A6"
TEXT_DIM     = "#8B93A9"
ACCENT       = "#A8C7FA"   # soft Gemini blue

# Overlay glow (kept from v2.5 — this is the colorful selection border)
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
        source = QRect(0, 0, shot.width(), shot.height())
        painter.drawPixmap(target, shot, source)
    painter.end()

    return canvas, virtual


# --------------------------------------------------------------------------- #
#  Windows startup shortcut helpers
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
        with tempfile.NamedTemporaryFile(
            "w", suffix=".ps1", delete=False, encoding="utf-8"
        ) as f:
            f.write(ps_script)
            ps_path = f.name
    except Exception:
        return False

    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            [
                "powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
                "-File", ps_path,
            ],
            capture_output=True, timeout=15,
            creationflags=creation_flags,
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
#  Global Double-Shift hotkey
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
            print("[SnipAI] pynput not available — Double-Shift disabled.", exc)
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
#  Snip overlay (keeps the glowing conic-gradient border)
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

        try:
            self.releaseKeyboard()
        except Exception:
            pass
        try:
            self.releaseMouse()
        except Exception:
            pass
        try:
            self.unsetCursor()
        except Exception:
            pass
        self.clearFocus()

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

    # -- painting ---------------------------------------------------------- #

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
        path.addRoundedRect(QRectF(selection), 5, 5)
        painter.fillPath(path, QColor(6, 8, 12, 152))

        if selection.width() > 2 and selection.height() > 2:
            self._paint_guides(painter, selection)
            self._paint_glow(painter, QRectF(selection))

        if selection.width() >= 20 and selection.height() >= 20:
            self._paint_size_pill(painter, selection)

        painter.end()

    def _paint_guides(self, painter: QPainter, sel: QRect) -> None:
        pen = QPen(QColor(255, 255, 255, 38), 1, Qt.PenStyle.DashLine)
        pen.setDashPattern([4, 6])
        painter.setPen(pen)
        painter.drawLine(sel.left(), 0, sel.left(), self.height())
        painter.drawLine(sel.right(), 0, sel.right(), self.height())
        painter.drawLine(0, sel.top(), self.width(), sel.top())
        painter.drawLine(0, sel.bottom(), self.width(), sel.bottom())

    def _paint_glow(self, painter: QPainter, rect: QRectF) -> None:
        r = rect.adjusted(0.5, 0.5, -0.5, -0.5)
        if r.width() <= 2 or r.height() <= 2:
            return

        gradient = QConicalGradient(QPointF(r.center()), -self._angle)
        gradient.setColorAt(0.00, QColor(ACCENT_A))
        gradient.setColorAt(0.25, QColor(ACCENT_B))
        gradient.setColorAt(0.50, QColor(ACCENT_C))
        gradient.setColorAt(0.75, QColor(ACCENT_D))
        gradient.setColorAt(1.00, QColor(ACCENT_A))
        brush = QBrush(gradient)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        for width, opacity in ((16, 0.05), (11, 0.08), (7, 0.14), (4, 0.26)):
            pen = QPen(brush, width)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.setOpacity(opacity)
            painter.drawRoundedRect(r, 5, 5)

        painter.setOpacity(1.0)
        pen = QPen(brush, 2.2)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.drawRoundedRect(r, 5, 5)

        inner = QPen(QColor(255, 255, 255, 70), 1)
        painter.setPen(inner)
        painter.drawRoundedRect(r.adjusted(2.2, 2.2, -2.2, -2.2), 4, 4)

        painter.setPen(QPen(QColor(255, 255, 255, 220), 1.4))
        painter.setBrush(QBrush(QColor(255, 255, 255, 235)))
        for corner in (r.topLeft(), r.topRight(), r.bottomLeft(), r.bottomRight()):
            painter.drawEllipse(corner, 3.2, 3.2)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_size_pill(self, painter: QPainter, sel: QRect) -> None:
        text = f"{sel.width()}  ×  {sel.height()}"
        font = QFont(self.font())
        font.setPointSize(9)
        font.setBold(True)
        metrics = QFontMetrics(font)

        w = metrics.horizontalAdvance(text) + 22
        h = metrics.height() + 10
        x = sel.left()
        y = sel.bottom() + 9
        if y + h > self.height():
            y = sel.top() - h - 9
        if x + w > self.width():
            x = self.width() - w - 6
        if x < 4:
            x = 4

        pill = QRect(x, y, w, h)
        path = QPainterPath()
        path.addRoundedRect(QRectF(pill), h / 2.0, h / 2.0)

        painter.fillPath(path, QColor(10, 12, 18, 215))
        painter.setPen(QPen(QColor(0, 229, 255, 150), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        painter.setPen(QColor(240, 244, 255))
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_hint(self, painter: QPainter) -> None:
        text = "Drag to snip   ·   Esc to cancel"
        font = QFont(self.font())
        font.setPointSize(10)
        metrics = QFontMetrics(font)

        w = metrics.horizontalAdvance(text) + 44
        h = 38
        pill = QRect(0, 0, w, h)
        pill.moveCenter(QPoint(self.width() // 2, 66))

        path = QPainterPath()
        path.addRoundedRect(QRectF(pill), h / 2.0, h / 2.0)

        painter.fillPath(path, QColor(12, 14, 20, 200))
        painter.setPen(QPen(QColor(255, 255, 255, 42), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)

        painter.setPen(QColor(228, 233, 245))
        painter.setFont(font)
        painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, text)


# --------------------------------------------------------------------------- #
#  Thumbnail widget
# --------------------------------------------------------------------------- #

class Thumbnail(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedSize(170, 95)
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

        painter.fillPath(path, QColor(255, 255, 255, 8))

        painter.save()
        painter.setClipPath(path)
        if self._pix is not None and not self._pix.isNull():
            scaled = self._pix.scaled(
                self.size() - QSize(10, 10),
                Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation,
            )
            painter.drawPixmap(
                (self.width() - scaled.width()) // 2,
                (self.height() - scaled.height()) // 2,
                scaled,
            )
        else:
            painter.setPen(QColor(120, 130, 152))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "no snip")
        painter.restore()

        painter.setPen(QPen(QColor(255, 255, 255, 20), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


# --------------------------------------------------------------------------- #
#  Vector-painted icon buttons
# --------------------------------------------------------------------------- #

class PinButton(QPushButton):
    """Minimal monochrome pushpin toggle (vector painted, no emoji)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._pinned = True
        self._hovered = False
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Pinned — always on top (click to unpin)")

    def set_pinned(self, pinned: bool) -> None:
        if self._pinned != pinned:
            self._pinned = pinned
            self.setToolTip(
                "Pinned — always on top (click to unpin)" if pinned
                else "Unpinned — click to pin"
            )
            self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        # Subtle circular highlight when pinned or hovered
        if self._pinned or self._hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            if self._pinned:
                painter.setBrush(QColor(0xA8, 0xC7, 0xFA, 42))
            else:
                painter.setBrush(QColor(255, 255, 255, 18))
            painter.drawEllipse(QRectF(cx - 13, cy - 13, 26, 26))

        color = QColor(ACCENT) if self._pinned else QColor(TEXT_DIM)
        pen = QPen(color, 1.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        # Pushpin: head + stem + small base
        head_center = QPointF(cx, cy - 5)
        if self._pinned:
            painter.setBrush(color)
        else:
            painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawEllipse(head_center, 3.2, 3.2)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawLine(QPointF(cx, cy - 1.8), QPointF(cx, cy + 5.5))
        painter.drawLine(QPointF(cx - 3, cy + 5.5), QPointF(cx + 3, cy + 5.5))

        painter.end()


class CloseButton(QPushButton):
    """Minimal vector X button."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered = False
        self.setFixedSize(28, 28)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Close  (Esc)")

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        cx = self.width() / 2.0
        cy = self.height() / 2.0

        if self._hovered:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(255, 80, 110, 55))
            painter.drawEllipse(QRectF(cx - 13, cy - 13, 26, 26))
            color = QColor(0xFF, 0x6B, 0x8A)
        else:
            color = QColor(TEXT_DIM)

        pen = QPen(color, 1.8)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        painter.setPen(pen)
        d = 4.3
        painter.drawLine(QPointF(cx - d, cy - d), QPointF(cx + d, cy + d))
        painter.drawLine(QPointF(cx - d, cy + d), QPointF(cx + d, cy - d))

        painter.end()


class SendButton(QPushButton):
    """Soft white circular send button with ↑ arrow (Gemini style)."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._hovered = False
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip("Send  (Enter)")

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        enabled = self.isEnabled()
        cx = self.width() / 2.0
        cy = self.height() / 2.0

        # Circle background
        if not enabled:
            bg = QColor(255, 255, 255, 30)
        elif self._hovered:
            bg = QColor(0xFF, 0xFF, 0xFF)
        else:
            bg = QColor(0xE3, 0xE3, 0xE3)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(bg)
        painter.drawEllipse(QRectF(1, 1, self.width() - 2, self.height() - 2))

        # Arrow color
        if not enabled:
            arrow = QColor(0x6C, 0x74, 0x8A)
        else:
            arrow = QColor(0x13, 0x13, 0x14)

        pen = QPen(arrow, 2.0)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)

        # Up arrow
        painter.drawLine(QPointF(cx, cy + 6), QPointF(cx, cy - 5))
        painter.drawLine(QPointF(cx - 5, cy - 0.5), QPointF(cx, cy - 5.5))
        painter.drawLine(QPointF(cx + 5, cy - 0.5), QPointF(cx, cy - 5.5))

        painter.end()


# --------------------------------------------------------------------------- #
#  Pill input (Gemini-style)
# --------------------------------------------------------------------------- #

class PillInput(QFrame):
    submitted = pyqtSignal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("pillInput")
        self.setFixedHeight(46)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 5, 6, 5)
        layout.setSpacing(6)

        self.line = QLineEdit()
        self.line.setObjectName("pillLine")
        self.line.setPlaceholderText("Ask something about this snip…")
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
#  Gemini worker (with automatic retry + status updates)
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
                    n = attempt + 1
                    self.status.emit(f"Server busy, retrying ({n}/{self.MAX_RETRIES})…")
                    self._sleep_interruptible(self.RETRY_DELAY)
                    continue
                break
            except Exception as exc:
                if not self._stop:
                    self.err.emit(str(exc))
                return

        if not self._stop:
            msg = str(last_exc) if last_exc else "Request failed after retries."
            self.err.emit(f"Request failed after {self.MAX_RETRIES} retries.\n{msg}")

    def _call_api(self) -> str:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent"
        )
        payload = {
            "contents": self._contents,
            "generationConfig": {"temperature": 0.4, "maxOutputTokens": 900},
        }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-goog-api-key": self._key,
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "ignore")
            upper = body.upper()
            if (
                exc.code in (429, 503)
                or "UNAVAILABLE" in upper
                or "HIGH DEMAND" in upper
                or "TRY AGAIN" in upper
            ):
                raise _RetryableError(f"HTTP {exc.code}: server busy")
            raise RuntimeError(f"Gemini API error {exc.code}\n{body[:400]}")
        except urllib.error.URLError as exc:
            raise _RetryableError(f"Network error: {exc.reason}")
        except TimeoutError:
            raise _RetryableError("Request timed out")
        except Exception as exc:
            raise RuntimeError(f"Request failed: {exc}")

        text = self._extract(data)
        if not text:
            raise RuntimeError("Gemini returned an empty response.")
        return text

    @staticmethod
    def _extract(data: dict) -> str:
        try:
            candidates = data.get("candidates") or []
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts).strip()
        except Exception:
            return ""


# --------------------------------------------------------------------------- #
#  Stylesheets
# --------------------------------------------------------------------------- #

WINDOW_QSS = """
* { font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; }

QLabel#title { color: #E3E3E3; font-size: 13px; font-weight: 600; }
QLabel#dot   { color: #A8C7FA; font-size: 11px; }
QLabel#section { color: #C4C7C5; font-size: 12px; font-weight: 600; }
QLabel#hint  { color: #8B93A9; font-size: 11px; }

/* Answer pane — transparent, blends with window background */
QTextEdit {
    background: transparent;
    border: none;
    color: #E3E3E3;
    font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif;
    font-size: 13px;
    font-weight: 400;
    padding: 0;
    selection-background-color: #2A3550;
    selection-color: #FFFFFF;
}

/* Line edits (used by Settings dialog) */
QLineEdit {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 8px 13px;
    color: #E3E3E3;
    font-size: 12px;
    font-weight: 400;
    selection-background-color: #2A3550;
}
QLineEdit:focus {
    border: 1px solid #A8C7FA;
    background: #202124;
}

/* Pill line edit — embedded in PillInput, no border */
QLineEdit#pillLine {
    background: transparent;
    border: none;
    padding: 0 4px;
    color: #E3E3E3;
    font-size: 13px;
    font-weight: 400;
    selection-background-color: #2A3550;
    selection-color: #FFFFFF;
}
QLineEdit#pillLine:focus {
    border: none;
    background: transparent;
}

QComboBox {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 8px 13px;
    color: #E3E3E3;
    font-size: 12px;
}
QComboBox:focus, QComboBox:hover {
    border: 1px solid #A8C7FA;
    background: #202124;
}
QComboBox::drop-down { border: none; width: 26px; }
QComboBox QAbstractItemView {
    background: #1E1F20;
    color: #E3E3E3;
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 10px;
    padding: 4px;
    outline: 0;
    selection-background-color: rgba(168, 199, 250, 0.22);
    selection-color: #FFFFFF;
}

QCheckBox { color: #E3E3E3; font-size: 12px; spacing: 9px; }
QCheckBox::indicator {
    width: 16px; height: 16px;
    border-radius: 4px;
    border: 1px solid rgba(255, 255, 255, 0.22);
    background: rgba(255, 255, 255, 0.05);
}
QCheckBox::indicator:checked {
    background: #A8C7FA;
    border: 1px solid #A8C7FA;
}

QPushButton { border: none; }

/* Primary action (Settings Save) */
QPushButton#primary {
    color: #131314;
    font-size: 12px;
    font-weight: 600;
    padding: 8px 18px;
    border-radius: 10px;
    background: #A8C7FA;
}
QPushButton#primary:hover  { background: #B9D4FC; }
QPushButton#primary:pressed{ background: #8FB4E8; }
QPushButton#primary:disabled {
    background: rgba(255, 255, 255, 0.08);
    color: #6C748A;
}

/* Ghost button (Settings Cancel) */
QPushButton#ghost {
    color: #C4C7C5;
    font-size: 12px;
    padding: 8px 14px;
    border-radius: 10px;
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.10);
}
QPushButton#ghost:hover  { background: rgba(255, 255, 255, 0.06); color: #FFFFFF; }
QPushButton#ghost:pressed{ background: rgba(255, 255, 255, 0.03); }

/* Quick action chip — subtle Gemini pill */
QPushButton#chip {
    color: #C4C7C5;
    font-size: 11.5px;
    font-weight: 500;
    padding: 5px 13px;
    border-radius: 14px;
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.06);
}
QPushButton#chip:hover {
    background: #2A2B2D;
    color: #E3E3E3;
}
QPushButton#chip:pressed {
    background: #202124;
}
QPushButton#chip:disabled {
    color: #6C748A;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.04);
}

/* Subtle action bar buttons (Copy / Regenerate / New snip) */
QPushButton#actionBtn {
    color: #9AA0A6;
    font-size: 11.5px;
    font-weight: 500;
    padding: 5px 10px;
    border-radius: 8px;
    background: transparent;
    border: none;
}
QPushButton#actionBtn:hover {
    background: rgba(255, 255, 255, 0.05);
    color: #E3E3E3;
}
QPushButton#actionBtn:pressed {
    background: rgba(255, 255, 255, 0.03);
}
QPushButton#actionBtn:disabled {
    color: #5A6178;
}

/* Pill input container */
QFrame#pillInput {
    background: #1E1F20;
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 23px;
}
QFrame#pillInput[focused="true"] {
    background: #202124;
    border: 1px solid rgba(168, 199, 250, 0.55);
}

QScrollBar:vertical {
    background: transparent; width: 8px; margin: 2px 0 2px 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.14);
    border-radius: 4px; min-height: 26px;
}
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.24); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""

# Applied to the QTextDocument inside the answer pane.
MD_STYLESHEET = """
body { color: #E3E3E3; font-size: 13px; font-weight: 400; }

p  { color: #E3E3E3; font-size: 13px; font-weight: 400;
     margin-top: 6px; margin-bottom: 6px; line-height: 150%; }

h1 { color: #F2F2F2; font-size: 18px; font-weight: 600;
     margin-top: 14px; margin-bottom: 6px; }
h2 { color: #F2F2F2; font-size: 15px; font-weight: 600;
     margin-top: 12px; margin-bottom: 5px; }
h3 { color: #E3E3E3; font-size: 13.5px; font-weight: 600;
     margin-top: 10px; margin-bottom: 4px; }

ul, ol { margin-left: 18px; color: #E3E3E3; }
li { color: #E3E3E3; font-size: 13px; font-weight: 400;
     margin-top: 3px; margin-bottom: 3px; line-height: 150%; }

strong, b { color: #F2F2F2; font-weight: 600; }
em, i { color: #C4C7C5; }

code {
    color: #A8C7FA;
    background-color: #1E1F20;
    font-family: 'Consolas', 'Cascadia Code', 'Courier New', monospace;
    font-size: 12px;
}

pre {
    color: #E3E3E3;
    background-color: #0D0F12;
    font-family: 'Consolas', 'Cascadia Code', 'Courier New', monospace;
    font-size: 12px;
    margin-top: 10px;
    margin-bottom: 10px;
    padding: 12px;
    border: 1px solid #1E1F20;
    border-radius: 8px;
}
pre code { background-color: transparent; color: #E3E3E3; }

blockquote {
    color: #C4C7C5;
    border-left: 3px solid #A8C7FA;
    margin-left: 0px;
    padding-left: 12px;
    margin-top: 6px;
    margin-bottom: 6px;
}

a { color: #A8C7FA; text-decoration: none; }
hr { color: rgba(255, 255, 255, 0.10); }
"""


# --------------------------------------------------------------------------- #
#  Floating result window (v3.0 — Gemini dark redesign)
# --------------------------------------------------------------------------- #

class ResultWindow(QWidget):
    re_snip = pyqtSignal()

    DEFAULT_SIZE = QSize(840, 340)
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
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)

        self.setMinimumSize(700, 300)
        self.resize(self.DEFAULT_SIZE)
        self.setStyleSheet(WINDOW_QSS)

        # Runtime state
        self._pixmap: QPixmap | None = None
        self._worker: GeminiWorker | None = None
        self._drag_offset: QPoint | None = None
        self._anim_group: QParallelAnimationGroup | None = None
        self._spin_index = 0
        self._status_text = "Thinking"
        self._pinned = True

        # In-session follow-up context (memory only; never written to disk)
        self._history: list = []
        self._history_before_last: list = []
        self._last_turn: dict | None = None
        self._pending_user_turn: dict | None = None

        self._spin_timer = QTimer(self)
        self._spin_timer.timeout.connect(self._spin_tick)

        self._build_ui()
        self._install_shortcuts()

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(16, 16)
        self._grip.setStyleSheet("background: transparent;")
        self._grip.raise_()

        self._update_pin_button()

    # -- UI construction --------------------------------------------------- #

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 16, 14)
        root.setSpacing(10)

        # --- Header (title + pin + close) ---
        header = QHBoxLayout()
        header.setSpacing(6)
        dot = QLabel("●")
        dot.setObjectName("dot")
        title = QLabel("Snip AI")
        title.setObjectName("title")
        header.addWidget(dot)
        header.addWidget(title)
        header.addStretch(1)

        self.btn_pin = PinButton()
        self.btn_pin.clicked.connect(self._toggle_pin)
        header.addWidget(self.btn_pin)

        self.btn_close = CloseButton()
        self.btn_close.pressed.connect(self.hide)
        self.btn_close.clicked.connect(self.hide)
        header.addWidget(self.btn_close)

        root.addLayout(header)

        # --- Body (left sidebar + right column) ---
        body = QHBoxLayout()
        body.setSpacing(14)

        # ----- Left column: tight sidebar (thumbnail + copy image) -----
        left_container = QWidget()
        left_container.setFixedWidth(170)
        left_layout = QVBoxLayout(left_container)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        self.thumb = Thumbnail()
        left_layout.addWidget(self.thumb)

        self.btn_copy_img = QPushButton("Copy image")
        self.btn_copy_img.setObjectName("actionBtn")
        self.btn_copy_img.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_img.setToolTip("Copy snip to clipboard")
        self.btn_copy_img.clicked.connect(self._copy_image)
        left_layout.addWidget(self.btn_copy_img)

        left_layout.addStretch(1)

        # Top-align the sidebar so no dead-space is left in the middle
        body.addWidget(left_container, 0, Qt.AlignmentFlag.AlignTop)

        # ----- Right column: answer + actions + chips + pill -----
        right = QVBoxLayout()
        right.setSpacing(8)
        right.setContentsMargins(0, 0, 0, 0)

        # Answer pane — transparent, blends into window
        self.answer = QTextEdit()
        self.answer.setReadOnly(True)
        self.answer.setFrameShape(QFrame.Shape.NoFrame)
        self.answer.setPlaceholderText("Drag a region, then let the AI describe it.")
        self.answer.document().setDocumentMargin(4)
        self.answer.viewport().setAutoFillBackground(False)
        self.answer.document().setDefaultStyleSheet(MD_STYLESHEET)
        right.addWidget(self.answer, 1)

        # Action bar (Copy / Regenerate / New snip)
        action_bar = QHBoxLayout()
        action_bar.setSpacing(2)
        action_bar.setContentsMargins(0, 0, 0, 0)

        self.btn_copy_text = QPushButton("Copy")
        self.btn_copy_text.setObjectName("actionBtn")
        self.btn_copy_text.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_text.setToolTip("Copy answer text")
        self.btn_copy_text.clicked.connect(self._copy_answer)
        action_bar.addWidget(self.btn_copy_text)

        self.btn_regen = QPushButton("↻  Regenerate")
        self.btn_regen.setObjectName("actionBtn")
        self.btn_regen.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_regen.setToolTip("Re-run the last prompt")
        self.btn_regen.clicked.connect(self._regenerate)
        action_bar.addWidget(self.btn_regen)

        self.btn_new = QPushButton("✂  New snip")
        self.btn_new.setObjectName("actionBtn")
        self.btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new.setToolTip("Start a new snip  (Ctrl+R)")
        self.btn_new.clicked.connect(self._request_new_snip)
        action_bar.addWidget(self.btn_new)

        action_bar.addStretch(1)
        right.addLayout(action_bar)

        # Chips row — slim, sits right above the input pill
        chips_row = QHBoxLayout()
        chips_row.setSpacing(6)
        chips_row.setContentsMargins(0, 0, 0, 0)
        self._chips: list[QPushButton] = []
        for label, prompt in CHIP_PROMPTS:
            btn = QPushButton(label)
            btn.setObjectName("chip")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            btn.clicked.connect(
                lambda _checked=False, p=prompt: self._run_chip(p)
            )
            chips_row.addWidget(btn)
            self._chips.append(btn)
        chips_row.addStretch(1)
        right.addLayout(chips_row)

        # Pill input
        self.pill_input = PillInput()
        self.pill_input.submitted.connect(self._on_pill_submit)
        right.addWidget(self.pill_input)

        body.addLayout(right, 1)
        root.addLayout(body, 1)

    def _install_shortcuts(self) -> None:
        sc_new = QShortcut(QKeySequence("Ctrl+R"), self)
        sc_new.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_new.activated.connect(self._request_new_snip)

        sc_esc = QShortcut(QKeySequence("Esc"), self)
        sc_esc.setContext(Qt.ShortcutContext.WindowShortcut)
        sc_esc.activated.connect(self.hide)

    # -- painting: matte obsidian, subtle 1px border ----------------------- #

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)

        # Matte obsidian background, gently lit from top-left
        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(BG_TOP))
        bg.setColorAt(1.0, QColor(BG_BOTTOM))
        painter.fillPath(path, QBrush(bg))

        # Subtle 1px white border (no neon)
        painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._grip.move(self.width() - 20, self.height() - 20)
        self._grip.raise_()

    # -- mouse dragging ---------------------------------------------------- #

    def mousePressEvent(self, event) -> None:
        if not self.isActiveWindow():
            self.raise_()
            self.activateWindow()
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.position().y() <= self.HEADER_HEIGHT
        ):
            self._drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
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

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.hide()
        else:
            super().keyPressEvent(event)

    # -- public API -------------------------------------------------------- #

    def show_snip(self, pixmap: QPixmap, snip_rect: QRect | None = None) -> None:
        # New snip → fresh in-session context
        self._history = []
        self._history_before_last = []
        self._last_turn = None
        self._pending_user_turn = None

        self._pixmap = pixmap
        self.thumb.set_pixmap(pixmap)
        self.answer.clear()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)
        self.pill_input.line.clear()

        self._position_near_snip(snip_rect)
        self._fade_in()
        self._ask(DEFAULT_PROMPT, include_image=True, reset_history=False)

    # -- smart positioning ------------------------------------------------- #

    def _position_near_snip(self, snip_rect: QRect | None) -> None:
        if snip_rect is None or snip_rect.isEmpty():
            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            if screen is None:
                return
            avail = screen.availableGeometry()
            w = min(self.width(), max(700, avail.width() - 60))
            h = min(self.height(), max(300, avail.height() - 60))
            self.resize(w, h)
            x = avail.x() + (avail.width() - w) // 2
            y = avail.y() + (avail.height() - h) // 2
            self.move(x, y)
            return

        center = snip_rect.center()
        screen = QApplication.screenAt(center) or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()

        w = min(self.width(), max(700, avail.width() - 40))
        h = min(self.height(), max(300, avail.height() - 40))
        self.resize(w, h)

        gap = 14
        x = snip_rect.x()
        y = snip_rect.bottom() + gap

        if y + h > avail.bottom() + 1:
            y = snip_rect.top() - h - gap
        if y < avail.top():
            y = avail.top() + (avail.height() - h) // 2

        if x + w > avail.right() + 1:
            x = avail.right() - w + 1
        if x < avail.left():
            x = avail.left()
        if y + h > avail.bottom() + 1:
            y = avail.bottom() - h + 1
        if y < avail.top():
            y = avail.top()

        self.move(x, y)

    # -- animation --------------------------------------------------------- #

    def _fade_in(self) -> None:
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()
        self.setFocus(Qt.FocusReason.ActiveWindowFocusReason)

        target = self.pos()

        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(180)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(220)
        slide.setStartValue(target + QPoint(0, 14))
        slide.setEndValue(target)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.start()
        self._anim_group = group

        QTimer.singleShot(80, self._reassert_activation)

    def _reassert_activation(self) -> None:
        if not self.isVisible():
            return
        if not self.isActiveWindow():
            self.raise_()
            self.activateWindow()

    # -- pin toggle -------------------------------------------------------- #

    def _toggle_pin(self) -> None:
        self._pinned = not self._pinned
        geometry = self.geometry()
        was_visible = self.isVisible()
        if was_visible:
            self.hide()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self._pinned)
        if was_visible:
            self.setGeometry(geometry)
            self.show()
            if self._pinned:
                self.raise_()
                self.activateWindow()
        self._update_pin_button()

    def _update_pin_button(self) -> None:
        self.btn_pin.set_pinned(self._pinned)

    # -- AI flow ----------------------------------------------------------- #

    def _run_chip(self, prompt: str) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._ask(prompt, include_image=True, reset_history=True)

    def _on_pill_submit(self, question: str) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        if self._worker is not None and self._worker.isRunning():
            return
        include_image = len(self._history) == 0
        self._ask(question, include_image=include_image, reset_history=False)

    def _regenerate(self) -> None:
        if not self._last_turn:
            return
        if self._worker is not None and self._worker.isRunning():
            return
        self._history = list(self._history_before_last)
        self._ask(
            self._last_turn["prompt"],
            include_image=self._last_turn["include_image"],
            reset_history=False,
        )

    def _ask(self, prompt: str, include_image: bool = True,
             reset_history: bool = False) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        if self._pixmap is None or self._pixmap.isNull():
            return

        key = get_api_key()
        if not key:
            key = self._prompt_for_key()
            if not key:
                self.answer.setHtml(self._html_notice(
                    "No Gemini API key found.",
                    "Open <b>Settings</b> from the tray menu, or set the "
                    "<b>GEMINI_API_KEY</b> environment variable.",
                ))
                return

        if reset_history:
            self._history = []

        self._history_before_last = list(self._history)
        self._last_turn = {"prompt": prompt, "include_image": include_image}

        user_parts = []
        if include_image:
            b64 = pixmap_to_png_b64(self._pixmap)
            user_parts.append({"inline_data": {"mime_type": "image/png", "data": b64}})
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

    def _prompt_for_key(self) -> str:
        key, accepted = QInputDialog.getText(
            self,
            "Gemini API key",
            "Paste your Google Gemini API key:",
            QLineEdit.EchoMode.Password,
        )
        key = key.strip()
        if accepted and key:
            cfg = load_config()
            cfg["api_key"] = key
            save_config(cfg)
            return key
        return ""

    def _set_chips_enabled(self, enabled: bool) -> None:
        for btn in self._chips:
            btn.setEnabled(enabled)

    # -- spinner + status -------------------------------------------------- #

    def _start_spinner(self, text: str = "Thinking") -> None:
        self._status_text = text
        self._spin_index = 0
        self._spin_timer.start(360)
        self._spin_tick()

    def _spin_tick(self) -> None:
        base = self._status_text or "Thinking"
        if base.endswith("…"):
            self.answer.setPlaceholderText(base)
        else:
            self.answer.setPlaceholderText(base + "." * (self._spin_index % 4))
        self._spin_index += 1

    def _stop_spinner(self) -> None:
        self._spin_timer.stop()
        self._status_text = "Thinking"
        self.answer.setPlaceholderText("")

    def _on_status(self, message: str) -> None:
        self._status_text = message
        self._spin_index = 0
        self._spin_tick()

    # -- answers ----------------------------------------------------------- #

    def _on_answer(self, text: str) -> None:
        self._stop_spinner()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)
        self.answer.setMarkdown(text)

        if self._pending_user_turn is not None:
            self._history.append(self._pending_user_turn)
            self._history.append({"role": "model", "parts": [{"text": text}]})
            self._pending_user_turn = None

    def _on_error(self, message: str) -> None:
        self._stop_spinner()
        self._set_chips_enabled(True)
        self.pill_input.set_enabled(True)
        self.answer.setHtml(self._html_notice("Request failed", message))

    @staticmethod
    def _html_notice(title: str, body: str) -> str:
        body_html = body.replace("\n", "<br>")
        return (
            "<div style='color:#FF6B8A; font-weight:600; font-size:13px;'>"
            f"{title}</div>"
            "<div style='color:#9AA0A6; font-size:12px; margin-top:8px;'>"
            f"{body_html}</div>"
        )

    # -- clipboard / actions ----------------------------------------------- #

    def _copy_image(self) -> None:
        if self._pixmap is not None and not self._pixmap.isNull():
            QApplication.clipboard().setPixmap(self._pixmap)
            self._flash_button(self.btn_copy_img, "Copied ✓")

    def _copy_answer(self) -> None:
        text = self.answer.toPlainText().strip()
        if text:
            QApplication.clipboard().setText(text)
            self._flash_button(self.btn_copy_text, "Copied ✓")

    def _flash_button(self, button: QPushButton, text: str) -> None:
        original = button.text()
        button.setText(text)
        QTimer.singleShot(1100, lambda: button.setText(original))

    def _request_new_snip(self) -> None:
        self.hide()
        self.re_snip.emit()

    def shutdown(self) -> None:
        self._spin_timer.stop()
        if self._worker is not None and self._worker.isRunning():
            self._worker.request_stop()
            self._worker.wait(1200)
        self._history = []
        self._history_before_last = []
        self._last_turn = None
        self._pending_user_turn = None


# --------------------------------------------------------------------------- #
#  Settings dialog (dark, matte, 1px border)
# --------------------------------------------------------------------------- #

class SettingsDialog(QDialog):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setModal(True)
        self.setFixedSize(520, 440)
        self.setStyleSheet(WINDOW_QSS)
        self._drag_offset: QPoint | None = None

        self._build_ui()
        self._load_current()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 18, 24, 20)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(8)
        dot = QLabel("●")
        dot.setObjectName("dot")
        title = QLabel("SnipAI Settings")
        title.setObjectName("title")
        header.addWidget(dot)
        header.addWidget(title)
        header.addStretch(1)

        btn_close = CloseButton()
        btn_close.clicked.connect(self.reject)
        header.addWidget(btn_close)
        root.addLayout(header)

        root.addWidget(self._section_label("Gemini API Key"))
        key_row = QHBoxLayout()
        key_row.setSpacing(8)
        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("Paste your Google Gemini API key")
        key_row.addWidget(self.key_input, 1)

        self.key_toggle = QPushButton("👁")
        self.key_toggle.setCheckable(True)
        self.key_toggle.setFixedSize(32, 32)
        self.key_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.key_toggle.setToolTip("Show / hide key")
        self.key_toggle.setStyleSheet(
            "QPushButton { color: #C4C7C5; background: #1E1F20; "
            "border: 1px solid rgba(255,255,255,0.08); border-radius: 8px; }"
            "QPushButton:hover { background: #2A2B2D; }"
        )
        self.key_toggle.toggled.connect(self._toggle_key_visibility)
        key_row.addWidget(self.key_toggle)
        root.addLayout(key_row)

        root.addWidget(self._section_label("Gemini Model"))
        self.model_combo = QComboBox()
        self.model_combo.setEditable(True)
        self.model_combo.addItems(MODEL_PRESETS)
        root.addWidget(self.model_combo)

        root.addWidget(self._section_label("Startup"))
        self.startup_check = QCheckBox(
            "Launch SnipAI at Windows startup (creates a Start Menu shortcut)"
        )
        root.addWidget(self.startup_check)

        hint = QLabel("Settings are saved to  ~/.snipai/config.json")
        hint.setObjectName("hint")
        root.addWidget(hint)

        root.addStretch(1)

        footer = QHBoxLayout()
        footer.setSpacing(9)
        footer.addStretch(1)

        btn_cancel = QPushButton("Cancel")
        btn_cancel.setObjectName("ghost")
        btn_cancel.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_cancel.clicked.connect(self.reject)
        footer.addWidget(btn_cancel)

        btn_save = QPushButton("Save")
        btn_save.setObjectName("primary")
        btn_save.setCursor(Qt.CursorShape.PointingHandCursor)
        btn_save.setDefault(True)
        btn_save.clicked.connect(self._save)
        footer.addWidget(btn_save)

        root.addLayout(footer)

    @staticmethod
    def _section_label(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setObjectName("section")
        return lbl

    def _load_current(self) -> None:
        cfg = load_config()
        key = cfg.get("api_key", "").strip() or os.environ.get("GEMINI_API_KEY", "")
        self.key_input.setText(key)

        model = cfg.get("model", "").strip() or os.environ.get("GEMINI_MODEL", "") or DEFAULT_MODEL
        self.model_combo.setCurrentText(model)

        self.startup_check.setChecked(is_launch_at_startup())

    def _toggle_key_visibility(self, visible: bool) -> None:
        self.key_input.setEchoMode(
            QLineEdit.EchoMode.Normal if visible else QLineEdit.EchoMode.Password
        )

    def _save(self) -> None:
        cfg = load_config()
        key = self.key_input.text().strip()
        model = self.model_combo.currentText().strip() or DEFAULT_MODEL

        if key:
            cfg["api_key"] = key
        else:
            cfg.pop("api_key", None)

        cfg["model"] = model
        save_config(cfg)

        desired = self.startup_check.isChecked()
        ok = set_launch_at_startup(desired)
        if not ok:
            QMessageBox.warning(
                self, "SnipAI",
                "Could not update the Windows startup shortcut.\n"
                "Try running the app once as administrator, or set it manually.",
            )
            return

        self.accept()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, 14, 14)

        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(BG_TOP))
        bg.setColorAt(1.0, QColor(BG_BOTTOM))
        painter.fillPath(path, QBrush(bg))

        painter.setPen(QPen(QColor(255, 255, 255, 26), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= 54:
            self._drag_offset = (
                event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            )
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

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.reject()
        else:
            super().keyPressEvent(event)


# --------------------------------------------------------------------------- #
#  App icon + controller
# --------------------------------------------------------------------------- #

def make_app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    path = QPainterPath()
    path.addRoundedRect(QRectF(6, 6, 52, 52), 14, 14)
    painter.fillPath(path, QColor(ACCENT))

    pen = QPen(QColor(BG_BOTTOM), 4)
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
        act_snip = QAction("Snip now  (Double Shift)", menu)
        act_snip.triggered.connect(self.start_snip)
        menu.addAction(act_snip)

        act_show = QAction("Show last result", menu)
        act_show.triggered.connect(self._show_result)
        menu.addAction(act_show)

        menu.addSeparator()

        act_settings = QAction("Settings…", menu)
        act_settings.triggered.connect(self._open_settings)
        menu.addAction(act_settings)

        menu.addSeparator()

        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._on_tray_activated)
        self.tray.show()
        self.app.setWindowIcon(icon)

    def _on_tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.start_snip()

    def _show_result(self) -> None:
        if self.result.isVisible():
            self.result.raise_()
            self.result.activateWindow()
            self.result.setFocus(Qt.FocusReason.ActiveWindowFocusReason)
        elif self.result._pixmap is not None:
            self.result.show()
            self.result.raise_()
            self.result.activateWindow()
        else:
            QMessageBox.information(
                None, "SnipAI", "No snip yet. Press Shift twice to snip."
            )

    def _open_settings(self) -> None:
        dialog = SettingsDialog(self.result if self.result.isVisible() else None)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            if self.tray is not None:
                self.tray.setToolTip(
                    f"SnipAI — Double-Shift to snip\nModel: {get_model()}"
                )
                self.tray.showMessage(
                    "SnipAI", "Settings saved.",
                    QSystemTrayIcon.MessageIcon.Information, 2000,
                )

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
        QTimer.singleShot(130, self.overlay.begin)

    def _on_snip(self, pixmap: QPixmap, rect: QRect) -> None:
        if pixmap.isNull():
            return
        QApplication.clipboard().setPixmap(pixmap)
        self.result.show_snip(pixmap, rect)

    def quit(self) -> None:
        self.listener.stop()
        self.listener.wait(800)
        self.result.shutdown()
        self.overlay.hide()
        self.result.hide()
        if self.tray is not None:
            self.tray.hide()
        self.app.quit()


# --------------------------------------------------------------------------- #
#  Entry point
# --------------------------------------------------------------------------- #

def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("SnipAI")
    app.setApplicationDisplayName("SnipAI")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")

    try:
        LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    lock_file = QLockFile(str(LOCK_PATH))
    if not lock_file.tryLock(100):
        print("[SnipAI] Another instance is already running — exiting.")
        return 0
    app._snipai_lock = lock_file

    controller = SnipAIApp(app)
    app.aboutToQuit.connect(controller.listener.stop)

    print("[SnipAI] running — press Shift twice to snip, or double-click the tray icon.")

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