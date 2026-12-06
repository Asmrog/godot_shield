"""
Custom widgets for Godot Shield GUI.

This module defines reusable UI components: a colored log view that
displays messages with severity-based colors, and a folder/file picker
composite widget.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QPropertyAnimation, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QPainter,
    QPen,
    QPixmap,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.i18n import get_text
from core.utils import is_valid_godot_project


class LoadingSpinner(QWidget):
    """Modern circular loader: bright leading edge fading into a transparent tail."""

    SEGMENTS = 24
    ARC_SPAN = 270.0

    def __init__(self, parent: Optional[QWidget] = None) -> None:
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

        # Scale the stroke down for compact placements such as the status bar.
        pen_width = max(2.0, min(4.0, self.width() / 11.0))
        accent = QColor("#e06c75")
        pen = QPen(accent, pen_width)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        margin = max(2, int(round(pen_width)))
        rect = self.rect().adjusted(margin, margin, -margin, -margin)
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


class ColoredLogView(QPlainTextEdit):
    """
    Read-only log view with colored lines based on severity.

    Supports severities: info (light gray), success (soft green), 
    warning (soft yellow), error (ruby red). 
    Designed to look good on a dark terminal-like background.
    """

    # Mapping severity to color (Human-crafted palette)
    COLORS = {
        "info": "#d4d4d4",      # Light Gray
        "success": "#98c379",   # Soft Green
        "warning": "#e5c07b",   # Soft Yellow
        "error": "#e06c75",     # Ruby Red (Matches the new primary accent)
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        """
        Initialize the colored log view.

        Args:
            parent: Optional parent widget.
        """
        super().__init__(parent)
        self.setReadOnly(True)
        # Set monospace font via stylesheet will be applied, but ensure
        # plain text edit is suitable for logs
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self._auto_scroll = True
        # Set placeholder
        self.setPlaceholderText("Logs will appear here...")

    def set_auto_scroll(self, enabled: bool) -> None:
        """Enable or disable following new log lines automatically."""
        self._auto_scroll = bool(enabled)

    def append_colored(self, message: str, severity: str = "info") -> None:
        """
        Append a colored line to the log view.

        Args:
            message: Text to append.
            severity: One of "info", "success", "warning", "error".
        """
        try:
            severity = severity.lower() if severity else "info"
            color_hex = self.COLORS.get(severity, self.COLORS["info"])

            # Create text format with color
            fmt = QTextCharFormat()
            fmt.setForeground(QColor(color_hex))

            # Move cursor to end and apply format
            scrollbar = self.verticalScrollBar()
            previous_scroll = scrollbar.value() if scrollbar is not None else 0
            cursor = self.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            cursor.setCharFormat(fmt)
            cursor.insertText(message + "\n")

            # Auto-scroll to bottom only when the user enabled it.
            if self._auto_scroll:
                self.setTextCursor(cursor)
                self.ensureCursorVisible()
            elif scrollbar is not None:
                scrollbar.setValue(previous_scroll)

        except Exception:
            # Fallback: append without color if formatting fails
            try:
                self.appendPlainText(message)
            except Exception:
                pass

    def clear_log(self) -> None:
        """Clear all log contents."""
        try:
            self.clear()
        except Exception:
            pass


class FolderPicker(QWidget):
    """
    Composite widget: read-only line edit + browse button.

    Emits path_changed signal when a path is selected. Can operate in
    folder mode or file mode (for exe output).
    """

    path_changed = Signal(str)

    def __init__(
        self,
        placeholder: str = "Select a path...",
        mode: str = "folder",
        file_filter: str = "Executable (*.exe);;All Files (*)",
        parent: Optional[QWidget] = None,
    ) -> None:
        """
        Initialize FolderPicker.

        Args:
            placeholder: Placeholder text for the line edit.
            mode: Either "folder" or "file". Folder opens directory chooser,
                  file opens file save dialog.
            file_filter: File filter string for file dialog.
            parent: Optional parent widget.
        """
        super().__init__(parent)
        self._mode = mode
        self._file_filter = file_filter
        self._current_path: Optional[Path] = None

        # Create UI elements
        self.line_edit = QLineEdit()
        self.line_edit.setReadOnly(True)
        self.line_edit.setPlaceholderText(placeholder)

        self.browse_button = QPushButton("Browse...")

        # Layout
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.line_edit, 1)
        layout.addWidget(self.browse_button)

        # Connections
        self.browse_button.clicked.connect(self._on_browse)

    def _on_browse(self) -> None:
        """Open file/folder dialog and update path."""
        try:
            from PySide6.QtWidgets import QFileDialog

            selected = ""
            if self._mode == "folder":
                selected = QFileDialog.getExistingDirectory(
                    self, "Select Folder", str(self._current_path or Path.home())
                )
            else:
                # File save dialog
                selected, _ = QFileDialog.getSaveFileName(
                    self,
                    "Select Output File",
                    str(self._current_path or Path.home() / "game.exe"),
                    self._file_filter,
                )

            if selected:
                self.set_path(Path(selected))
        except Exception:
            # Dialog failures should not crash the widget
            pass

    def set_path(self, path: Path | str) -> None:
        """
        Set the current path programmatically.

        Args:
            path: Path to set.
        """
        try:
            p = Path(path)
            self._current_path = p
            self.line_edit.setText(str(p))
            self.path_changed.emit(str(p))
        except Exception:
            pass

    @property
    def path(self) -> Optional[Path]:
        """
        Get the current path.

        Returns:
            Path if set, None otherwise.
        """
        if self._current_path is None:
            text = self.line_edit.text().strip()
            if not text:
                return None
            try:
                return Path(text)
            except Exception:
                return None
        return self._current_path

    def clear(self) -> None:
        """Clear the current path."""
        try:
            self._current_path = None
            self.line_edit.clear()
            self.path_changed.emit("")
        except Exception:
            pass

    def set_enabled(self, enabled: bool) -> None:
        """
        Enable or disable the widget.

        Args:
            enabled: True to enable, False to disable.
        """
        try:
            self.line_edit.setEnabled(enabled)
            self.browse_button.setEnabled(enabled)
        except Exception:
            pass


class DropZoneWidget(QFrame):
    """Modern drag & drop area used to pick a Godot project folder.

    Emits ``folder_selected`` with the chosen folder path when a folder is
    dropped onto the widget or selected through the click-to-browse dialog.
    The main window handles validation and pipeline wiring; this widget only
    provides visual feedback.
    """

    folder_selected = Signal(str)

    def __init__(self, language: str = "en", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("DropZone")
        self.setMinimumHeight(120)
        self.setAcceptDrops(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("")

        self._language = language or "en"
        self._current_path: Optional[Path] = None
        self._folder_icon = self._load_folder_icon()
        self._check_icon = self._make_check_icon()

        outer_layout = QVBoxLayout(self)
        outer_layout.setContentsMargins(0, 0, 0, 0)

        # The inner host carries the opacity animation; the outer frame keeps
        # its drop shadow from the main window stylesheet.
        self._content = QWidget(self)
        self._content.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        outer_layout.addWidget(self._content)

        layout = QVBoxLayout(self._content)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(4)

        self.icon_label = QLabel(self._content)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.icon_label.setPixmap(self._folder_icon.pixmap(32, 32))
        layout.addWidget(self.icon_label)

        self.title_label = QLabel(self._content)
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet("font-size: 14px; font-weight: 700;")
        layout.addWidget(self.title_label)

        self.subtitle_label = QLabel(self._content)
        self.subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.subtitle_label.setStyleSheet("color: #858585; font-size: 11px;")
        layout.addWidget(self.subtitle_label)

        # Let clicks fall through the labels to the frame's mousePressEvent.
        for label in (self.icon_label, self.title_label, self.subtitle_label):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        # Subtle pulse/opacity feedback while a folder is being dragged over.
        self._opacity_effect = QGraphicsOpacityEffect(self._content)
        self._opacity_effect.setOpacity(1.0)
        self._content.setGraphicsEffect(self._opacity_effect)
        self._pulse_animation = QPropertyAnimation(self._opacity_effect, b"opacity", self)
        self._pulse_animation.setDuration(180)

        self.set_language(language)

    # --- Icons -----------------------------------------------------------
    @staticmethod
    def _load_folder_icon() -> QIcon:
        icon_path = Path(__file__).resolve().parent.parent / "assets" / "icons" / "folder.svg"
        if icon_path.exists():
            return QIcon(str(icon_path))
        return QIcon()

    @staticmethod
    def _make_check_icon() -> QIcon:
        """Draw a small green checkmark badge used once a project is loaded."""
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#98c379"))
            painter.drawEllipse(2, 2, 28, 28)
            pen = QPen(QColor("#ffffff"))
            pen.setWidth(3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawLine(9, 17, 14, 22)
            painter.drawLine(14, 22, 24, 11)
        finally:
            painter.end()
        return QIcon(pixmap)

    # --- Text / state ----------------------------------------------------
    def set_language(self, language: str) -> None:
        """Refresh the widget's translated labels."""
        self._language = language or "en"
        if self._current_path is not None:
            self.title_label.setText(
                get_text(self._language, "dropzone_loaded").format(
                    project_name=self._current_path.name
                )
            )
        else:
            self.title_label.setText(get_text(self._language, "dropzone_title"))
        self.subtitle_label.setStyleSheet("color: #858585; font-size: 11px;")
        self.subtitle_label.setText(get_text(self._language, "dropzone_subtitle"))

    def set_project(self, path: str) -> None:
        """Show the loaded project name and switch to the green check icon."""
        text = str(path or "").strip()
        if not text:
            self.clear()
            return
        self._current_path = Path(text)
        self.title_label.setText(
            get_text(self._language, "dropzone_loaded").format(
                project_name=self._current_path.name
            )
        )
        self.subtitle_label.setStyleSheet("color: #858585; font-size: 11px;")
        self.subtitle_label.setText(get_text(self._language, "dropzone_subtitle"))
        self.icon_label.setPixmap(self._check_icon.pixmap(32, 32))
        self.setToolTip(text)

    def clear(self) -> None:
        """Reset the zone to its empty state."""
        self._current_path = None
        self.title_label.setText(get_text(self._language, "dropzone_title"))
        self.subtitle_label.setStyleSheet("color: #858585; font-size: 11px;")
        self.subtitle_label.setText(get_text(self._language, "dropzone_subtitle"))
        self.icon_label.setPixmap(self._folder_icon.pixmap(32, 32))
        self.setToolTip("")
        self._set_drag_active(False)

    def _set_drag_active(self, active: bool) -> None:
        if active:
            self.setProperty("dragActive", True)
        else:
            self.setProperty("dragActive", None)
        self.style().polish(self)
        self._animate_opacity(0.72 if active else 1.0)

    def _animate_opacity(self, target: float) -> None:
        """Smoothly animate the drop zone opacity for drag feedback."""
        animation = getattr(self, "_pulse_animation", None)
        effect = getattr(self, "_opacity_effect", None)
        if animation is None or effect is None:
            return
        animation.stop()
        animation.setStartValue(effect.opacity())
        animation.setEndValue(target)
        animation.start()

    def _show_invalid(self) -> None:
        self.subtitle_label.setStyleSheet("color: #e06c75; font-size: 11px;")
        self.subtitle_label.setText(get_text(self._language, "dropzone_invalid"))
        self.setToolTip(get_text(self._language, "dropzone_invalid"))

    # --- Qt event handlers ----------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            self._set_drag_active(True)
        else:
            event.ignore()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        """Keep the drag alive while the cursor moves over the zone."""
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_drag_active(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QDropEvent) -> None:
        self._set_drag_active(False)
        urls = event.mimeData().urls()
        if not urls:
            event.ignore()
            return
        path = urls[0].toLocalFile()
        if not path:
            event.ignore()
            return
        event.acceptProposedAction()
        if is_valid_godot_project(Path(path)):
            self.folder_selected.emit(path)
        else:
            self._show_invalid()

    def mousePressEvent(self, event) -> None:
        """Click-to-browse, mirroring modern web upload forms."""
        try:
            folder = QFileDialog.getExistingDirectory(
                self,
                get_text(self._language, "project_folder"),
                str(self._current_path or Path.home()),
            )
            if folder:
                self.folder_selected.emit(folder)
        except Exception:
            pass
