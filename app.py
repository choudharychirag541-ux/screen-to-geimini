#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SnipAI — Single-file desktop Screen-Snip AI assistant.

Requirements
------------
    pip install PyQt6 pynput

Run
---
    python snipai.py

Trigger
-------
    Double-tap SHIFT  (works globally, even when the app is not focused).

Optional env vars
-----------------
    GEMINI_API_KEY   your Google Gemini API key
    GEMINI_MODEL     default: gemini-2.5-flash
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from PyQt6.QtCore import (
    QByteArray, QBuffer, QEasingCurve, QIODevice, QObject, QParallelAnimationGroup,
    QPoint, QPointF, QPropertyAnimation, QRect, QRectF, QSize, QThread, QTimer,
    Qt, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QCursor, QFont, QFontMetrics,
    QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
)
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMenu,
    QPushButton, QSizeGrip, QSystemTrayIcon, QTextEdit, QVBoxLayout, QWidget,
)

# --------------------------------------------------------------------------- #
#  Configuration
# --------------------------------------------------------------------------- #

CONFIG_PATH = Path.home() / ".snipai" / "config.json"
DEFAULT_MODEL = "gemini-3.5-flash-lite"
DEFAULT_PROMPT = (
    "You are a concise visual assistant. Look at this screenshot and:\n"
    "1. In one short sentence, say what it shows.\n"
    "2. List up to five key details, values or pieces of text worth noting.\n"
    "Be brief — no preamble, no markdown headers."
)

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
    return os.environ.get("GEMINI_API_KEY") or load_config().get("api_key", "")


def get_model() -> str:
    return os.environ.get("GEMINI_MODEL") or load_config().get("model", DEFAULT_MODEL)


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
            print("[SnipAI] Use tray double-click to snip instead.")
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
#  Snip overlay
# --------------------------------------------------------------------------- #

class SnipOverlay(QWidget):
    snip_completed = pyqtSignal(QPixmap)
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
        self.releaseKeyboard()
        super().hideEvent(event)

    def _tick(self) -> None:
        self._angle = (self._angle + 1.8) % 360.0
        self.update()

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
        self._anim.stop()
        pix = self._crop(rect)
        self._bg = None
        self.hide()
        self.snip_completed.emit(pix)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancel()
        else:
            super().keyPressEvent(event)

    def cancel(self) -> None:
        self._anim.stop()
        self._dragging = False
        self._bg = None
        self.hide()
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
        self.setFixedSize(184, 140)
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
        path.addRoundedRect(rect, 13, 13)

        painter.fillPath(path, QColor(255, 255, 255, 10))

        painter.save()
        painter.setClipPath(path)
        if self._pix is not None and not self._pix.isNull():
            scaled = self._pix.scaled(
                self.size() - QSize(12, 12),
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

        painter.setPen(QPen(QColor(255, 255, 255, 28), 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()


# --------------------------------------------------------------------------- #
#  Gemini worker
# --------------------------------------------------------------------------- #

class GeminiWorker(QThread):
    ok = pyqtSignal(str)
    err = pyqtSignal(str)

    def __init__(self, api_key: str, model: str, prompt: str, image_b64: str) -> None:
        super().__init__()
        self._key = api_key
        self._model = model
        self._prompt = prompt
        self._b64 = image_b64

    def run(self) -> None:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self._model}:generateContent"
        )
        payload = {
            "contents": [{
                "role": "user",
                "parts": [
                    {"text": self._prompt},
                    {"inline_data": {"mime_type": "image/png", "data": self._b64}},
                ],
            }],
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
            with urllib.request.urlopen(request, timeout=90) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "ignore")[:400]
            self.err.emit(f"Gemini API error {exc.code}\n{detail}")
            return
        except Exception as exc:
            self.err.emit(f"Network error: {exc}")
            return

        text = self._extract(data)
        if text:
            self.ok.emit(text)
        else:
            self.err.emit("Gemini returned an empty response.")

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
#  Floating result window
# --------------------------------------------------------------------------- #

WINDOW_QSS = """
* { font-family: "Segoe UI", "Inter", "Helvetica Neue", Arial, sans-serif; }

QLabel#title { color: #E7EAF3; font-size: 13px; font-weight: 700; }
QLabel#dot   { color: #00E5FF; font-size: 14px; }

QTextEdit {
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 14px;
    color: #E7EAF3;
    font-size: 13px;
    selection-background-color: #2A3550;
    selection-color: #FFFFFF;
}

QLineEdit {
    background: rgba(255, 255, 255, 0.055);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 11px;
    padding: 8px 13px;
    color: #E7EAF3;
    font-size: 12px;
    selection-background-color: #2A3550;
}
QLineEdit:focus {
    border: 1px solid rgba(0, 229, 255, 0.55);
    background: rgba(255, 255, 255, 0.075);
}

QPushButton { border: none; }

QPushButton#primary {
    color: #06080D;
    font-size: 12px;
    font-weight: 700;
    padding: 8px 18px;
    border-radius: 11px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #00E5FF, stop:1 #7C5CFF);
}
QPushButton#primary:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #4DF0FF, stop:1 #9B80FF);
}
QPushButton#primary:pressed {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                                stop:0 #00B8CC, stop:1 #6046D6);
}
QPushButton#primary:disabled {
    background: rgba(255, 255, 255, 0.08);
    color: #6C748A;
}

QPushButton#ghost {
    color: #C9CEE0;
    font-size: 12px;
    padding: 8px 14px;
    border-radius: 11px;
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.08);
}
QPushButton#ghost:hover  { background: rgba(255, 255, 255, 0.12); color: #FFFFFF; }
QPushButton#ghost:pressed{ background: rgba(255, 255, 255, 0.04); }

QPushButton#close {
    color: #9AA3B8;
    font-size: 13px;
    font-weight: 700;
    background: transparent;
    border-radius: 9px;
    padding: 0px;
    min-width: 26px; max-width: 26px;
    min-height: 26px; max-height: 26px;
}
QPushButton#close:hover { background: rgba(255, 80, 110, 0.22); color: #FF6B8A; }

QScrollBar:vertical {
    background: transparent; width: 8px; margin: 2px 0 2px 0;
}
QScrollBar::handle:vertical {
    background: rgba(255, 255, 255, 0.16);
    border-radius: 4px; min-height: 26px;
}
QScrollBar::handle:vertical:hover { background: rgba(255, 255, 255, 0.28); }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
"""


class ResultWindow(QWidget):
    re_snip = pyqtSignal()

    DEFAULT_SIZE = QSize(900, 336)
    HEADER_HEIGHT = 46

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setMinimumSize(680, 280)
        self.resize(self.DEFAULT_SIZE)
        self.setStyleSheet(WINDOW_QSS)

        self._pixmap: QPixmap | None = None
        self._worker: GeminiWorker | None = None
        self._drag_offset: QPoint | None = None
        self._anim_group: QParallelAnimationGroup | None = None
        self._spin_index = 0
        self._spin_timer = QTimer(self)
        self._spin_timer.timeout.connect(self._spin_tick)

        self._build_ui()

        self._grip = QSizeGrip(self)
        self._grip.setFixedSize(16, 16)
        self._grip.setStyleSheet("background: transparent;")
        self._grip.raise_()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 14, 20, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(8)
        dot = QLabel("●")
        dot.setObjectName("dot")
        title = QLabel("Snip AI")
        title.setObjectName("title")
        header.addWidget(dot)
        header.addWidget(title)
        header.addStretch(1)

        self.btn_close = QPushButton("✕")
        self.btn_close.setObjectName("close")
        self.btn_close.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_close.setToolTip("Close  (Esc)")
        self.btn_close.clicked.connect(self.hide)
        header.addWidget(self.btn_close)
        root.addLayout(header)

        body = QHBoxLayout()
        body.setSpacing(16)

        left = QVBoxLayout()
        left.setSpacing(9)
        self.thumb = Thumbnail()
        left.addWidget(self.thumb)

        self.btn_copy_img = QPushButton("Copy image")
        self.btn_copy_img.setObjectName("ghost")
        self.btn_copy_img.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_img.setFixedHeight(30)
        self.btn_copy_img.clicked.connect(self._copy_image)
        left.addWidget(self.btn_copy_img)
        left.addStretch(1)
        body.addLayout(left)

        self.answer = QTextEdit()
        self.answer.setReadOnly(True)
        self.answer.setFrameShape(QFrame.Shape.NoFrame)
        self.answer.setPlaceholderText("Drag a region, then let the AI describe it.")
        self.answer.document().setDocumentMargin(12)
        self.answer.viewport().setAutoFillBackground(False)
        body.addWidget(self.answer, 1)

        root.addLayout(body, 1)

        footer = QHBoxLayout()
        footer.setSpacing(9)
        self.input = QLineEdit()
        self.input.setPlaceholderText("Ask something about this snip…")
        self.input.returnPressed.connect(self._ask_from_input)
        footer.addWidget(self.input, 1)

        self.btn_ask = QPushButton("Ask")
        self.btn_ask.setObjectName("primary")
        self.btn_ask.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_ask.clicked.connect(self._ask_from_input)
        footer.addWidget(self.btn_ask)

        self.btn_copy_text = QPushButton("Copy answer")
        self.btn_copy_text.setObjectName("ghost")
        self.btn_copy_text.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_copy_text.clicked.connect(self._copy_answer)
        footer.addWidget(self.btn_copy_text)

        self.btn_new = QPushButton("New snip")
        self.btn_new.setObjectName("ghost")
        self.btn_new.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_new.clicked.connect(self._request_new_snip)
        footer.addWidget(self.btn_new)
        root.addLayout(footer)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.6, 0.6, -0.6, -0.6)
        path = QPainterPath()
        path.addRoundedRect(rect, 20, 20)

        bg = QLinearGradient(rect.topLeft(), rect.bottomRight())
        bg.setColorAt(0.0, QColor(23, 25, 34, 248))
        bg.setColorAt(0.55, QColor(18, 19, 27, 248))
        bg.setColorAt(1.0, QColor(14, 15, 22, 248))
        painter.fillPath(path, QBrush(bg))

        sheen = QLinearGradient(rect.topLeft(), QPointF(rect.left(), rect.top() + 90))
        sheen.setColorAt(0.0, QColor(255, 255, 255, 16))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, QBrush(sheen))

        border = QLinearGradient(rect.topLeft(), rect.bottomRight())
        border.setColorAt(0.0, QColor(0, 229, 255, 175))
        border.setColorAt(0.45, QColor(124, 92, 255, 120))
        border.setColorAt(1.0, QColor(255, 61, 154, 150))

        painter.setPen(QPen(QBrush(border), 1.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
        painter.end()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._grip.move(self.width() - 20, self.height() - 20)
        self._grip.raise_()

    def mousePressEvent(self, event) -> None:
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

    def show_snip(self, pixmap: QPixmap) -> None:
        self._pixmap = pixmap
        self.thumb.set_pixmap(pixmap)
        self.answer.clear()
        self.input.clear()
        self.btn_ask.setEnabled(True)

        self._position_on_cursor_screen()
        self._fade_in()
        self._ask(DEFAULT_PROMPT)

    def _position_on_cursor_screen(self) -> None:
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        w = min(self.width(), max(680, area.width() - 60))
        h = min(self.height(), max(280, area.height() - 60))
        self.resize(w, h)
        x = area.x() + (area.width() - w) // 2
        y = area.y() + (area.height() - h) // 2
        self.move(x, y)

    def _fade_in(self) -> None:
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self.activateWindow()

        target = self.pos()
        fade = QPropertyAnimation(self, b"windowOpacity", self)
        fade.setDuration(180)
        fade.setStartValue(0.0)
        fade.setEndValue(1.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(220)
        slide.setStartValue(target + QPoint(0, 18))
        slide.setEndValue(target)
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)

        group = QParallelAnimationGroup(self)
        group.addAnimation(fade)
        group.addAnimation(slide)
        group.start()
        self._anim_group = group

    def _ask_from_input(self) -> None:
        question = self.input.text().strip() or DEFAULT_PROMPT
        self.input.clear()
        self._ask(question)

    def _ask(self, prompt: str) -> None:
        if self._pixmap is None or self._pixmap.isNull():
            return
        if self._worker is not None and self._worker.isRunning():
            return

        key = get_api_key()
        if not key:
            key = self._prompt_for_key()
            if not key:
                self.answer.setHtml(self._html_notice(
                    "No Gemini API key found.",
                    "Set the <b>GEMINI_API_KEY</b> environment variable, or press "
                    "<b>Ask</b> again to enter one — it is stored in "
                    "<code>~/.snipai/config.json</code>."
                ))
                return

        self._start_spinner()
        self.btn_ask.setEnabled(False)

        b64 = pixmap_to_png_b64(self._pixmap)
        self._worker = GeminiWorker(key, get_model(), prompt, b64)
        self._worker.ok.connect(self._on_answer)
        self._worker.err.connect(self._on_error)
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

    def _start_spinner(self) -> None:
        self.answer.clear()
        self._spin_index = 0
        self._spin_timer.start(360)
        self._spin_tick()

    def _spin_tick(self) -> None:
        self.answer.setPlaceholderText("Thinking" + "." * (self._spin_index % 4))
        self._spin_index += 1

    def _stop_spinner(self) -> None:
        self._spin_timer.stop()
        self.answer.setPlaceholderText("")

    def _on_answer(self, text: str) -> None:
        self._stop_spinner()
        self.btn_ask.setEnabled(True)
        self.answer.setPlainText(text)

    def _on_error(self, message: str) -> None:
        self._stop_spinner()
        self.btn_ask.setEnabled(True)
        self.answer.setHtml(self._html_notice("Request failed", message))

    @staticmethod
    def _html_notice(title: str, body: str) -> str:
        return (
            "<div style='color:#FF6B8A; font-weight:700; font-size:13px;'>"
            f"{title}</div>"
            "<div style='color:#A9B1C6; font-size:12px; margin-top:8px;'>"
            f"{body}</div>"
        )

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
            self._worker.quit()
            self._worker.wait(1500)


# --------------------------------------------------------------------------- #
#  Application controller
# --------------------------------------------------------------------------- #

def make_app_icon() -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

    gradient = QLinearGradient(0, 0, 64, 64)
    gradient.setColorAt(0.0, QColor(ACCENT_A))
    gradient.setColorAt(1.0, QColor(ACCENT_B))

    path = QPainterPath()
    path.addRoundedRect(QRectF(6, 6, 52, 52), 15, 15)
    painter.fillPath(path, QBrush(gradient))

    pen = QPen(QColor(255, 255, 255, 235), 4)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.drawLine(32, 17, 32, 47)
    painter.drawLine(17, 32, 47, 32)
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
        self.tray.setToolTip("SnipAI — Double-Shift to snip")

        menu = QMenu()
        act_snip = QAction("Snip now  (Double Shift)", menu)
        act_snip.triggered.connect(self.start_snip)
        menu.addAction(act_snip)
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

    def _on_snip(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        QApplication.clipboard().setPixmap(pixmap)
        self.result.show_snip(pixmap)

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

    controller = SnipAIApp(app)
    app.aboutToQuit.connect(controller.listener.stop)

    print("[SnipAI] running — press Shift twice to snip, or double-click the tray icon.")

    try:
        return app.exec()
    finally:
        controller.listener.stop()


if __name__ == "__main__":
    sys.exit(main())