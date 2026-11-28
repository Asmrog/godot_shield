"""
GUI entry point for Godot Shield v1.3.0
"""

from __future__ import annotations

import sys
from pathlib import Path

def resource_path_root(relative_path):
    try:
        base_path = Path(sys._MEIPASS)
    except Exception:
        base_path = Path(__file__).resolve().parent
    return base_path / relative_path

BASE_DIR = resource_path_root(".")

from PySide6.QtWidgets import (
    QApplication, QGraphicsOpacityEffect, QLabel, QSplashScreen, QWidget,
)
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPen, QPixmap
from PySide6.QtCore import Qt, QPropertyAnimation, QEasingCurve, QSettings, QTimer

from core.i18n import APP_VERSION, get_text
from core.utils import bool_from_setting
from gui.app import DARK_QSS, MainWindow

ICON_PNG = BASE_DIR / "icon.png"
ICON_ICO = BASE_DIR / "icon.ico"
ASSET_SVG = BASE_DIR / "assets" / "icons" / "shield.svg"


def move_to_secondary_screen(widget):
    screens = QApplication.screens()
    if len(screens) > 1:
        # Find a screen that is not the primary one
        primary = QApplication.primaryScreen()
        for screen in screens:
            if screen != primary:
                # Calculate center of the secondary screen
                rect = screen.availableGeometry()
                # For splash screen, center it. For main window, move to top-left or center.
                x = rect.x() + (rect.width() - widget.width()) // 2
                y = rect.y() + (rect.height() - widget.height()) // 2
                widget.move(x, y)
                return


def get_logo_pixmap(size: int) -> QPixmap:
    """Loads the best available logo and scales it to the given size."""
    if ICON_PNG.exists():
        return QPixmap(str(ICON_PNG)).scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    elif ICON_ICO.exists():
        return QPixmap(str(ICON_ICO)).scaled(size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    elif ASSET_SVG.exists():
        return QIcon(str(ASSET_SVG)).pixmap(size, size)
    return QPixmap()


class LoadingSpinner(QWidget):
    """Modern circular loader: bright leading edge fading into a transparent tail."""

    SEGMENTS = 24
    ARC_SPAN = 270.0

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(44, 44)
        self._angle = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(20)
        self._timer.timeout.connect(self._rotate)

    def _rotate(self) -> None:
        self._angle = (self._angle + 6.0) % 360.0
        self.update()

    def start(self) -> None:
        if not self._timer.isActive():
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#e06c75"), 4)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        accent = QColor("#e06c75")
        rect = self.rect().adjusted(4, 4, -4, -4)
        step = self.ARC_SPAN / self.SEGMENTS
        for index in range(self.SEGMENTS):
            # Segment 0 is the bright leading edge; later segments fade out.
            segment_color = QColor(accent)
            segment_color.setAlpha(
                int(255 * (1.0 - index / (self.SEGMENTS - 1)) ** 1.6)
            )
            pen.setColor(segment_color)
            painter.setPen(pen)
            start = self._angle - (index + 1) * step
            painter.drawArc(rect, int(start * 16), int(step * 16))
        painter.end()


class AnimatedSplashScreen(QSplashScreen):
    """Splash screen with a spinning loader and gently fading status text."""

    def __init__(self, pixmap: QPixmap, lang: str = "en"):
        super().__init__(pixmap)
        self._lang = lang or "en"
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowFlag(Qt.WindowType.FramelessWindowHint)

        self._status_key = ""

        # Lighter status text, faded with a QGraphicsOpacityEffect.
        self.status_label = QLabel(self)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setStyleSheet(
            "color: #cccccc; font-family: 'Segoe UI', sans-serif; "
            "font-size: 9px; font-weight: 300; background: transparent;"
        )
        self._set_status("splash_initializing")

        self._opacity_effect = QGraphicsOpacityEffect(self.status_label)
        self._opacity_effect.setOpacity(0.45)
        self.status_label.setGraphicsEffect(self._opacity_effect)

        self.opacity_animation = QPropertyAnimation(self._opacity_effect, b"opacity")
        self.opacity_animation.setDuration(1600)
        # Key frames make the fade-in and fade-out seamless when looping.
        self.opacity_animation.setKeyValueAt(0.0, 0.45)
        self.opacity_animation.setKeyValueAt(0.5, 1.0)
        self.opacity_animation.setKeyValueAt(1.0, 0.45)
        self.opacity_animation.setEasingCurve(QEasingCurve.Type.InOutSine)
        self.opacity_animation.setLoopCount(-1)

        # Modern spinning loader replaces the old progress bar.
        self.spinner = LoadingSpinner(self)
        self._place_children()

        # Cycle the status text across the same 2.5s window as the old bar.
        self._status_cycle = (
            "splash_loading",
            "splash_deps",
            "splash_preparing",
            "splash_ready",
        )
        self._status_index = -1
        self.status_timer = QTimer(self)
        self.status_timer.setInterval(625)
        self.status_timer.timeout.connect(self._advance_status)

    def _place_children(self) -> None:
        """Position the overlays relative to the splash pixmap size."""
        width = self.width()
        height = self.height()
        spinner_size = self.spinner.width()
        self.spinner.setGeometry(
            (width - spinner_size) // 2, height - 96, spinner_size, spinner_size
        )
        self.status_label.setGeometry(0, height - 44, width, 20)

        # Subtle version marker in the bottom-right corner.
        self.version_label = QLabel(APP_VERSION, self)
        self.version_label.setAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        self.version_label.setStyleSheet(
            "color: #aaaaaa; font-family: 'Segoe UI', sans-serif; "
            "font-size: 9px; background: transparent;"
        )
        self.version_label.setGeometry(width - 108, height - 22, 96, 18)

    def _set_status(self, key: str) -> None:
        """Update the loading text only when its translation actually changes."""
        if key == self._status_key:
            return
        self._status_key = key
        self.status_label.setText(get_text(self._lang, key))

    def start(self) -> None:
        """Begin the spinner, status cycle, and text-fade animations."""
        self._set_status("splash_initializing")
        self.spinner.start()
        self.status_timer.start()
        self.opacity_animation.start()

    def _advance_status(self) -> None:
        self._status_index += 1
        if self._status_index >= len(self._status_cycle):
            self._finish_loading()
            return
        self._set_status(self._status_cycle[self._status_index])

    def _finish_loading(self) -> None:
        self._set_status("splash_ready")
        self.status_timer.stop()
        self.spinner.stop()
        self.opacity_animation.stop()
        self._opacity_effect.setOpacity(1.0)


def main() -> None:
    """Launch the application with the animated splash screen."""
    try:
        app = QApplication(sys.argv)
        try:
            app.setStyle("Fusion")
        except Exception:
            pass

        try:
            app.setStyleSheet(DARK_QSS)
        except Exception:
            pass

        settings = QSettings("Asmrog", "GodotShield")
        show_splash = bool_from_setting(settings.value("show_splash", True))
        lang = str(settings.value("language", "en") or "en")

        # --- Create Base Splash Pixmap ---
        splash_pix = QPixmap(600, 400)
        splash_pix.fill(QColor("#1e1e1e"))
        
        painter = QPainter(splash_pix)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        
        # Draw Logo
        logo = get_logo_pixmap(120)
        if not logo.isNull():
            x = (600 - logo.width()) // 2
            y = 60
            painter.drawPixmap(x, y, logo)
        
        # Draw Title
        painter.setPen(QColor("#ffffff"))
        title_font = QFont("Segoe UI", 28, QFont.Weight.Bold)
        title_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 2)
        painter.setFont(title_font)
        painter.drawText(splash_pix.rect().adjusted(0, 120, 0, 0), Qt.AlignmentFlag.AlignCenter, get_text(lang, "app_title_short"))
        
        # Draw Subtitle (the version is a child label at the bottom-right).
        painter.setPen(QColor("#858585"))
        painter.setFont(QFont("Segoe UI", 12))
        painter.drawText(splash_pix.rect().adjusted(0, 170, 0, 0), Qt.AlignmentFlag.AlignCenter, get_text(lang, "splash_subtitle"))
        painter.end()

        # --- Show Animated Splash (unless disabled in Settings) ---
        splash = None
        if show_splash:
            splash = AnimatedSplashScreen(splash_pix, lang)
            splash.show()
            move_to_secondary_screen(splash)
            splash.start()
            app.processEvents()

        # --- Load Main Window ---
        window = MainWindow()

        def _show_main_window():
            window.show()
            move_to_secondary_screen(window)
            if splash is not None:
                splash.finish(window)

        if show_splash:
            # Reveal the main window once the 2.5s loading cycle completes.
            QTimer.singleShot(2500, _show_main_window)
        else:
            _show_main_window()

        sys.exit(app.exec())

    except Exception as exc:
        try:
            print(f"Failed to start Godot Shield GUI: {exc}", file=sys.stderr)
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()
