import json
import io
import math
import re
import sys
import ctypes
import faulthandler
import subprocess
import threading
import time
import traceback
from pathlib import Path
from agent import traiter_commande
from touchless import TouchlessWorker
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout,
    QLineEdit, QPushButton, QLabel, QStackedWidget, QScrollArea, QCalendarWidget,
    QFrame, QListWidget, QListWidgetItem, QGraphicsDropShadowEffect, QDialog,
    QGraphicsOpacityEffect, QSizePolicy, QGridLayout
)
from PyQt6.QtCore import (
    Qt, QPoint, QPointF, QSize, QThread, pyqtSignal, QTimer, QRect, QRectF,
    QElapsedTimer, QVariantAnimation, QPropertyAnimation, QEasingCurve, QDate, QTime,
    QCoreApplication,
    pyqtProperty
)
from PyQt6.QtGui import (
    QPainter, QColor, QFont, QFontDatabase, QFontMetricsF,
    QPainterPath, QLinearGradient, QIcon, QPixmap, QPen, QBrush, QCursor
)
from PyQt6.QtSvg import QSvgRenderer
from lottie.exporters.svg import export_svg
from lottie.parsers.tgs import parse_tgs
import requests

# ----------------------------------------------------------------
# URL du backend Flask (doit tourner en parallele : python3 app.py)
# ----------------------------------------------------------------
BACKEND_URL = "http://127.0.0.1:5000"


def response_payload(response):
    try:
        return response.json()
    except ValueError:
        text = response.text.strip()
        if response.status_code == 404:
            return {"error": "Route backend introuvable. Redémarrez iartios-backend."}
        if response.status_code >= 500:
            return {"error": "Erreur backend. Vérifiez le terminal Flask."}
        if text:
            return {"error": text[:180]}
        return {"error": "Réponse backend vide ou invalide."}

THEME_PATH = Path(__file__).with_name("iartios_theme.json")
DEFAULT_SETTINGS_PATH = Path(__file__).with_name("iartios_settings.json")
SETTINGS_PATH = Path.home() / "Library" / "Application Support" / "iArtios" / "iartios_settings.json"
try:
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
except OSError:
    SETTINGS_PATH = DEFAULT_SETTINGS_PATH
if not SETTINGS_PATH.exists() and DEFAULT_SETTINGS_PATH.exists():
    try:
        SETTINGS_PATH.write_text(DEFAULT_SETTINGS_PATH.read_text(encoding="utf-8"), encoding="utf-8")
    except OSError:
        pass
with THEME_PATH.open(encoding="utf-8") as theme_file:
    IARTIOS_THEME = json.load(theme_file)

DARK_COLORS = IARTIOS_THEME["colors"]
LIGHT_COLORS = IARTIOS_THEME["light_colors"]
COLORS = DARK_COLORS.copy()
ASSET_DIR = Path(__file__).resolve().parent
_FONTS_LOADED = False
LOG_PATH = ASSET_DIR / "iartios_debug.log"


def log_debug(message):
    try:
        with LOG_PATH.open("a", encoding="utf-8") as log_file:
            log_file.write(str(message).rstrip() + "\n")
    except OSError:
        pass


def configure_application_identity():
    """Définit le nom affiché par macOS avant la création de QApplication."""
    QCoreApplication.setOrganizationName("ARTI")
    QCoreApplication.setApplicationName("iArtios")
    QCoreApplication.setApplicationVersion("1.0")
    if sys.platform == "darwin":
        try:
            libc = ctypes.CDLL(None)
            libc.setprogname.argtypes = [ctypes.c_char_p]
            libc.setprogname(b"iArtios")
        except (AttributeError, OSError):
            pass


def safe_timer_call(owner, callback):
    def wrapped():
        try:
            callback()
        except BaseException:
            try:
                owner_name = type(owner).__name__ if owner is not None else "unknown"
                log_debug(f"Timer error in {owner_name}:\n{traceback.format_exc()}")
            except BaseException:
                pass
            for attr in ("timer", "_timer", "text_timer", "_color_timer"):
                try:
                    timer = getattr(owner, attr, None)
                    if timer is not None:
                        timer.stop()
                except BaseException:
                    pass
    return wrapped


def safe_slot(owner, callback):
    def wrapped(*args, **kwargs):
        try:
            return callback(*args, **kwargs)
        except BaseException:
            try:
                owner_name = type(owner).__name__ if owner is not None else "unknown"
                log_debug(f"Qt slot error in {owner_name}:\n{traceback.format_exc()}")
            except BaseException:
                pass
            return None
    return wrapped


def safe_single_shot(delay, owner, callback):
    QTimer.singleShot(delay, safe_timer_call(owner, callback))


class SafeApplication(QApplication):
    def notify(self, receiver, event):
        try:
            return super().notify(receiver, event)
        except BaseException:
            log_debug(f"Qt event error:\n{traceback.format_exc()}")
            return False


def load_saved_theme_mode():
    try:
        with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
            mode = json.load(settings_file).get("theme_mode")
            return mode if mode in {"dark", "light"} else "dark"
    except (OSError, json.JSONDecodeError):
        return "dark"


def save_theme_mode(mode):
    try:
        settings = {}
        if SETTINGS_PATH.exists():
            with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
                settings = json.load(settings_file)
        settings["theme_mode"] = mode
        with SETTINGS_PATH.open("w", encoding="utf-8") as settings_file:
            json.dump(settings, settings_file, ensure_ascii=False, indent=2)
    except (OSError, json.JSONDecodeError):
        pass


def load_sidebar_collapsed():
    try:
        with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
            return bool(json.load(settings_file).get("sidebar_collapsed", False))
    except (OSError, json.JSONDecodeError):
        return False


def save_sidebar_collapsed(collapsed):
    try:
        settings = {}
        if SETTINGS_PATH.exists():
            with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
                settings = json.load(settings_file)
        settings["sidebar_collapsed"] = bool(collapsed)
        with SETTINGS_PATH.open("w", encoding="utf-8") as settings_file:
            json.dump(settings, settings_file, ensure_ascii=False, indent=2)
    except (OSError, json.JSONDecodeError):
        pass


def load_saved_account():
    try:
        with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
            account = json.load(settings_file).get("account", {})
            if not isinstance(account, dict):
                return {}
            return {
                key: value for key, value in account.items()
                if key not in {"billing", "plan", "paypal_subscription_id", "stripe_subscription_id"}
            }
    except (OSError, json.JSONDecodeError):
        return {}


def save_account_data(account):
    try:
        account = {
            key: value for key, value in (account or {}).items()
            if key not in {"billing", "plan", "paypal_subscription_id", "stripe_subscription_id"}
        }
        settings = {}
        if SETTINGS_PATH.exists():
            with SETTINGS_PATH.open(encoding="utf-8") as settings_file:
                settings = json.load(settings_file)
        settings["account"] = account
        with SETTINGS_PATH.open("w", encoding="utf-8") as settings_file:
            json.dump(settings, settings_file, ensure_ascii=False, indent=2)
    except (OSError, json.JSONDecodeError):
        pass


def account_user_id(account):
    account = account or {}
    for field in ("id", "user_id", "id_utilisateur", "utilisateur_id"):
        value = account.get(field)
        if value not in (None, ""):
            return value
    return None


def normalize_history_entries(payload):
    if isinstance(payload, dict):
        for key in ("historique", "history", "data", "items"):
            if isinstance(payload.get(key), list):
                payload = payload[key]
                break
    if not isinstance(payload, list):
        return []

    historique = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        question = (
            entry.get("conversation")
            or entry.get("commande")
            or entry.get("question")
            or entry.get("texte")
            or ""
        )
        resultat = (
            entry.get("resultat")
            or entry.get("reponse")
            or entry.get("réponse")
            or entry.get("message")
            or ""
        )
        if question or resultat:
            normalized = {
                "conversation": str(question),
                "resultat": str(resultat),
            }
            for field in ("id", "history_id", "historique_id"):
                if entry.get(field) not in (None, ""):
                    normalized["id"] = entry.get(field)
                    break
            historique.append(normalized)
    return historique


def load_backend_account_history(account):
    user_id = account_user_id(account)
    if not user_id:
        return None

    for url, kwargs in (
        (f"{BACKEND_URL}/historique/{user_id}", {}),
        (f"{BACKEND_URL}/historique", {"params": {"utilisateur_id": user_id}}),
    ):
        try:
            response = requests.get(url, timeout=5, **kwargs)
            if response.status_code == 200:
                return normalize_history_entries(response_payload(response))
        except requests.exceptions.RequestException:
            return None
    return None


def save_backend_history_entry(account, entry):
    user_id = account_user_id(account)
    if not user_id:
        return False
    try:
        response = requests.post(f"{BACKEND_URL}/historique", json={
            "utilisateur_id": user_id,
            "user_id": user_id,
            "conversation": entry.get("conversation", ""),
            "commande": entry.get("conversation", ""),
            "resultat": entry.get("resultat", ""),
            "reponse": entry.get("resultat", ""),
        }, timeout=5)
        if response.status_code not in {200, 201}:
            return None
        payload = response_payload(response)
        return payload.get("id") if isinstance(payload, dict) else None
    except requests.exceptions.RequestException:
        return None


def delete_backend_history_entry(account, entry=None, clear_all=False):
    user_id = account_user_id(account)
    session_token = (account or {}).get("session_token")
    if not user_id or not session_token:
        return False

    auth_headers = {"Authorization": f"Bearer {session_token}"}

    entry = entry or {}
    history_id = entry.get("id") or entry.get("history_id") or entry.get("historique_id")
    requests_to_try = []
    if clear_all:
        requests_to_try = [
            (f"{BACKEND_URL}/historique/{user_id}", {"headers": auth_headers}),
        ]
    elif history_id:
        requests_to_try = [
            (f"{BACKEND_URL}/historique/item/{history_id}", {"headers": auth_headers}),
        ]

    for url, kwargs in requests_to_try:
        try:
            response = requests.delete(url, timeout=5, **kwargs)
            if response.status_code in {200, 204}:
                return True
        except requests.exceptions.RequestException:
            return False
    return False


def delete_backend_history_async(account, entry=None, clear_all=False):
    """Synchronise la suppression sans figer ni retarder l'interface Qt."""
    account_snapshot = dict(account or {})
    entry_snapshot = dict(entry or {})

    def run_delete():
        deleted = delete_backend_history_entry(
            account_snapshot,
            entry_snapshot,
            clear_all=clear_all,
        )
        if not deleted:
            log_debug("History deleted locally, but backend synchronization failed.")

    threading.Thread(target=run_delete, daemon=True).start()


def load_app_fonts():
    global _FONTS_LOADED
    if _FONTS_LOADED:
        return
    font_path = ASSET_DIR / "assets" / "fonts" / "Outfit-Variable.ttf"
    if font_path.exists():
        QFontDatabase.addApplicationFont(str(font_path))
    _FONTS_LOADED = True

STYLE_TEMPLATE = """
QWidget {
    color: __TEXT__;
    font-family: 'Outfit', 'Avenir Next', 'Helvetica Neue', 'Arial';
    font-size: 14px;
}

QMainWindow,
QStackedWidget {
    background-color: __BACKGROUND__;
}

QLabel#logo {
    font-size: 22px;
    font-weight: 800;
    color: __TEXT__;
    background: transparent;
    letter-spacing: 0.4px;
}

QLabel#logoMark {
    min-width: 26px;
    max-width: 26px;
    min-height: 26px;
    max-height: 26px;
    border-radius: 13px;
    color: white;
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 __ACCENT__, stop: 0.52 __CYAN__, stop: 1 __GREEN__
    );
    font-size: 11px;
    font-weight: 800;
}

QLabel#title {
    font-size: 26px;
    font-weight: 700;
    color: __TEXT__;
    background: transparent;
}

QLabel#subtitle {
    font-size: 15px;
    color: __MUTED__;
    background: transparent;
}

QFrame#authCard {
    background: transparent;
    border: 1px solid __ACCENT__;
    border-radius: 24px;
}

QFrame#authHero {
    background: transparent;
    border: none;
}

QFrame#introOverlay {
    background-color: __BACKGROUND__;
    border: none;
}

QLabel#eyebrow {
    color: __CYAN__;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 1px;
    background: transparent;
}

QLabel#heroTitle {
    color: __TEXT__;
    font-size: 31px;
    font-weight: 800;
    background: transparent;
}

QLabel#heroCopy {
    color: __MUTED__;
    font-size: 14px;
    font-weight: 600;
    background: transparent;
}

QLabel#liveStatus {
    color: __GREEN__;
    background: transparent;
    font-size: 10px;
    font-weight: 600;
}

QLineEdit {
    background-color: __SURFACE_SOFT__;
    border: 1px solid __BORDER__;
    border-radius: 15px;
    padding: 14px 17px;
    font-size: 16px;
    color: __TEXT__;
    selection-background-color: __ACCENT__;
}

QLineEdit:focus {
    border: 1px solid __ACCENT__;
    background-color: __SURFACE_HOVER__;
}

QPushButton#primary {
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 __ACCENT__, stop: 0.58 __BLUE__, stop: 1 __GREEN__
    );
    color: white;
    border-radius: 17px;
    padding: 15px 24px;
    font-size: 16px;
    font-weight: 700;
    border: none;
}

QPushButton#primary:hover {
    border: 1px solid __CYAN__;
}

QPushButton#primary:pressed {
    background-color: __ACCENT_DEEP__;
}

QPushButton#primary:disabled {
    background-color: __SURFACE_HOVER__;
    color: __MUTED_DIM__;
}

QPushButton#link {
    background: transparent;
    color: __ACCENT__;
    border: none;
    font-size: 14px;
    padding: 8px;
}

QPushButton#link:hover {
    color: __CYAN__;
    text-decoration: underline;
}

QPushButton#datePicker {
    background-color: __SURFACE_SOFT__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: 15px;
    padding: 14px 12px;
    font-size: 15px;
    font-weight: 700;
}

QPushButton#datePicker:hover {
    background-color: __SURFACE_HOVER__;
    color: __ACCENT__;
    border: 1px solid __ACCENT__;
}

QCalendarWidget {
    background-color: __SURFACE_SOFT__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: 15px;
}

QCalendarWidget QWidget {
    background-color: __SURFACE_SOFT__;
    color: __TEXT__;
}

QCalendarWidget QToolButton {
    background-color: transparent;
    color: __TEXT__;
    border: none;
    border-radius: 8px;
    padding: 6px;
    font-weight: 700;
}

QCalendarWidget QToolButton:hover {
    background-color: __SURFACE_HOVER__;
    color: __ACCENT__;
}

QCalendarWidget QAbstractItemView {
    background-color: __SURFACE_SOFT__;
    color: __TEXT__;
    selection-background-color: __ACCENT__;
    selection-color: white;
    border: none;
    outline: none;
}

QPushButton#themeToggle {
    background-color: transparent;
    color: __TEXT__;
    border: none;
    border-radius: 13px;
    padding: 0;
    font-size: 12px;
    font-weight: 650;
}

QPushButton#themeToggle:hover {
    background-color: transparent;
    border: none;
}

QPushButton#mic {
    background-color: __SURFACE_SOFT__;
    color: __CYAN__;
    border-radius: 20px;
    font-size: 16px;
    border: 1px solid __BORDER__;
}

QPushButton#mic:hover {
    background-color: __SURFACE_HOVER__;
    border: 1px solid __ACCENT__;
}

QPushButton#windowControl {
    background: transparent;
    color: __MUTED__;
    border: none;
    border-radius: 12px;
    font-size: 14px;
}

QPushButton#windowControl:hover {
    background-color: __SURFACE_HOVER__;
    color: __TEXT__;
}

QFrame#sidebar {
    background-color: __SIDEBAR__;
    border-right: 1px solid __BORDER__;
}

QFrame#composer {
    background-color: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 18px;
}

QFrame#processStrip {
    background-color: __SURFACE_SOFT__;
    border: 1px solid __BORDER_FOCUS__;
    border-radius: 18px;
}

QWidget#processLane {
    background-color: transparent;
}

QLabel#processTitle {
    color: __TEXT__;
    font-size: 14px;
    font-weight: 850;
    background: transparent;
}

QLabel#processMeta {
    color: __MUTED__;
    font-size: 12px;
    font-weight: 650;
    background: transparent;
}

QFrame#accountPanel {
    background-color: __SURFACE_SOFT__;
    border: 1px solid __BORDER__;
    border-radius: 22px;
}

QFrame#accountPanel:hover {
    border: 1px solid __ACCENT__;
}

QFrame#miniCard {
    background-color: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 16px;
}

QFrame#historyPreview {
    background-color: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 16px;
}

QLabel#sectionTitle {
    color: __TEXT__;
    font-size: 16px;
    font-weight: 800;
    background: transparent;
}

QLabel#sectionMeta {
    color: __MUTED__;
    font-size: 12px;
    font-weight: 650;
    background: transparent;
}

QLabel#metricValue {
    color: __TEXT__;
    font-size: 22px;
    font-weight: 900;
    background: transparent;
}

QPushButton#softButton {
    background-color: __SURFACE__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: 14px;
    padding: 10px 14px;
    font-size: 13px;
    font-weight: 750;
}

QPushButton#softButton:hover {
    background-color: __SURFACE_HOVER__;
    border: 1px solid __ACCENT__;
    color: __ACCENT__;
}

QPushButton#modeButton {
    background-color: __SURFACE__;
    color: __MUTED__;
    border: 1px solid __BORDER__;
    border-radius: 13px;
    padding: 8px 12px;
    font-size: 12px;
    font-weight: 850;
}

QPushButton#modeButton:hover {
    background-color: __SURFACE_HOVER__;
    color: __TEXT__;
}

QPushButton#modeButton:checked {
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 0,
        stop: 0 __ACCENT__, stop: 1 __CYAN__
    );
    color: white;
    border: 1px solid __CYAN__;
}

QFrame#modeSwitch {
    background-color: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 22px;
}

QPushButton#trashButton {
    background-color: __SURFACE__;
    border: 1px solid __BORDER__;
    border-radius: 15px;
    padding: 0;
}

QPushButton#trashButton:hover {
    background-color: __SURFACE_HOVER__;
    border: 1px solid __ACCENT__;
}

QPushButton#navPill {
    background-color: __SURFACE_SOFT__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: 14px;
    padding: 10px 12px;
    font-size: 13px;
    font-weight: 750;
    text-align: left;
}

QPushButton#navPill:hover {
    background-color: __SURFACE_HOVER__;
    border: 1px solid __ACCENT__;
}

QLabel#historyGroup {
    color: __MUTED__;
    font-size: 12px;
    font-weight: 800;
    background: transparent;
}

QScrollArea,
QScrollArea > QWidget,
QScrollArea > QWidget > QWidget {
    background: transparent;
    border: none;
}

QListWidget {
    background-color: transparent;
    border: none;
    font-size: 13px;
    color: __MUTED__;
    outline: none;
}

QListWidget::item {
    padding: 11px;
    border-radius: 10px;
    margin-bottom: 3px;
}

QListWidget::item:hover {
    background-color: __SURFACE__;
}

QListWidget::item:selected {
    background-color: __SURFACE_HOVER__;
    color: __TEXT__;
    border-left: 3px solid __ACCENT__;
}

QFrame#bubbleUser {
    background: qlineargradient(
        x1: 0, y1: 0, x2: 1, y2: 1,
        stop: 0 __ACCENT__, stop: 0.62 __BLUE__, stop: 1 __GREEN__
    );
    border-radius: 16px;
    border-bottom-right-radius: 4px;
}

QFrame#bubbleAgent {
    background-color: __SURFACE_SOFT__;
    border-radius: 16px;
    border-bottom-left-radius: 4px;
    border: 1px solid __BORDER__;
}

QFrame#bubbleTyping {
    background-color: __SURFACE_SOFT__;
    border-radius: 16px;
    border-bottom-left-radius: 4px;
    border: 1px solid __BORDER__;
}

QLabel#bubbleTextUser {
    color: white;
    font-size: 14px;
    background: transparent;
}

QLabel#bubbleTextAgent {
    color: __TEXT__;
    font-size: 14px;
    background: transparent;
}

QLabel#bubbleTypingText {
    color: __MUTED__;
    font-size: 13px;
    font-style: italic;
    background: transparent;
}

QFrame#panel {
    background-color: __BACKGROUND_DEEP__;
    border: 1px solid __BORDER_FOCUS__;
    border-radius: 22px;
}

QFrame#panelHeader {
    background-color: __SURFACE__;
    border-top-left-radius: 21px;
    border-top-right-radius: 21px;
    border-bottom: 1px solid __BORDER__;
}

QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 4px 1px;
}

QScrollBar::handle:vertical {
    background: __BORDER__;
    border-radius: 4px;
    min-height: 24px;
}

QScrollBar::handle:vertical:hover {
    background: __ACCENT__;
}

QScrollBar::add-line:vertical,
QScrollBar::sub-line:vertical {
    height: 0;
}
"""


def build_style_sheet(colors):
    style_sheet = STYLE_TEMPLATE
    for token, color in {
        "__BACKGROUND__": colors["background"],
        "__BACKGROUND_DEEP__": colors["background_deep"],
        "__SIDEBAR__": colors["sidebar"],
        "__SURFACE__": colors["surface"],
        "__SURFACE_HOVER__": colors["surface_hover"],
        "__SURFACE_SOFT__": colors["surface_soft"],
        "__BORDER__": colors["border"],
        "__BORDER_FOCUS__": colors["border_focus"],
        "__TEXT__": colors["text"],
        "__MUTED__": colors["muted"],
        "__MUTED_DIM__": colors["muted_dim"],
        "__ACCENT__": colors["accent"],
        "__ACCENT_DEEP__": colors["accent_deep"],
        "__BLUE__": colors["blue"],
        "__CYAN__": colors["cyan"],
        "__GREEN__": colors["green"],
    }.items():
        style_sheet = style_sheet.replace(token, color)
    return style_sheet


STYLE_SHEET = build_style_sheet(COLORS)


def add_card_shadow(widget, blur=36, y_offset=10, alpha=120):
    shadow = QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setXOffset(0)
    shadow.setYOffset(y_offset)
    shadow.setColor(QColor(0, 8, 22, alpha))
    widget.setGraphicsEffect(shadow)


def add_iartios_glow(widget):
    glow = QGraphicsDropShadowEffect(widget)
    glow.setBlurRadius(46)
    glow.setOffset(0, 0)
    color = QColor(COLORS["accent"])
    color.setAlpha(115)
    glow.setColor(color)
    widget.setGraphicsEffect(glow)
    widget._iartios_glow = glow


class GrowingButton(QPushButton):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setFixedHeight(56)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._hovered = False
        self._pressed = False
        self._color_phase = 0.0
        self._logo_icon = None
        self._color_timer = QTimer(self)
        self._color_timer.setInterval(16)
        self._color_timer.timeout.connect(safe_timer_call(self, self._tick_colors))

    def _tick_colors(self):
        self._color_phase = (self._color_phase + 0.018) % 1.0
        self.update()

    def enterEvent(self, event):
        self._hovered = True
        self._color_timer.start()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._pressed = False
        self._color_timer.stop()
        self._color_phase = 0.0
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._pressed = True
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        radius = 17

        shift = self._color_phase if self._hovered else 0.0
        start = QPointF(rect.left() - rect.width() * shift, rect.top())
        end = QPointF(rect.right() + rect.width() * (1 - shift), rect.top())
        gradient = QLinearGradient(start, end)
        if self._pressed:
            stops = ("#075985", "#2563EB", "#0EA5E9", "#22C55E")
        elif self._hovered:
            stops = ("#38BDF8", "#0EA5E9", "#2563EB", "#22C55E")
        else:
            stops = ("#0EA5E9", "#2563EB", "#0EA5E9", "#22C55E")
        gradient.setColorAt(0.00, QColor(stops[0]))
        gradient.setColorAt(0.36, QColor(stops[1]))
        gradient.setColorAt(0.72, QColor(stops[2]))
        gradient.setColorAt(1.00, QColor(stops[3]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(gradient)
        painter.drawRoundedRect(rect, radius, radius)

        if self._hovered:
            sheen = QLinearGradient(rect.topLeft(), rect.bottomRight())
            sheen.setColorAt(0.0, QColor(255, 255, 255, 42))
            sheen.setColorAt(0.5, QColor(255, 255, 255, 12))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.setBrush(sheen)
            painter.drawRoundedRect(rect, radius, radius)

        side_opacity = 1.0 if self._hovered or self._pressed else 0.0
        if side_opacity:
            if self._logo_icon is None:
                self._logo_icon = make_lottie_icon("newlogo.json", 22)
            painter.setOpacity(side_opacity)
            icon_rect = QRect(18, (self.height() - 22) // 2, 22, 22)
            self._logo_icon.paint(painter, icon_rect)
            painter.setOpacity(1.0)

        painter.setPen(QColor("white"))
        font = QFont("Outfit")
        font.setWeight(QFont.Weight.Bold)
        font.setPixelSize(16)
        painter.setFont(font)
        text_rect = (
            self.rect().adjusted(48, 0, -48, 0)
            if side_opacity
            else self.rect().adjusted(22, 0, -22, 0)
        )
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignCenter, self.text())

        if side_opacity:
            arrow_font = QFont("Outfit")
            arrow_font.setWeight(QFont.Weight.Black)
            arrow_font.setPixelSize(20)
            painter.setFont(arrow_font)
            painter.setOpacity(side_opacity)
            painter.drawText(
                QRect(self.width() - 42, 0, 24, self.height()),
                Qt.AlignmentFlag.AlignCenter,
                "→"
            )
            painter.setOpacity(1.0)


class AnimatedModeButton(QPushButton):
    """Bouton de mode moderne, peint selon le thème et animé au survol."""

    def __init__(self, text, command=False, parent=None):
        super().__init__(text, parent)
        self.command = command
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumWidth(142)
        self.setFixedHeight(42)
        self._hover = 0.0
        self._hover_animation = QVariantAnimation(self)
        self._hover_animation.setDuration(180)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_animation.valueChanged.connect(self._set_hover)
        self.toggled.connect(lambda _checked: self.update())

    def _set_hover(self, value):
        self._hover = float(value)
        self.update()

    def _animate_hover(self, target):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover)
        self._hover_animation.setEndValue(target)
        self._hover_animation.start()

    def enterEvent(self, event):
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)

        if self.isChecked():
            gradient = QLinearGradient(rect.topLeft(), rect.topRight())
            if self.command:
                gradient.setColorAt(0.0, QColor(COLORS["cyan"]))
                gradient.setColorAt(1.0, QColor(COLORS["green"]))
            else:
                gradient.setColorAt(0.0, QColor(COLORS["accent"]))
                gradient.setColorAt(1.0, QColor(COLORS["blue"]))
            painter.setBrush(gradient)
            pen_color = QColor(COLORS["cyan"])
        else:
            background = QColor(COLORS["surface_hover"] if self._hover else COLORS["surface_soft"])
            painter.setBrush(background)
            pen_color = QColor(COLORS["accent"] if self._hover else COLORS["border"])

        painter.setPen(QPen(pen_color, 1.0 + self._hover))
        painter.drawRoundedRect(rect, 17, 17)

        if self._hover and not self.isChecked():
            glow = QColor(COLORS["cyan"])
            glow.setAlpha(int(24 * self._hover))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawRoundedRect(rect.adjusted(3, 3, -3, -3), 14, 14)

        painter.setPen(QColor("white") if self.isChecked() else QColor(COLORS["text"]))
        font = QFont("Outfit")
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, self.text())


class AnimatedTrashButton(QPushButton):
    def __init__(self, parent=None):
        super().__init__("", parent)
        self.setObjectName("trashButton")
        self.setFixedSize(34, 34)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Supprimer")
        self._open_amount = 0.0
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(520)
        self._anim.setStartValue(0.0)
        self._anim.setEndValue(1.0)
        self._anim.setLoopCount(-1)
        self._anim.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._anim.valueChanged.connect(safe_slot(self, self._set_open_amount))

    def _set_open_amount(self, value):
        self._open_amount = float(value)
        self.update()

    def enterEvent(self, event):
        self._anim.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._anim.stop()
        self._open_amount = 0.0
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self._open_amount = 1.0
        self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        self._open_amount = 0.4 if self.underMouse() else 0.0
        self.update()
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        accent = QColor(COLORS["accent"] if self.underMouse() else COLORS["muted"])
        accent.setAlpha(235)

        cx = self.width() / 2
        top = 10.0
        lid_shift = -2.0 * self._open_amount
        lid_angle = -8.0 * self._open_amount

        painter.save()
        painter.translate(cx, top + lid_shift)
        painter.rotate(lid_angle)
        painter.setPen(QPen(accent, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(-8, 0), QPointF(8, 0))
        painter.drawLine(QPointF(-3, -3), QPointF(3, -3))
        painter.restore()

        body = QRectF(cx - 7.5, 13.0, 15.0, 13.5)
        painter.setPen(QPen(accent, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(body, 2.2, 2.2)
        painter.drawLine(QPointF(cx - 3.2, 16.0), QPointF(cx - 3.2, 24.0))
        painter.drawLine(QPointF(cx + 3.2, 16.0), QPointF(cx + 3.2, 24.0))


class HistoryConversationRow(QWidget):
    """Ligne d'historique dont la corbeille apparaît seulement au survol."""

    def __init__(self, title, tooltip, delete_callback, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(42)
        self.setStyleSheet("background: transparent; border: none;")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 5, 4)
        layout.setSpacing(5)

        self.label = QLabel(title)
        self.label.setObjectName("historyItemLabel")
        self.label.setToolTip(tooltip)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.label.setStyleSheet(
            f"color: {COLORS['muted']}; background: transparent; "
            "border: none; font-size: 13px; font-weight: 600;"
        )

        self.trash = AnimatedTrashButton()
        self.trash.setFixedSize(28, 28)
        self.trash.setToolTip("Supprimer uniquement cette conversation")
        self.trash.clicked.connect(delete_callback)

        self.trash_opacity = QGraphicsOpacityEffect(self.trash)
        self.trash_opacity.setOpacity(0.0)
        self.trash.setGraphicsEffect(self.trash_opacity)
        self.trash.setEnabled(False)
        self.trash_animation = QPropertyAnimation(self.trash_opacity, b"opacity", self)
        self.trash_animation.setDuration(180)
        self.trash_animation.setEasingCurve(QEasingCurve.Type.OutCubic)

        layout.addWidget(self.label, 1)
        layout.addWidget(self.trash, 0)

    def _animate_trash(self, opacity):
        self.trash_animation.stop()
        self.trash_animation.setStartValue(self.trash_opacity.opacity())
        self.trash_animation.setEndValue(opacity)
        self.trash_animation.start()

    def enterEvent(self, event):
        self.trash.setEnabled(True)
        self._animate_trash(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_trash(0.0)
        self.trash.setEnabled(False)
        super().leaveEvent(event)


class ThemedDeleteDialog(QDialog):
    """Confirmation de suppression intégrée au thème iArtios."""

    def __init__(self, detail="", clear_all=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confirmer la suppression")
        self.setModal(True)
        self.setFixedWidth(430)
        self.setObjectName("deleteDialog")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 24, 26, 22)
        layout.setSpacing(14)

        icon = QLabel("⌫")
        icon.setObjectName("deleteDialogIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(46, 46)

        title = QLabel("Vider tout l’historique ?" if clear_all else "Supprimer cette conversation ?")
        title.setObjectName("deleteDialogTitle")

        description = QLabel(
            "Cette action supprimera toutes les conversations affichées."
            if clear_all
            else (detail or "Cette conversation sera supprimée de l’historique.")
        )
        description.setObjectName("deleteDialogDescription")
        description.setWordWrap(True)

        header = QHBoxLayout()
        header.setSpacing(14)
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        copy = QVBoxLayout()
        copy.setSpacing(5)
        copy.addWidget(title)
        copy.addWidget(description)
        header.addLayout(copy, 1)
        layout.addLayout(header)

        buttons = QHBoxLayout()
        buttons.addStretch()
        cancel = QPushButton("Annuler")
        cancel.setObjectName("softButton")
        cancel.clicked.connect(self.reject)
        remove = QPushButton("Tout supprimer" if clear_all else "Supprimer")
        remove.setObjectName("deleteConfirmButton")
        remove.clicked.connect(self.accept)
        buttons.addWidget(cancel)
        buttons.addWidget(remove)
        layout.addLayout(buttons)

        self.setStyleSheet(f"""
            QDialog#deleteDialog {{
                background-color: {COLORS['surface']};
                border: 1px solid {COLORS['border']};
                border-radius: 22px;
            }}
            QLabel#deleteDialogIcon {{
                color: {COLORS['danger']};
                background-color: {COLORS['surface_soft']};
                border: 1px solid {COLORS['border']};
                border-radius: 14px;
                font-size: 23px;
                font-weight: 800;
            }}
            QLabel#deleteDialogTitle {{
                color: {COLORS['text']};
                font-size: 18px;
                font-weight: 750;
                background: transparent;
            }}
            QLabel#deleteDialogDescription {{
                color: {COLORS['muted']};
                font-size: 13px;
                background: transparent;
            }}
            QPushButton#deleteConfirmButton {{
                color: white;
                background-color: {COLORS['danger']};
                border: none;
                border-radius: 13px;
                padding: 11px 18px;
                font-size: 13px;
                font-weight: 700;
            }}
            QPushButton#deleteConfirmButton:hover {{
                border: 1px solid {COLORS['text']};
            }}
        """)

class LottieWidget(QWidget):
    """Petit lecteur Lottie natif : JSON -> SVG -> peinture Qt."""

    finished = pyqtSignal()

    def __init__(self, filename, size=None, max_fps=30, parent=None, loop=True):
        super().__init__(parent)
        self.asset_path = ASSET_DIR / filename
        self.animation = parse_tgs(str(self.asset_path))
        self.frame = int(self.animation.in_point)
        self.first_frame = int(self.animation.in_point)
        self.last_frame = max(self.first_frame + 1, int(self.animation.out_point))
        self.source_fps = max(1, int(self.animation.frame_rate))
        self.playback_fps = min(self.source_fps, max_fps)
        self.frame_step = max(1, round(self.source_fps / self.playback_fps))
        self.svg_bytes = b""
        self.loop = loop
        self._finished_once = False

        if size:
            self.setFixedSize(size, size)
        else:
            self.setMinimumSize(180, 220)
            self.setSizePolicy(
                QSizePolicy.Policy.Expanding,
                QSizePolicy.Policy.Expanding
            )

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self)
        self.timer.setInterval(round(1000 / self.playback_fps))
        self.timer.timeout.connect(safe_timer_call(self, self._next_frame))
        self._render_frame()

    def _render_frame(self):
        try:
            output = io.BytesIO()
            export_svg(self.animation, output, self.frame, pretty=False)
            self.svg_bytes = output.getvalue()
            self.update()
        except Exception:
            log_debug(f"Lottie render error ({self.asset_path}):\n{traceback.format_exc()}")
            self.svg_bytes = b""
            if hasattr(self, "timer"):
                self.timer.stop()

    def _next_frame(self):
        self.frame += self.frame_step
        if self.frame >= self.last_frame:
            if not self.loop:
                self.frame = self.last_frame - 1
                self._render_frame()
                self.timer.stop()
                if not self._finished_once:
                    self._finished_once = True
                    self.finished.emit()
                return
            self.frame = self.first_frame
        self._render_frame()

    def paintEvent(self, event):
        if not self.svg_bytes:
            return

        renderer = QSvgRenderer(self.svg_bytes)
        source = renderer.viewBoxF()
        if source.isEmpty():
            return

        target = self._target_rect_for_source(source)

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, target)

    def _target_rect_for_source(self, source):
        scale = min(self.width() / source.width(), self.height() / source.height())
        width = source.width() * scale
        height = source.height() * scale
        return QRectF(
            (self.width() - width) / 2,
            (self.height() - height) / 2,
            width,
            height
        )

    def visual_rect(self):
        if not self.svg_bytes:
            return QRectF(self.rect())

        renderer = QSvgRenderer(self.svg_bytes)
        source = renderer.viewBoxF()
        if source.isEmpty():
            return QRectF(self.rect())

        return self._target_rect_for_source(source)

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)


class ProcessLogoLane(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("processLane")
        self.setFixedHeight(54)
        self.phase = 0.0
        self.logo = LottieWidget("newlogo.json", 42, parent=self)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._tick))

    def start(self):
        self.phase = 0.0
        self.logo.show()
        self.logo.timer.start()
        self.timer.start()
        self._position_logo()

    def stop(self):
        self.timer.stop()
        self.logo.timer.stop()
        self.logo.hide()
        self.update()

    def _tick(self):
        self.phase = (self.phase + 0.012) % 1.0
        self._position_logo()
        self.update()

    def _position_logo(self):
        span = max(0, self.width() - self.logo.width() - 16)
        x = 8 + int(span * (0.5 - 0.5 * math.cos(self.phase * math.tau)))
        y = (self.height() - self.logo.height()) // 2
        self.logo.move(x, y)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._position_logo()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(7, 15, -7, -15)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(COLORS["surface"]))
        painter.drawRoundedRect(rect, 12, 12)

        progress_width = max(28.0, rect.width() * 0.24)
        x = rect.left() + (rect.width() - progress_width) * self.phase
        gradient = QLinearGradient(QPointF(x, rect.top()), QPointF(x + progress_width, rect.top()))
        gradient.setColorAt(0.0, QColor(14, 165, 233, 0))
        gradient.setColorAt(0.48, QColor(COLORS["cyan"]))
        gradient.setColorAt(1.0, QColor(34, 197, 94, 0))
        painter.setBrush(gradient)
        painter.drawRoundedRect(QRectF(x, rect.top(), progress_width, rect.height()), 12, 12)


class ProcessingStrip(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("processStrip")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._step = 0
        self._texts = [
            "iArtios prépare la commande",
            "Ouverture et exécution en cours",
            "iArtios écrit la réponse",
        ]

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)

        self.lane = ProcessLogoLane()
        self.lane.setMinimumWidth(190)
        layout.addWidget(self.lane, 2)

        text_box = QVBoxLayout()
        text_box.setSpacing(2)
        self.title = QLabel("Processus en cours")
        self.title.setObjectName("processTitle")
        self.meta = QLabel(self._texts[0])
        self.meta.setObjectName("processMeta")
        text_box.addWidget(self.title)
        text_box.addWidget(self.meta)
        layout.addLayout(text_box, 3)

        self.text_timer = QTimer(self)
        self.text_timer.setInterval(900)
        self.text_timer.timeout.connect(safe_timer_call(self, self._next_text))
        self.hide()

    def start(self):
        self._step = 0
        self.meta.setText(self._texts[0])
        self.show()
        self.lane.start()
        self.text_timer.start()

    def stop(self):
        self.text_timer.stop()
        self.lane.stop()
        self.hide()

    def _next_text(self):
        self._step = (self._step + 1) % len(self._texts)
        self.meta.setText(self._texts[self._step])


class UiSounds:
    def __init__(self, parent=None):
        self.parent = parent
        self._typing_process = None

    def _play_file(self, filename):
        path = ASSET_DIR / filename
        if not path.exists() or sys.platform != "darwin":
            return None
        try:
            return subprocess.Popen(
                ["afplay", str(path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
        except Exception as exc:
            log_debug(f"Audio playback error ({filename}): {exc}")
            return None

    def play_send(self):
        self._play_file("envoi.mp3")

    def play_typing(self):
        self.stop_typing()
        self._typing_process = self._play_file("typing.mp3")

    def stop_typing(self):
        process = self._typing_process
        self._typing_process = None
        if process is None or process.poll() is not None:
            return
        try:
            process.terminate()
        except Exception:
            pass


class FlyingLettersTitle(QWidget):
    """Titre façon hero iArtios : texte en dégradé animé + reveal doux."""

    def __init__(self, text, parent=None, font_size=46, min_width=420, align="center"):
        super().__init__(parent)
        self.font_size = font_size
        self.min_title_width = min_width
        self.align = align
        self.text = text
        self.lines = text.splitlines()
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._tick))
        self.has_played = False
        self._sync_size()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAutoFillBackground(False)
        self.setAccessibleName(text)

    def _sync_size(self):
        self.setFixedHeight(max(self.font_size + 12, len(self.lines) * round(self.font_size * 1.12)))
        self.setMinimumWidth(self.min_title_width)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def setText(self, text):
        self.text = text
        self.lines = text.splitlines()
        self.setAccessibleName(text)
        self._sync_size()
        self.restart()

    def restart(self):
        self.clock.start()
        self.timer.start()
        self.has_played = True
        self.update()

    def _tick(self):
        self.update()

    @staticmethod
    def _ease_out_cubic(value):
        value = max(0.0, min(1.0, value))
        return 1 - pow(1 - value, 3)

    @staticmethod
    def _mix(first, second, ratio):
        ratio = max(0.0, min(1.0, ratio))
        return QColor(
            round(first.red() + (second.red() - first.red()) * ratio),
            round(first.green() + (second.green() - first.green()) * ratio),
            round(first.blue() + (second.blue() - first.blue()) * ratio),
            round(first.alpha() + (second.alpha() - first.alpha()) * ratio)
        )

    def _gradient_color(self, progress):
        first = QColor("#EFF6FF") if COLORS["background"] == DARK_COLORS["background"] else QColor("#0B2A5B")
        stops = (
            (0.00, first),
            (0.28, QColor("#075985")),
            (0.48, QColor("#0EA5E9")),
            (0.62, QColor("#38BDF8")),
            (1.00, QColor("#22C55E")),
        )
        progress = progress % 1.0
        for (start, start_color), (end, end_color) in zip(stops, stops[1:]):
            if progress <= end:
                return self._mix(start_color, end_color, (progress - start) / max(0.001, end - start))
        return stops[-1][1]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Outfit")
        font.setWeight(QFont.Weight.Black)
        font.setPixelSize(self.font_size)
        font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0)

        metrics = QFontMetricsF(font)
        available_width = max(1, self.width())
        natural_width = max((metrics.horizontalAdvance(line) for line in self.lines if line), default=0)
        if natural_width > available_width:
            font.setPixelSize(max(22, round(self.font_size * available_width / natural_width)))
            metrics = QFontMetricsF(font)

        painter.setFont(font)
        line_height = metrics.height() * 0.95
        total_height = line_height * len(self.lines)
        first_baseline = (self.height() - total_height) / 2 + metrics.ascent()
        elapsed = self.clock.elapsed() if self.clock.isValid() else 9999
        shine_phase = (elapsed % 6500) / 6500

        for line_index, line in enumerate(self.lines):
            rendered_width = metrics.horizontalAdvance(line)
            if self.align == "left":
                x = 0.0
            else:
                x = max(0.0, (available_width - rendered_width) / 2)
            baseline = first_baseline + line_index * line_height
            progress = self._ease_out_cubic((elapsed - line_index * 160) / 920)
            y_offset = 30 * (1 - progress)
            scale = 0.96 + 0.04 * progress
            line_center = QPointF(x + rendered_width / 2, baseline - metrics.ascent() / 2)

            painter.save()
            painter.setOpacity(progress)
            painter.translate(line_center.x(), line_center.y() + y_offset)
            painter.scale(scale, scale)
            painter.translate(-rendered_width / 2, metrics.ascent() / 2)

            cursor_x = 0.0
            character_count = max(1, len(line) - 1)
            for character_index, character in enumerate(line):
                color_progress = character_index / character_count
                painter.setPen(self._gradient_color(color_progress + shine_phase * 0.18))
                painter.drawText(QPointF(cursor_x, 0), character)
                cursor_x += metrics.horizontalAdvance(character)
            painter.restore()

        painter.setOpacity(1.0)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.has_played:
            self.restart()
        else:
            self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)


class BrandWordWidget(QWidget):
    """Wordmark iArtios fidèle au site : iA en dégradé, rtios en texte."""

    def __init__(self, text_size=20, parent=None):
        super().__init__(parent)
        self.text_size = text_size
        font = QFont("Outfit", text_size)
        font.setWeight(QFont.Weight.Black)
        metrics = QFontMetricsF(font)
        self.setFixedSize(
            round(metrics.horizontalAdvance("iArtios") + 4),
            round(metrics.height() + 8)
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Outfit", self.text_size)
        font.setWeight(QFont.Weight.Black)
        metrics = QFontMetricsF(font)
        baseline = metrics.ascent() + 1

        ia_path = QPainterPath()
        ia_path.addText(QPointF(0, baseline), font, "iA")
        ia_width = metrics.horizontalAdvance("iA")
        gradient = QLinearGradient(0, 0, ia_width, 0)
        gradient.setColorAt(0.00, QColor("#075985"))
        gradient.setColorAt(0.34, QColor("#0EA5E9"))
        gradient.setColorAt(0.58, QColor("#38BDF8"))
        gradient.setColorAt(0.78, QColor("#22C55E"))
        gradient.setColorAt(1.00, QColor("#F4C542"))
        painter.fillPath(ia_path, gradient)

        painter.setFont(font)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(QPointF(ia_width, baseline), "rtios")

        underline = QLinearGradient(0, 0, ia_width, 0)
        underline.setColorAt(0, QColor("#F4C542"))
        underline.setColorAt(0.55, QColor("#22C55E"))
        underline.setColorAt(1, QColor(56, 189, 248, 35))
        painter.fillRect(QRectF(1, baseline + 3, ia_width * 0.92, 2), underline)


class AuthBrandFooter(QWidget):
    """Signature animée iArtios affichée sous la connexion."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(82)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 2, 0, 2)
        layout.setSpacing(0)

        brand_row = QHBoxLayout()
        brand_row.setContentsMargins(0, 0, 0, 0)
        brand_row.setSpacing(7)
        brand_row.addStretch()
        brand_row.addWidget(LottieWidget("newlogo.json", 34))
        brand_row.addWidget(FlyingLettersTitle("iArtios", font_size=25, min_width=105))
        brand_row.addStretch()
        layout.addLayout(brand_row)

        phrase = QLabel("L'intelligence qui agit, pas seulement qui répond.")
        phrase.setObjectName("subtitle")
        phrase.setAlignment(Qt.AlignmentFlag.AlignCenter)
        phrase.setStyleSheet("font-size: 13px; font-weight: 500; letter-spacing: 0.2px;")
        layout.addWidget(phrase)


class SlidingModesRibbon(QWidget):
    """Bande défilante inspirée de intent-ribbon du site iArtios."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(50)
        self.offset = 0.0
        self.speed = 0.75
        self.items = ["Mode Discussion", "Mode Commande"] * 8
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._advance))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _advance(self):
        self.offset += self.speed
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Outfit")
        font.setPixelSize(16)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        gap = 42.0
        widths = [metrics.horizontalAdvance(item) + gap for item in self.items]
        loop_width = sum(widths[:4])
        x = -(self.offset % max(1.0, loop_width))
        center_y = self.height() / 2 + metrics.ascent() / 2 - 2
        index = 0
        while x < self.width() + 180:
            item = self.items[index % len(self.items)]
            width = widths[index % len(widths)]
            color = QColor(COLORS["cyan"] if index % 2 == 0 else COLORS["green"])
            color.setAlpha(205)
            painter.setPen(color)
            painter.drawText(QPointF(x, center_y), item)
            dot_x = x + metrics.horizontalAdvance(item) + gap / 2
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(COLORS["accent"]))
            painter.drawEllipse(QPointF(dot_x, self.height() / 2), 3, 3)
            x += width
            index += 1


class ProofModesWidget(QWidget):
    """Deux modes avec point lumineux et trait animé, comme hero-proof-list."""
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(62)
        self.phase = 0.0
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._advance))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _advance(self):
        self.phase = (self.phase + 0.012) % 1.0
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Outfit")
        font.setPixelSize(16)
        font.setWeight(QFont.Weight.Bold)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        items = ["Mode Discussion", "Mode Commande"]
        item_width = min(220.0, max(150.0, (self.width() - 24) / 2))
        total_width = item_width * 2 + 18
        start_x = max(0.0, (self.width() - total_width) / 2)

        for index, text in enumerate(items):
            left = start_x + index * (item_width + 18)
            dot_center = QPointF(left + 11, 27)
            glow = QColor(COLORS["green"])
            glow.setAlpha(55)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(dot_center, 9, 9)
            painter.setBrush(QColor(COLORS["green"]))
            painter.drawEllipse(dot_center, 5.5, 5.5)

            painter.setPen(QColor(COLORS["text"]))
            painter.drawText(QPointF(left + 30, 27 + metrics.ascent() / 2 - 2), text)

            line_left = left + 24
            line_width = item_width - 32
            base = QColor(COLORS["accent"])
            base.setAlpha(48)
            painter.setPen(QPen(base, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(line_left, 49), QPointF(line_left + line_width, 49))

            wave = (math.sin((self.phase * math.tau) + index * 1.35) + 1) / 2
            active_width = line_width * (0.18 + 0.82 * wave)
            gradient = QLinearGradient(line_left, 49, line_left + active_width, 49)
            gradient.setColorAt(0.0, QColor(COLORS["accent"]))
            gradient.setColorAt(0.55, QColor(COLORS["cyan"]))
            gradient.setColorAt(1.0, QColor(COLORS["green"]))
            painter.setPen(QPen(gradient, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(QPointF(line_left, 49), QPointF(line_left + active_width, 49))


class ModernAuthTitle(QWidget):
    """Titre auth moderne : reveal global calme, sans animation lettre par lettre."""
    def __init__(self, text, parent=None, font_size=43):
        super().__init__(parent)
        self.text = text
        self.lines = text.splitlines()
        self.font_size = font_size
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._tick))
        self.setFixedHeight(len(self.lines) * 49 + 18)
        self.setMinimumWidth(430)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def restart(self):
        self.clock.start()
        self.timer.start()
        self.update()

    def _tick(self):
        if self.clock.elapsed() >= 1050:
            self.timer.stop()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self.restart()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        elapsed = self.clock.elapsed() if self.clock.isValid() else 1050
        progress = min(1.0, max(0.0, elapsed / 760.0))
        eased = 1 - pow(1 - progress, 3)

        font = QFont("Outfit")
        font.setPixelSize(self.font_size)
        font.setWeight(QFont.Weight.Black)
        painter.setFont(font)
        metrics = QFontMetricsF(font)
        line_height = 48
        total_height = line_height * len(self.lines)
        baseline = (self.height() - total_height) / 2 + metrics.ascent()

        gradient = QLinearGradient(0, 0, self.width(), 0)
        gradient.setColorAt(0.0, QColor(COLORS["text"]))
        gradient.setColorAt(0.62, QColor(COLORS["accent"]))
        gradient.setColorAt(1.0, QColor(COLORS["green"]))
        painter.setPen(QPen(QBrush(gradient), 1))
        painter.setOpacity(eased)
        y_shift = 12 * (1 - eased)
        for index, line in enumerate(self.lines):
            width = metrics.horizontalAdvance(line)
            x = max(0.0, (self.width() - width) / 2)
            painter.drawText(QPointF(x, baseline + index * line_height + y_shift), line)

        accent_width = min(96.0, self.width() * 0.22) * eased
        accent_x = (self.width() - accent_width) / 2
        accent_y = self.height() - 5
        painter.setOpacity(0.9 * eased)
        painter.setPen(QPen(QBrush(gradient), 3, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(accent_x, accent_y), QPointF(accent_x + accent_width, accent_y))


class AuthHero(QFrame):
    def __init__(self, mode="login"):
        super().__init__()
        self.setObjectName("authHero")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setMinimumWidth(470)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 18, 12)
        layout.setSpacing(4)

        is_register = mode == "register"
        eyebrow = QLabel("BIENVENUE" if is_register else "AGENT IA")
        eyebrow.setObjectName("eyebrow")
        eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = ModernAuthTitle(
            "Une nouvelle façon\nd'interagir."
            if is_register
            else "Retrouvez votre\nassistant IA."
        )
        self.title = title

        copy = QLabel(
            (
                "Créez votre compte et découvrez une nouvelle façon d'interagir avec votre ordinateur."
            )
            if is_register
            else (
                "Connectez-vous pour retrouver votre assistant IA."
            )
        )
        copy.setObjectName("heroCopy")
        copy.setText(
            f'<div style="line-height:130%;">{copy.text().replace(chr(10), "<br>")}</div>'
        )
        copy.setTextFormat(Qt.TextFormat.RichText)
        copy.setWordWrap(True)
        copy.setAlignment(Qt.AlignmentFlag.AlignCenter)

        robot = LottieWidget("robot.json")
        robot.setMinimumSize(680, 600)
        robot.setMaximumSize(980, 820)
        robot.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.robot = robot

        status = QLabel(
            "●  Discussion ou commande, vous choisissez"
            if is_register
            else "●  Votre espace vous attend"
        )
        status.setObjectName("liveStatus")
        status.setAlignment(Qt.AlignmentFlag.AlignCenter)

        layout.addWidget(eyebrow)
        layout.addWidget(title)
        layout.addWidget(robot, 10, Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(copy)
        layout.addWidget(status)


def make_logo(icon_size=26, text_size=20):
    container = QWidget()
    layout = QHBoxLayout()
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(9)
    icon = LottieWidget("newlogo.json", icon_size)
    text = BrandWordWidget(text_size)
    layout.addWidget(icon)
    layout.addWidget(text)
    layout.addStretch()
    container.setLayout(layout)
    return container


def make_lottie_icon(filename, size=18):
    animation = parse_tgs(str(ASSET_DIR / filename))
    output = io.BytesIO()
    export_svg(animation, output, int(animation.in_point), pretty=False)
    pixmap = QPixmap()
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(output.getvalue()).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return QIcon(pixmap)


class ThemeToggleButton(QPushButton):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.mode = "dark"
        self._hovered = False
        self._orb_progress = 1.0
        self._orb_animation = QVariantAnimation(self)
        self._orb_animation.setDuration(260)
        self._orb_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._orb_animation.valueChanged.connect(safe_slot(self, self._set_orb_progress))
        self.setObjectName("themeToggle")
        self.setFixedSize(88, 44)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clicked.connect(app_window.toggle_theme)

    def set_theme_mode(self, mode):
        target = 1.0 if mode == "dark" else 0.0
        self.mode = mode
        self._orb_animation.stop()
        self._orb_animation.setStartValue(self._orb_progress)
        self._orb_animation.setEndValue(target)
        self._orb_animation.start()

    def _set_orb_progress(self, value):
        self._orb_progress = float(value)
        self.update()

    def _draw_sun(self, painter, center, color):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(center, 4.8, 4.8)
        ray_pen = QPen(color, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        painter.setPen(ray_pen)
        for angle in range(0, 360, 45):
            rad = math.radians(angle)
            inner = QPointF(center.x() + math.cos(rad) * 7.2, center.y() + math.sin(rad) * 7.2)
            outer = QPointF(center.x() + math.cos(rad) * 10.0, center.y() + math.sin(rad) * 10.0)
            painter.drawLine(inner, outer)

    def _draw_moon(self, painter, center, color):
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawEllipse(center, 7.2, 7.2)
        cut = QColor("#38BDF8") if self.mode == "dark" else QColor("#F8FCFF")
        painter.setBrush(cut)
        painter.drawEllipse(QPointF(center.x() + 4.0, center.y() - 2.0), 6.2, 6.2)

    def enterEvent(self, event):
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        track_gradient = QLinearGradient(rect.topLeft(), rect.bottomRight())
        if self.mode == "dark":
            track_gradient.setColorAt(0.0, QColor("#07182D"))
            track_gradient.setColorAt(1.0, QColor("#0B2440"))
        else:
            track_gradient.setColorAt(0.0, QColor("#FFFFFF"))
            track_gradient.setColorAt(1.0, QColor("#F0F9FF"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(track_gradient)
        painter.drawRoundedRect(rect, 21, 21)

        top_sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        top_sheen.setColorAt(0.0, QColor(255, 255, 255, 55 if self.mode == "dark" else 100))
        top_sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setBrush(top_sheen)
        painter.drawRoundedRect(rect, 21, 21)

        border = QColor(239, 246, 255, 76) if self.mode == "dark" else QColor(14, 165, 233, 70)
        if self._hovered:
            border = QColor(56, 189, 248, 145)
        painter.setPen(QPen(border, 1.5))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(rect.adjusted(0.75, 0.75, -0.75, -0.75), 21, 21)

        left_center = QPointF(22, 22)
        right_center = QPointF(66, 22)
        inactive_sun = QColor(244, 197, 66, 130) if self.mode == "dark" else QColor(255, 255, 255, 230)
        inactive_moon = QColor(255, 255, 255, 210) if self.mode == "dark" else QColor(7, 89, 133, 120)
        self._draw_sun(painter, left_center, inactive_sun)
        self._draw_moon(painter, right_center, inactive_moon)

        orb_x = 6 + 44 * self._orb_progress
        orb_rect = QRectF(orb_x, 6, 32, 32)
        shadow_color = QColor(14, 165, 233, 44 if self.mode == "light" else 70)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow_color)
        painter.drawEllipse(orb_rect.adjusted(-1.5, 2.0, 1.5, 3.0))

        orb_gradient = QLinearGradient(orb_rect.topLeft(), orb_rect.bottomRight())
        if self.mode == "light":
            orb_gradient.setColorAt(0.00, QColor("#F4C542"))
            orb_gradient.setColorAt(0.62, QColor("#22C55E"))
            orb_gradient.setColorAt(1.00, QColor("#0EA5E9"))
        else:
            orb_gradient.setColorAt(0.00, QColor("#0EA5E9"))
            orb_gradient.setColorAt(0.50, QColor("#38BDF8"))
            orb_gradient.setColorAt(1.00, QColor("#22C55E"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(orb_gradient)
        painter.drawEllipse(orb_rect)

        highlight = QLinearGradient(orb_rect.topLeft(), orb_rect.center())
        highlight.setColorAt(0.0, QColor(255, 255, 255, 235))
        highlight.setColorAt(0.32, QColor(255, 255, 255, 0))
        painter.setBrush(highlight)
        painter.drawEllipse(orb_rect)

        active_color = QColor(255, 255, 255)
        active_center = orb_rect.center()
        if self._orb_progress < 0.5:
            self._draw_sun(painter, active_center, active_color)
        else:
            self._draw_moon(painter, active_center, active_color)


def make_theme_button(app_window):
    button = ThemeToggleButton(app_window)
    app_window.register_theme_button(button)
    return button


class AgentWorker(QThread):
    """
    Execute traiter_commande() dans un thread separe pour que l'interface
    ne se fige pas pendant qu'Ollama reflechit ou qu'un outil (ex: meteo)
    fait une requete reseau.
    """
    termine = pyqtSignal(str, object, str, int)  # message, resultat, texte_original, command_id

    def __init__(self, texte, historique_snapshot, interaction_mode="auto", command_id=0):
        super().__init__()
        self.texte = texte
        self.historique_snapshot = historique_snapshot
        self.interaction_mode = interaction_mode
        self.command_id = command_id

    def run(self):
        try:
            message, resultat = traiter_commande(
                self.texte,
                confirm_callback=None,
                historique=self.historique_snapshot,
                mode=self.interaction_mode
            )
        except Exception:
            log_debug(f"Agent worker error:\n{traceback.format_exc()}")
            message = "Oups, l'agent a rencontré une erreur interne."
            resultat = "La commande a été arrêtée proprement au lieu de bloquer l'interface."
        self.termine.emit(message, resultat, self.texte, self.command_id)


class VoiceDictationWorker(QThread):
    transcribed = pyqtSignal(str)
    failed = pyqtSignal(str)
    level_changed = pyqtSignal(float)

    def __init__(self):
        super().__init__()
        self._stop_requested = False

    def run(self):
        try:
            import speech_recognition as sr
            import sounddevice as sd
            import numpy as np
        except ImportError:
            self.failed.emit(
                "Dictée vocale indisponible. Installez : pip install SpeechRecognition sounddevice"
            )
            return

        recognizer = sr.Recognizer()
        recognizer.operation_timeout = 5
        try:
            device_index = None
            try:
                input_device = sd.query_devices(kind="input")
            except Exception:
                devices = sd.query_devices()
                input_device = None
                for index, device in enumerate(devices):
                    if int(device.get("max_input_channels", 0)) > 0:
                        device_index = index
                        input_device = device
                        break
                if device_index is None:
                    self.failed.emit("Aucun micro détecté. Vérifie l'autorisation micro de l'application.")
                    return
            sample_rate = int(float((input_device or {}).get("default_samplerate", 44100)))

            chunks = []
            callback_count = 0
            latest_peak = 0.0

            def audio_callback(indata, frames, time_info, status):
                nonlocal callback_count, latest_peak
                del frames, time_info, status
                chunks.append(indata.copy())
                callback_count += 1
                latest_peak = float(np.max(np.abs(indata))) if indata.size else 0.0
                if callback_count % 3 == 0:
                    self.level_changed.emit(min(1.0, latest_peak / 9000.0))

            with sd.InputStream(
                samplerate=sample_rate,
                channels=1,
                dtype="int16",
                device=device_index,
                callback=audio_callback
            ):
                elapsed_ms = 0
                max_ms = 12000
                min_ms = 1200
                silence_ms = 0
                heard_voice = False
                while not self._stop_requested and elapsed_ms < max_ms:
                    self.msleep(50)
                    elapsed_ms += 50
                    if latest_peak > 160:
                        heard_voice = True
                        silence_ms = 0
                    elif heard_voice and elapsed_ms > min_ms:
                        silence_ms += 50
                        if silence_ms >= 1500:
                            break

            self.level_changed.emit(0.0)
            if not chunks:
                self.failed.emit("Je n'ai pas capté de son.")
                return
            recording = np.concatenate(chunks, axis=0)
            if recording.ndim > 1:
                recording = recording[:, 0]
            active = np.where(np.abs(recording) > 110)[0]
            if active.size:
                pad = int(sample_rate * 0.35)
                start = max(0, int(active[0]) - pad)
                end = min(len(recording), int(active[-1]) + pad)
                recording = recording[start:end]
            peak = int(np.max(np.abs(recording))) if recording.size else 0
            log_debug(
                f"Voice capture: rate={sample_rate}, duration={len(recording) / sample_rate:.2f}s, peak={peak}"
            )
            audio_bytes = np.ascontiguousarray(recording, dtype=np.int16).tobytes()
        except Exception as e:
            self.failed.emit(f"Impossible d'accéder au micro : {e}")
            return

        try:
            audio = sr.AudioData(audio_bytes, sample_rate, 2)
            text = recognizer.recognize_google(audio, language="fr-FR").strip()
        except sr.UnknownValueError:
            self.failed.emit("Je n'ai pas bien entendu. Réessaie en parlant un peu plus près.")
            return
        except sr.RequestError:
            self.failed.emit("La dictée vocale a besoin d'internet pour transcrire avec Google.")
            return
        except Exception as e:
            self.failed.emit(f"Transcription impossible : {e}")
            return

        if text:
            self.transcribed.emit(text)
        else:
            self.failed.emit("Je n'ai pas capté de texte.")

    def stop(self):
        self._stop_requested = True


class VoiceWaveform(QWidget):
    def __init__(self):
        super().__init__()
        self._level = 0.0
        self._phase = 0
        self.setFixedSize(92, 34)
        self.setVisible(False)

        self._timer = QTimer(self)
        self._timer.timeout.connect(safe_timer_call(self, self._tick))
        self._timer.start(70)

    def set_level(self, level):
        self._level = max(0.0, min(1.0, float(level or 0.0)))
        self.update()

    def _tick(self):
        self._phase = (self._phase + 1) % 1000
        if self.isVisible():
            self._level = max(0.0, self._level * 0.88)
            self.update()

    def paintEvent(self, event):
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        rect = self.rect()
        center_y = rect.height() / 2
        bars = 11
        gap = 4
        bar_w = 4
        total_w = bars * bar_w + (bars - 1) * gap
        start_x = (rect.width() - total_w) / 2

        base = 0.18 + self._level * 0.82
        for i in range(bars):
            wave = (math.sin((self._phase * 0.35) + i * 0.9) + 1) / 2
            height = 6 + (rect.height() - 8) * base * (0.35 + wave * 0.65)
            x = start_x + i * (bar_w + gap)
            y = center_y - height / 2

            color = QColor(COLORS["cyan"])
            if i % 3 == 1:
                color = QColor(COLORS["accent"])
            elif i % 3 == 2:
                color = QColor(COLORS["success"])
            color.setAlpha(110 + int(120 * base))

            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawRoundedRect(QRectF(x, y, bar_w, height), 2, 2)


class TouchlessKeyboard(QWidget):
    """Clavier virtuel non activant, utilisable avec le clic par immobilité."""

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setObjectName("panel")
        self._shift = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        rows = [
            list("1234567890"),
            list("azertyuiop"),
            list("qsdfghjklm"),
            list("wxcvbn") + ["⌫"],
            ["⇧", "Espace", "Entrée", "Fermer"],
        ]
        for keys in rows:
            row = QHBoxLayout()
            row.setSpacing(5)
            row.addStretch()
            for key in keys:
                label = key.upper() if len(key) == 1 and key.isalpha() else key
                button = QPushButton(label)
                button.setObjectName("softButton")
                button.setFixedHeight(38)
                button.setMinimumWidth(42 if len(key) == 1 else 72)
                button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
                button.clicked.connect(lambda checked=False, value=key: self.press_key(value))
                row.addWidget(button)
            row.addStretch()
            layout.addLayout(row)
        self.setFixedSize(650, 250)

    def show_near_bottom(self):
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.bottom() - self.height() - 14)
        self.show()
        self.raise_()

    def press_key(self, key):
        if key == "Fermer":
            self.hide()
            return
        if key == "⇧":
            self._shift = not self._shift
            return
        try:
            import pyautogui
            if key == "⌫":
                pyautogui.press("backspace", _pause=False)
            elif key == "Espace":
                pyautogui.press("space", _pause=False)
            elif key == "Entrée":
                pyautogui.press("enter", _pause=False)
            else:
                character = key.upper() if self._shift else key
                pyautogui.write(character, interval=0, _pause=False)
                self._shift = False
        except Exception as error:
            log_debug(f"Touchless keyboard error: {error}")


class ConversationView(QWidget):
    """
    Zone de conversation reutilisable (bulles de discussion).
    Utilisee a la fois dans le tableau de bord principal et dans le panneau
    flottant, pour que ce soit TOUJOURS la meme conversation qui s'affiche,
    peu importe ou l'utilisateur regarde.
    """

    def __init__(self, background_color=None):
        super().__init__()
        self.theme_key = (
            "background_deep"
            if background_color == COLORS["background_deep"]
            else "background"
        )
        self.background_color = background_color or COLORS["background"]
        self.setObjectName("conversationRoot")
        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.messages_container = QVBoxLayout()
        self.messages_container.setSpacing(10)
        self.messages_container.setContentsMargins(12, 12, 12, 12)
        self.messages_container.setAlignment(Qt.AlignmentFlag.AlignTop)
        self._scroll_jobs = []
        messages_widget = QWidget()
        self.messages_widget = messages_widget
        messages_widget.setObjectName("messagesCanvas")
        messages_widget.setLayout(self.messages_container)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("conversationScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(messages_widget)
        self.scroll.viewport().setObjectName("conversationViewport")
        self.scroll.verticalScrollBar().rangeChanged.connect(self._on_scroll_range_changed)
        self.apply_theme(COLORS)

        layout.addWidget(self.scroll)
        self.setLayout(layout)

    def apply_theme(self, colors):
        self.background_color = colors[self.theme_key]
        self.setStyleSheet(
            f"QWidget#conversationRoot {{ background-color: {self.background_color}; border: none; }}"
        )
        self.messages_widget.setStyleSheet(
            f"QWidget#messagesCanvas {{ background-color: {self.background_color}; }}"
        )
        self.scroll.setStyleSheet(
            f"QScrollArea#conversationScroll {{ border: none; background-color: {self.background_color}; }}"
            f"QWidget#conversationViewport {{ background-color: {self.background_color}; }}"
        )

    def add_bubble(self, text, is_user, is_typing=False):
        row = QHBoxLayout()
        bubble = MessageBubble(text, is_user=is_user, is_typing=is_typing)
        if is_user:
            row.addStretch()
            row.addWidget(bubble)
        else:
            row.addWidget(bubble)
            row.addStretch()
        row_widget = QWidget()
        row_widget.setLayout(row)
        self.messages_container.addWidget(row_widget)
        self.keep_latest_visible()
        return row_widget

    def mark_latest_user_seen(self):
        for index in range(self.messages_container.count() - 1, -1, -1):
            row_widget = self.messages_container.itemAt(index).widget()
            if row_widget is None:
                continue
            bubble = row_widget.findChild(MessageBubble)
            if bubble is not None and bubble.is_user:
                bubble.set_seen(True)
                return

    def remove_bubble(self, row_widget):
        if row_widget is None:
            return
        self.messages_container.removeWidget(row_widget)
        row_widget.deleteLater()
        self.keep_latest_visible()

    def clear_messages(self):
        while self.messages_container.count():
            item = self.messages_container.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()
        self.keep_latest_visible()

    def keep_latest_visible(self):
        self._scroll_to_bottom()
        for delay in (0, 30, 90, 180):
            safe_single_shot(delay, self, self._scroll_to_bottom)

    def _scroll_to_bottom(self):
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_scroll_range_changed(self, _minimum, maximum):
        """Garde le dernier message visible apres un recalcul du contenu."""
        self.scroll.verticalScrollBar().setValue(maximum)

    def showEvent(self, event):
        super().showEvent(event)
        self.keep_latest_visible()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.keep_latest_visible()


class MessageBubble(QFrame):
    def __init__(self, text, is_user=False, is_typing=False):
        super().__init__()
        self.is_user = is_user
        self.is_typing = is_typing
        self.sent_time = QTime.currentTime().toString("HH:mm")
        if is_typing:
            self.setObjectName("bubbleTyping")
        else:
            self.setObjectName("bubbleUser" if is_user else "bubbleAgent")
        layout = QVBoxLayout()
        layout.setContentsMargins(14, 10, 14, 10)
        label = QLabel(text)
        if is_typing:
            label.setObjectName("bubbleTypingText")
        else:
            label.setObjectName("bubbleTextUser" if is_user else "bubbleTextAgent")
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        label.setCursor(Qt.CursorShape.IBeamCursor)
        layout.addWidget(label)
        self.meta_label = None
        if not is_typing:
            self.meta_label = QLabel(self.sent_time)
            self.meta_label.setObjectName("bubbleMeta")
            self.meta_label.setAlignment(
                Qt.AlignmentFlag.AlignRight if is_user else Qt.AlignmentFlag.AlignLeft
            )
            self.meta_label.setStyleSheet(
                "color: rgba(148, 163, 184, 0.92); font-size: 10px; background: transparent;"
            )
            layout.addWidget(self.meta_label)
        self.setLayout(layout)
        self.setMaximumWidth(320)

    def set_seen(self, seen=True):
        if self.is_user and self.meta_label is not None:
            self.meta_label.setText(f"{self.sent_time} · Vu" if seen else self.sent_time)


class AnimatedPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._glow = 0.0
        self._glow_anim = QPropertyAnimation(self, b"glow", self)
        self._glow_anim.setDuration(1800)
        self._glow_anim.setStartValue(0.0)
        self._glow_anim.setEndValue(1.0)
        self._glow_anim.setLoopCount(-1)
        self._glow_anim.setEasingCurve(QEasingCurve.Type.InOutSine)

    def get_glow(self):
        return self._glow

    def set_glow(self, value):
        self._glow = float(value)
        self.update()

    glow = pyqtProperty(float, get_glow, set_glow)

    def showEvent(self, event):
        super().showEvent(event)
        self._glow_anim.start()

    def hideEvent(self, event):
        self._glow_anim.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        alpha = int(20 + 42 * self._glow)
        glow = QLinearGradient(rect.topLeft(), rect.bottomRight())
        glow.setColorAt(0.0, QColor(14, 165, 233, alpha))
        glow.setColorAt(0.42, QColor(34, 197, 94, max(10, alpha // 2)))
        glow.setColorAt(1.0, QColor(244, 197, 66, 0))
        painter.setPen(QPen(QColor(56, 189, 248, alpha), 1.2))
        painter.setBrush(glow)
        painter.drawRoundedRect(rect, 22, 22)


class AccountPanel(AnimatedPanel):
    def __init__(self):
        super().__init__()
        self.setObjectName("accountPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.user_data = {
            "prenom": "Utilisateur",
            "nom": "",
            "email": "",
            "telephone": "",
        }
        self.user_data.update(load_saved_account())
        self.edit_mode = False

        layout = QGridLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setHorizontalSpacing(16)
        layout.setVerticalSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Compte")
        title.setObjectName("sectionTitle")
        self.subtitle = QLabel("Profil et activité")
        self.subtitle.setObjectName("sectionMeta")
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.edit_btn = QPushButton("Modifier")
        self.edit_btn.setObjectName("softButton")
        self.edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_btn.clicked.connect(self.toggle_edit)
        header.addWidget(self.edit_btn)
        layout.addLayout(header, 0, 0, 1, 2)

        self.profile_card = QFrame()
        self.profile_card.setObjectName("miniCard")
        profile_layout = QGridLayout(self.profile_card)
        profile_layout.setContentsMargins(14, 12, 14, 12)
        profile_layout.setHorizontalSpacing(10)
        profile_layout.setVerticalSpacing(9)
        self.prenom_input = QLineEdit()
        self.prenom_input.setPlaceholderText("Prénom")
        self.nom_input = QLineEdit()
        self.nom_input.setPlaceholderText("Nom")
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Email")
        self.telephone_input = QLineEdit()
        self.telephone_input.setPlaceholderText("Téléphone")
        for row, (label_text, widget) in enumerate([
            ("Prénom", self.prenom_input),
            ("Nom", self.nom_input),
            ("Email", self.email_input),
            ("Téléphone", self.telephone_input),
        ]):
            label = QLabel(label_text)
            label.setObjectName("sectionMeta")
            profile_layout.addWidget(label, row, 0)
            profile_layout.addWidget(widget, row, 1)
        layout.addWidget(self.profile_card, 1, 0)

        self.activity_card = QFrame()
        self.activity_card.setObjectName("historyPreview")
        activity_layout = QVBoxLayout(self.activity_card)
        activity_layout.setContentsMargins(14, 12, 14, 12)
        activity_layout.setSpacing(8)
        activity_title = QLabel("Historique récent")
        activity_title.setObjectName("sectionTitle")
        self.history_count = QLabel("0 conversation")
        self.history_count.setObjectName("sectionMeta")
        self.last_history = QLabel("Aucune conversation pour le moment.")
        self.last_history.setObjectName("sectionMeta")
        self.last_history.setWordWrap(True)
        activity_layout.addWidget(activity_title)
        activity_layout.addWidget(self.history_count)
        activity_layout.addWidget(self.last_history)
        layout.addWidget(self.activity_card, 1, 1)

        self.save_btn = GrowingButton("Enregistrer les changements")
        self.save_btn.setObjectName("primary")
        self.save_btn.clicked.connect(self.save_changes)
        layout.addWidget(self.save_btn, 2, 0, 1, 2)

        self.apply_user_data()
        self.set_edit_mode(False)

    def set_user_data(self, data):
        clean = {k: v for k, v in (data or {}).items() if v is not None}
        self.user_data.update(clean)
        self.apply_user_data()

    def apply_user_data(self):
        self.prenom_input.setText(str(self.user_data.get("prenom", "")))
        self.nom_input.setText(str(self.user_data.get("nom", "")))
        self.email_input.setText(str(self.user_data.get("email", "")))
        self.telephone_input.setText(str(self.user_data.get("telephone", "")))

    def set_edit_mode(self, enabled):
        self.edit_mode = enabled
        for widget in [
            self.prenom_input, self.nom_input, self.email_input, self.telephone_input
        ]:
            widget.setEnabled(enabled)
        self.save_btn.setVisible(enabled)
        self.edit_btn.setText("Annuler" if enabled else "Modifier")

    def toggle_edit(self):
        if self.edit_mode:
            self.apply_user_data()
            self.set_edit_mode(False)
        else:
            self.set_edit_mode(True)

    def save_changes(self):
        self.user_data.update({
            "prenom": self.prenom_input.text().strip() or "Utilisateur",
            "nom": self.nom_input.text().strip(),
            "email": self.email_input.text().strip(),
            "telephone": self.telephone_input.text().strip(),
        })
        save_account_data(self.user_data)
        self.subtitle.setText("Profil mis à jour")
        self.set_edit_mode(False)

    def update_history(self, historique):
        total = len(historique)
        self.history_count.setText(f"{total} conversation" + ("" if total == 1 else "s"))
        if not historique:
            self.last_history.setText("Aucune conversation pour le moment.")
            return
        dernier = historique[-1]
        question = dernier.get("conversation", "")
        resultat = dernier.get("resultat", "")
        preview = question[:70] + ("..." if len(question) > 70 else "")
        answer = str(resultat)[:90] + ("..." if len(str(resultat)) > 90 else "")
        self.last_history.setText(f"Dernier: {preview}\nRéponse: {answer}")


class LoginScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        screen_layout = QVBoxLayout(self)
        screen_layout.setContentsMargins(0, 0, 0, 0)
        screen_layout.setSpacing(0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.content_widget = QWidget()
        root = QVBoxLayout()
        root.setContentsMargins(38, 18, 38, 34)
        root.setSpacing(10)
        self.root_layout = root

        theme_bar = QHBoxLayout()
        theme_bar.addStretch()
        theme_button = make_theme_button(self.app_window)
        theme_bar.addWidget(theme_button)
        root.addLayout(theme_bar)

        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(34)
        self.outer_layout = outer
        box = QVBoxLayout()
        box.setSpacing(16)
        box.setContentsMargins(48, 44, 48, 44)
        self.form_box = box

        logo_wrap = QHBoxLayout()
        logo_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_wrap.addWidget(make_logo(32, 24))
        box.addLayout(logo_wrap)

        title = FlyingLettersTitle("Bon retour.", font_size=32, min_width=320)
        box.addWidget(title)

        subtitle = QLabel("Accédez à votre espace personnel.")
        subtitle.setObjectName("subtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(subtitle)

        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Adresse email")
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Mot de passe")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        login_btn = GrowingButton("Se connecter")
        login_btn.setObjectName("primary")
        login_btn.clicked.connect(self.handle_login)

        goto_register_btn = QPushButton("Pas de compte ? Inscrivez-vous")
        goto_register_btn.setObjectName("link")
        goto_register_btn.clicked.connect(lambda: self.app_window.show_screen(1))

        for w in [self.email_input, self.password_input, self.error_label,
                  login_btn, goto_register_btn]:
            box.addWidget(w)

        container = QFrame()
        container.setObjectName("authCard")
        container.setLayout(box)
        container.setFixedWidth(440)
        container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        add_iartios_glow(container)
        self.hero = AuthHero("login")
        self.form_card = container
        outer.addWidget(self.hero, 5)
        outer.addWidget(container, 4, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(outer, 1)
        self.content_widget.setLayout(root)
        self.scroll_area.setWidget(self.content_widget)
        screen_layout.addWidget(self.scroll_area)

        self.intro_overlay = QFrame(self)
        self.intro_overlay.setObjectName("introOverlay")
        self.intro_overlay.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.intro_robot = LottieWidget("robot.json", parent=self.intro_overlay)
        self.intro_robot.setFixedSize(560, 690)
        self.intro_started = False
        self.intro_sliding = False
        self.intro_overlay.hide()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 880
        tight = self.width() < 720
        self.root_layout.setContentsMargins(
            16 if tight else 26,
            14,
            16 if tight else 26,
            18 if compact else 30
        )
        self.outer_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.outer_layout.setSpacing(14 if compact else 34)
        self.outer_layout.setAlignment(self.hero, Qt.AlignmentFlag.AlignCenter)
        self.outer_layout.setAlignment(
            self.form_card,
            Qt.AlignmentFlag.AlignHCenter | (
                Qt.AlignmentFlag.AlignTop if compact else Qt.AlignmentFlag.AlignVCenter
            )
        )
        margin_x = 26 if tight else 48
        margin_y = 26 if compact else 44
        self.form_box.setContentsMargins(margin_x, margin_y, margin_x, margin_y)
        self.content_widget.setMinimumHeight(
            max(self.scroll_area.viewport().height(), 1120 if compact else 0)
        )

        if hasattr(self, "intro_overlay") and self.intro_overlay.isVisible():
            self.intro_overlay.setGeometry(self.rect())
            self._fit_intro_robot()
            if not self.intro_sliding:
                self.intro_robot.move(
                    (self.width() - self.intro_robot.width()) // 2,
                    (self.height() - self.intro_robot.height()) // 2
                )

    def _fit_intro_robot(self):
        self.intro_robot.setFixedSize(560, 690)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.intro_started:
            self.intro_started = True
            safe_single_shot(0, self, self._start_intro)

    def _start_intro(self):
        self.intro_overlay.setGeometry(self.rect())
        self.intro_overlay.setGraphicsEffect(None)
        self._fit_intro_robot()
        self.intro_robot.move(
            (self.width() - self.intro_robot.width()) // 2,
            (self.height() - self.intro_robot.height()) // 2
        )
        self.intro_overlay.setStyleSheet("")
        self.intro_overlay.show()
        self.intro_overlay.raise_()
        safe_single_shot(4000, self, self._reveal_intro)

    def _reveal_intro(self):
        if not self.intro_overlay.isVisible():
            return

        self.intro_sliding = True
        overlay_opacity = QGraphicsOpacityEffect(self.intro_overlay)
        overlay_opacity.setOpacity(1.0)
        self.intro_overlay.setGraphicsEffect(overlay_opacity)
        self.intro_fade = QPropertyAnimation(overlay_opacity, b"opacity", self)
        self.intro_fade.setDuration(420)
        self.intro_fade.setStartValue(1.0)
        self.intro_fade.setEndValue(0.0)
        self.intro_fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.intro_fade.finished.connect(self._hide_intro_overlay)
        self.intro_fade.start()

        final_form_position = self.form_card.pos()
        self.form_card.move(final_form_position + QPoint(220, 0))
        self.form_slide = QPropertyAnimation(self.form_card, b"pos", self)
        self.form_slide.setDuration(680)
        self.form_slide.setStartValue(self.form_card.pos())
        self.form_slide.setEndValue(final_form_position)
        self.form_slide.setEasingCurve(QEasingCurve.Type.OutCubic)

        self.hero.title.restart()
        self.form_slide.finished.connect(
            lambda: self._finish_intro(final_form_position)
        )
        self.form_slide.start()

    def _finish_intro(self, final_form_position):
        self.form_card.move(final_form_position)
        self.intro_sliding = False

    def _hide_intro_overlay(self):
        self.intro_overlay.hide()
        self.intro_overlay.setGraphicsEffect(None)

    def handle_login(self):
        email = self.email_input.text().strip()
        password = self.password_input.text()
        if not email or not password:
            self.error_label.setText("Merci de remplir tous les champs.")
            return

        try:
            response = requests.post(f"{BACKEND_URL}/login", json={
                "email": email,
                "password": password
            })
            data = response_payload(response)

            if response.status_code == 200:
                self.error_label.setText("")
                self.app_window.dashboard_screen.set_user(data.get("prenom", "Utilisateur"), data)
                self.app_window.play_transition("bye.json", 4)
            else:
                self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
                self.error_label.setText(data.get("error", "Email ou mot de passe incorrect."))
        except requests.exceptions.ConnectionError:
            self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
            self.error_label.setText("Impossible de contacter le serveur. Le backend est-il lancé ?")


class RegisterScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        screen_layout = QVBoxLayout(self)
        screen_layout.setContentsMargins(0, 0, 0, 0)
        screen_layout.setSpacing(0)
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.content_widget = QWidget()
        root = QVBoxLayout()
        root.setContentsMargins(38, 18, 38, 34)
        root.setSpacing(10)
        self.root_layout = root

        theme_bar = QHBoxLayout()
        theme_bar.addStretch()
        theme_button = make_theme_button(self.app_window)
        theme_bar.addWidget(theme_button)
        root.addLayout(theme_bar)

        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(34)
        self.outer_layout = outer
        box = QVBoxLayout()
        box.setSpacing(14)
        box.setContentsMargins(48, 40, 48, 40)
        self.form_box = box

        logo_wrap = QHBoxLayout()
        logo_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_wrap.addWidget(make_logo(28, 22))
        box.addLayout(logo_wrap)

        title = FlyingLettersTitle("Créer un espace.", font_size=32, min_width=320)
        box.addWidget(title)

        subtitle = QLabel("Quelques informations pour commencer.")
        subtitle.setObjectName("subtitle")
        subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        subtitle.setWordWrap(True)
        box.addWidget(subtitle)

        self.prenom_input = QLineEdit()
        self.prenom_input.setPlaceholderText("Prénom")
        self.nom_input = QLineEdit()
        self.nom_input.setPlaceholderText("Nom")
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Adresse email")
        self.password_input = QLineEdit()
        self.password_input.setPlaceholderText("Mot de passe")
        self.password_input.setEchoMode(QLineEdit.EchoMode.Password)

        self.error_label = QLabel("")
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        register_btn = GrowingButton("Créer mon compte")
        register_btn.setObjectName("primary")
        register_btn.clicked.connect(self.handle_register)

        goto_login_btn = QPushButton("Déjà un compte ? Connectez-vous")
        goto_login_btn.setObjectName("link")
        goto_login_btn.clicked.connect(lambda: self.app_window.show_screen(0))

        for w in [self.prenom_input, self.nom_input, self.email_input,
                  self.password_input, self.error_label, register_btn, goto_login_btn]:
            box.addWidget(w)

        container = QFrame()
        container.setObjectName("authCard")
        container.setLayout(box)
        container.setFixedWidth(440)
        container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        add_iartios_glow(container)
        self.hero = AuthHero("register")
        self.form_card = container
        outer.addWidget(self.hero, 5)
        outer.addWidget(container, 4, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(outer, 1)
        self.content_widget.setLayout(root)
        self.scroll_area.setWidget(self.content_widget)
        screen_layout.addWidget(self.scroll_area)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 880
        tight = self.width() < 720
        self.root_layout.setContentsMargins(
            16 if tight else 26,
            14,
            16 if tight else 26,
            18 if compact else 30
        )
        self.outer_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.outer_layout.setSpacing(14 if compact else 34)
        self.outer_layout.setAlignment(self.hero, Qt.AlignmentFlag.AlignCenter)
        self.outer_layout.setAlignment(
            self.form_card,
            Qt.AlignmentFlag.AlignHCenter | (
                Qt.AlignmentFlag.AlignTop if compact else Qt.AlignmentFlag.AlignVCenter
            )
        )
        margin_x = 26 if tight else 48
        margin_y = 24 if compact else 40
        self.form_box.setContentsMargins(margin_x, margin_y, margin_x, margin_y)
        self.content_widget.setMinimumHeight(
            max(self.scroll_area.viewport().height(), 1120 if compact else 0)
        )

    def handle_register(self):
        prenom = self.prenom_input.text().strip()
        nom = self.nom_input.text().strip()
        email = self.email_input.text().strip()
        password = self.password_input.text()
        if not all([prenom, nom, email, password]):
            self.error_label.setText("Merci de remplir tous les champs.")
            return

        try:
            response = requests.post(f"{BACKEND_URL}/register", json={
                "nom": nom,
                "prenom": prenom,
                "email": email,
                "password": password
            })
            data = response_payload(response)

            if response.status_code == 201:
                self.error_label.setStyleSheet(f"color: {COLORS['success']}; font-size: 12px;")
                self.error_label.setText("Compte créé. On complète le profil.")
                self.app_window.profile_screen.set_pending_user(data)
                safe_single_shot(420, self, lambda: self.app_window.show_screen(2))
            else:
                self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
                self.error_label.setText(data.get("error", "Erreur inconnue."))
        except requests.exceptions.ConnectionError:
            self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
            self.error_label.setText("Impossible de contacter le serveur. Le backend est-il lancé ?")


class ProfileCompletionScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.pending_user = {}

        screen_layout = QVBoxLayout(self)
        screen_layout.setContentsMargins(0, 0, 0, 0)
        screen_layout.setSpacing(0)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
        self.content_widget = QWidget()

        root = QVBoxLayout()
        root.setContentsMargins(38, 18, 38, 34)
        root.setSpacing(10)
        self.root_layout = root

        theme_bar = QHBoxLayout()
        theme_bar.addStretch()
        theme_button = make_theme_button(self.app_window)
        theme_bar.addWidget(theme_button)
        root.addLayout(theme_bar)

        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(34)
        self.outer_layout = outer

        box = QVBoxLayout()
        box.setSpacing(14)
        box.setContentsMargins(48, 42, 48, 42)
        self.form_box = box

        logo_wrap = QHBoxLayout()
        logo_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_wrap.addWidget(make_logo(30, 23))
        box.addLayout(logo_wrap)

        title = FlyingLettersTitle("Encore deux détails.", font_size=32, min_width=320)
        box.addWidget(title)

        self.subtitle = QLabel("On prépare votre espace officiel.")
        self.subtitle.setObjectName("subtitle")
        self.subtitle.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.subtitle)

        birth_row = QHBoxLayout()
        birth_row.setSpacing(8)
        self.birth_input = QLineEdit()
        self.birth_input.setPlaceholderText("Date de naissance")
        self.birth_input.setInputMask("0000-00-00;_")
        self.birth_button = QPushButton("Calendrier")
        self.birth_button.setObjectName("datePicker")
        self.birth_button.setFixedWidth(116)
        self.birth_button.clicked.connect(self.open_birth_calendar)
        birth_row.addWidget(self.birth_input, 1)
        birth_row.addWidget(self.birth_button)
        self.birth_calendar = QCalendarWidget()
        self.birth_calendar.setGridVisible(True)
        self.birth_calendar.setMaximumDate(QDate.currentDate())
        self.birth_calendar.setMinimumDate(QDate(1900, 1, 1))
        self.birth_calendar.setSelectedDate(QDate(2000, 1, 1))
        self.birth_calendar.setFixedHeight(265)
        self.birth_calendar.hide()
        self.birth_calendar.selectionChanged.connect(self.select_birth_date)
        self.phone_input = QLineEdit()
        self.phone_input.setPlaceholderText("Téléphone")

        self.error_label = QLabel("")
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        self.error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        confirm_btn = GrowingButton("Confirmer")
        confirm_btn.setObjectName("primary")
        confirm_btn.clicked.connect(self.handle_profile_completion)

        box.addLayout(birth_row)
        box.addWidget(self.birth_calendar)
        for widget in [self.phone_input, self.error_label, confirm_btn]:
            box.addWidget(widget)

        container = QFrame()
        container.setObjectName("authCard")
        container.setLayout(box)
        container.setFixedWidth(440)
        container.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        add_iartios_glow(container)

        self.hero = AuthHero("register")
        self.form_card = container
        outer.addWidget(self.hero, 5)
        outer.addWidget(container, 4, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(outer, 1)

        self.content_widget.setLayout(root)
        self.scroll_area.setWidget(self.content_widget)
        screen_layout.addWidget(self.scroll_area)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        compact = self.width() < 880
        tight = self.width() < 720
        self.root_layout.setContentsMargins(
            16 if tight else 26,
            14,
            16 if tight else 26,
            18 if compact else 30
        )
        self.outer_layout.setDirection(
            QBoxLayout.Direction.TopToBottom if compact else QBoxLayout.Direction.LeftToRight
        )
        self.outer_layout.setSpacing(14 if compact else 34)
        self.outer_layout.setAlignment(self.hero, Qt.AlignmentFlag.AlignCenter)
        self.outer_layout.setAlignment(
            self.form_card,
            Qt.AlignmentFlag.AlignHCenter | (
                Qt.AlignmentFlag.AlignTop if compact else Qt.AlignmentFlag.AlignVCenter
            )
        )
        margin_x = 26 if tight else 48
        margin_y = 26 if compact else 42
        self.form_box.setContentsMargins(margin_x, margin_y, margin_x, margin_y)
        self.content_widget.setMinimumHeight(
            max(self.scroll_area.viewport().height(), 1120 if compact else 0)
        )

    def set_pending_user(self, user):
        self.pending_user = user or {}
        prenom = self.pending_user.get("prenom", "")
        self.subtitle.setText(
            f"{prenom}, on prépare votre espace officiel." if prenom else "On prépare votre espace officiel."
        )
        self.birth_input.clear()
        self.birth_calendar.setSelectedDate(QDate(2000, 1, 1))
        self.birth_calendar.hide()
        self.phone_input.clear()
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        self.error_label.setText("")

    def open_birth_calendar(self):
        selected = QDate.fromString(self.birth_input.text().strip(), "yyyy-MM-dd")
        self.birth_calendar.setSelectedDate(selected if selected.isValid() else QDate(2000, 1, 1))
        self.birth_calendar.setVisible(not self.birth_calendar.isVisible())

    def select_birth_date(self):
        self.birth_input.setText(self.birth_calendar.selectedDate().toString("yyyy-MM-dd"))
        self.birth_calendar.hide()

    def handle_profile_completion(self):
        user_id = self.pending_user.get("id")
        date_naissance = self.birth_input.text().strip()
        telephone = self.phone_input.text().strip()

        if not user_id:
            self.error_label.setText("Session introuvable. Recréez le compte.")
            return
        selected_date = QDate.fromString(date_naissance, "yyyy-MM-dd")
        if not selected_date.isValid():
            self.error_label.setText("Choisissez une date valide.")
            return
        if not telephone:
            self.error_label.setText("Merci de saisir le téléphone.")
            return

        try:
            response = requests.patch(f"{BACKEND_URL}/profile/{user_id}", json={
                "date_naissance": date_naissance,
                "telephone": telephone
            })
            data = response_payload(response)

            if response.status_code == 200:
                self.error_label.setStyleSheet(f"color: {COLORS['success']}; font-size: 12px;")
                self.error_label.setText("Profil complété. Bienvenue.")
                self.app_window.dashboard_screen.set_user(
                    self.pending_user.get("prenom", "Utilisateur"),
                    {
                        **self.pending_user,
                        "date_naissance": date_naissance,
                        "telephone": telephone,
                    }
                )
                self.app_window.play_transition("succ.json", 4)
            else:
                self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
                self.error_label.setText(data.get("error", "Impossible de compléter le profil."))
        except requests.exceptions.ConnectionError:
            self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
            self.error_label.setText("Impossible de contacter le serveur. Le backend est-il lancé ?")


class TransitionLottieScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self._after = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 28, 28, 28)
        layout.setSpacing(10)
        layout.addStretch()

        self.animation_holder = QWidget()
        holder_layout = QVBoxLayout(self.animation_holder)
        holder_layout.setContentsMargins(0, 0, 0, 0)
        holder_layout.setSpacing(0)
        holder_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.animation_holder, 0, Qt.AlignmentFlag.AlignCenter)

        layout.addStretch()

        self.animation = None

    def start(self, filename, after):
        self._after = after
        old_animation = self.animation
        if old_animation:
            try:
                old_animation.finished.disconnect()
            except TypeError:
                pass
            self.animation_holder.layout().removeWidget(old_animation)
            old_animation.deleteLater()
        self.animation = LottieWidget(filename, loop=False)
        self.animation.setMinimumSize(360, 360)
        self.animation.setMaximumSize(560, 560)
        self.animation.finished.connect(self.finish)
        self.animation_holder.layout().addWidget(
            self.animation,
            0,
            Qt.AlignmentFlag.AlignCenter
        )
        self.animation.timer.start()

    def finish(self):
        if self._after:
            after = self._after
            self._after = None
            after()


class DashboardScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.user_prenom = "Utilisateur"
        self.current_user_data = {}
        self.historique = []
        self.active_historique = []
        self._typing_pair = None
        self._worker = None
        self._workers = []
        self._active_command_id = 0
        self._timed_out_command_ids = set()
        self._touchless_worker = None
        self._touchless_active = False
        self._touchless_tracking = False
        self._touchless_dwell_anchor = None
        self._touchless_dwell_started = 0.0
        self._touchless_dwell_clicked = False
        self._touchless_cursor_position = None
        self.touchless_keyboard = TouchlessKeyboard()
        self.interaction_mode = "discussion"
        self.sidebar_collapsed = load_sidebar_collapsed()

        main_layout = QHBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.sidebar = QFrame()
        self.sidebar.setObjectName("sidebar")
        sidebar_layout = QVBoxLayout()
        sidebar_layout.setSpacing(12)

        sidebar_header = QHBoxLayout()
        sidebar_header.setContentsMargins(0, 0, 0, 0)
        sidebar_header.setSpacing(8)
        self.sidebar_mark = LottieWidget("newlogo.json", 24)
        self.sidebar_brand = BrandWordWidget(16)
        self.sidebar_toggle_btn = QPushButton("‹")
        self.sidebar_toggle_btn.setObjectName("softButton")
        self.sidebar_toggle_btn.setFixedSize(34, 34)
        self.sidebar_toggle_btn.setToolTip("Replier le menu")
        self.sidebar_toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sidebar_toggle_btn.clicked.connect(self.toggle_sidebar)
        sidebar_header.addWidget(self.sidebar_mark)
        sidebar_header.addWidget(self.sidebar_brand)
        sidebar_header.addStretch()
        sidebar_header.addWidget(self.sidebar_toggle_btn)
        sidebar_layout.addLayout(sidebar_header)

        self.new_chat_btn = QPushButton("＋  Nouvelle conversation")
        self.new_chat_btn.setObjectName("navPill")
        self.new_chat_btn.setToolTip("Nouvelle conversation")
        self.new_chat_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.new_chat_btn.clicked.connect(self.new_conversation)
        sidebar_layout.addWidget(self.new_chat_btn)

        self.sidebar_scroll = QScrollArea()
        self.sidebar_scroll.setWidgetResizable(True)
        self.sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.sidebar_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.sidebar_scroll.setStyleSheet("QScrollArea { border: none; background: transparent; }")

        sidebar_body = QWidget()
        sidebar_body_layout = QVBoxLayout(sidebar_body)
        sidebar_body_layout.setContentsMargins(0, 0, 0, 0)
        sidebar_body_layout.setSpacing(12)

        history_header = QHBoxLayout()
        history_header.setContentsMargins(0, 0, 0, 0)
        history_header.setSpacing(8)
        historique_label = QLabel("Conversations")
        historique_label.setObjectName("historyGroup")
        self.delete_history_btn = AnimatedTrashButton()
        self.delete_history_btn.setToolTip("Supprimer tout l’historique")
        self.delete_history_btn.setEnabled(False)
        self.delete_history_btn.clicked.connect(self.delete_selected_history)
        history_header.addWidget(historique_label)
        history_header.addStretch()
        history_header.addWidget(self.delete_history_btn)
        sidebar_body_layout.addLayout(history_header)

        self.historique_list = QListWidget()
        self.historique_list.itemClicked.connect(self.show_history_item)
        self.historique_list.setMinimumHeight(260)
        sidebar_body_layout.addWidget(self.historique_list, 1)
        sidebar_body_layout.addStretch()

        self.settings_nav = QPushButton("⚙  Paramètres")
        self.settings_nav.setObjectName("navPill")
        self.settings_nav.setToolTip("Paramètres")
        self.settings_nav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_nav.clicked.connect(self.show_settings_view)

        self.sidebar_scroll.setWidget(sidebar_body)
        sidebar_layout.addWidget(self.sidebar_scroll, 1)
        sidebar_layout.addWidget(self.settings_nav)

        self.logout_btn = QPushButton("⇥  Se déconnecter")
        self.logout_btn.setObjectName("link")
        self.logout_btn.setToolTip("Se déconnecter")
        self.logout_btn.clicked.connect(self.app_window.logout)
        sidebar_layout.addWidget(self.logout_btn)

        self.sidebar.setLayout(sidebar_layout)

        content_layout = QVBoxLayout()
        content_layout.setContentsMargins(34, 28, 34, 26)
        content_layout.setSpacing(12)

        self.welcome_label = FlyingLettersTitle(
            "iArtios",
            font_size=34,
            min_width=560
        )
        self.mini_mode_btn = QPushButton("Mode mini")
        self.mini_mode_btn.setObjectName("softButton")
        self.mini_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.mini_mode_btn.clicked.connect(self.enter_mini_mode)
        self.dashboard_theme_btn = make_theme_button(self.app_window)

        self.discussion_mode_btn = AnimatedModeButton("✦  Discussion")
        self.discussion_mode_btn.clicked.connect(lambda: self.set_interaction_mode("discussion", announce=False))

        self.command_mode_btn = AnimatedModeButton("⚡  Commande", command=True)
        self.command_mode_btn.clicked.connect(lambda: self.set_interaction_mode("commande", announce=False))

        self.mode_switch = QFrame()
        self.mode_switch.setObjectName("modeSwitch")
        mode_buttons = QHBoxLayout(self.mode_switch)
        mode_buttons.setContentsMargins(5, 5, 5, 5)
        mode_buttons.setSpacing(5)
        mode_buttons.addWidget(self.discussion_mode_btn)
        mode_buttons.addWidget(self.command_mode_btn)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(0, 0, 0, 0)
        mode_row.addWidget(self.mode_switch, 0)
        mode_row.addStretch()

        # Zone de conversation : c'est la MEME conversation que celle affichee
        # dans le panneau flottant, donc rien n'est perdu quand on revient ici.
        self.conversation_view = ConversationView(COLORS["background"])
        self.process_strip = ProcessingStrip()
        self.process_strip.hide()

        self.command_landing = QWidget()
        command_landing_layout = QVBoxLayout(self.command_landing)
        command_landing_layout.setContentsMargins(0, 0, 0, 0)
        command_landing_layout.addStretch()
        self.command_skateboard = LottieWidget("Skateboard.json", size=310, loop=True)
        self.command_skateboard.setMinimumSize(260, 260)
        self.command_skateboard.setMaximumSize(380, 380)
        command_landing_layout.addWidget(
            self.command_skateboard,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        command_landing_layout.addStretch()

        self.conversation_stack = QStackedWidget()
        self.conversation_stack.addWidget(self.conversation_view)
        self.conversation_stack.addWidget(self.command_landing)
        self.account_panel = AccountPanel()
        self.account_panel.setMaximumWidth(760)

        input_row = QHBoxLayout()
        input_row.setContentsMargins(8, 7, 8, 7)
        input_row.setSpacing(8)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Tapez une commande à iArtios...")
        self.command_input.setStyleSheet("border: none; background: transparent;")
        self.command_input.returnPressed.connect(self.send_command)
        self.voice_waveform = VoiceWaveform()

        self.mic_btn = QPushButton("🎤")
        self.mic_btn.setObjectName("mic")
        self.mic_btn.setFixedSize(40, 40)
        self.mic_btn.setToolTip("Dicter une commande")
        self.mic_btn.clicked.connect(self.handle_mic)

        self.touchless_btn = QPushButton("✋")
        self.touchless_btn.setObjectName("mic")
        self.touchless_btn.setFixedSize(42, 40)
        self.touchless_btn.setCheckable(True)
        self.touchless_btn.setToolTip("Contrôler l'écran avec la main")
        self.touchless_btn.clicked.connect(self.toggle_touchless_mode)

        self.keyboard_btn = QPushButton("⌨")
        self.keyboard_btn.setObjectName("mic")
        self.keyboard_btn.setFixedSize(42, 40)
        self.keyboard_btn.setToolTip("Afficher le clavier Touchless")
        self.keyboard_btn.clicked.connect(self.toggle_touchless_keyboard)
        self.keyboard_btn.hide()

        send_btn = QPushButton("Envoyer")
        send_btn.setObjectName("primary")
        send_btn.clicked.connect(self.send_command)

        input_row.addWidget(self.command_input)
        input_row.addWidget(self.voice_waveform)
        input_row.addWidget(self.mic_btn)
        input_row.addWidget(self.touchless_btn)
        input_row.addWidget(self.keyboard_btn)
        input_row.addWidget(send_btn)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(12)
        header_row.addWidget(self.welcome_label, 1)
        header_row.addWidget(self.dashboard_theme_btn, 0, Qt.AlignmentFlag.AlignTop)
        header_row.addWidget(self.mini_mode_btn, 0, Qt.AlignmentFlag.AlignTop)
        content_layout.addLayout(header_row)

        composer = QFrame()
        composer.setObjectName("composer")
        composer.setLayout(input_row)
        self.composer = composer

        self.chat_page = QWidget()
        chat_layout = QVBoxLayout(self.chat_page)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(12)
        chat_layout.addLayout(mode_row)
        chat_layout.addWidget(self.conversation_stack, 1)
        chat_layout.addWidget(self.composer)

        self.settings_page = QWidget()
        settings_layout = QVBoxLayout(self.settings_page)
        settings_layout.setContentsMargins(0, 18, 0, 0)
        settings_layout.setSpacing(12)
        settings_layout.addStretch()
        settings_layout.addWidget(self.account_panel, 0, Qt.AlignmentFlag.AlignHCenter)
        settings_layout.addStretch()

        self.content_stack = QStackedWidget()
        self.content_stack.addWidget(self.chat_page)
        self.content_stack.addWidget(self.settings_page)
        content_layout.addWidget(self.content_stack, 1)

        content_widget = QWidget()
        content_widget.setLayout(content_layout)

        main_layout.addWidget(self.sidebar)
        main_layout.addWidget(content_widget)
        self.setLayout(main_layout)
        self.apply_sidebar_state(save=False)
        self.update_mode_ui()

    def toggle_sidebar(self):
        self.sidebar_collapsed = not self.sidebar_collapsed
        self.apply_sidebar_state(save=True)

    def apply_sidebar_state(self, save=False):
        collapsed = self.sidebar_collapsed
        self.sidebar.setFixedWidth(78 if collapsed else 318)
        self.sidebar.layout().setContentsMargins(
            6 if collapsed else 17,
            20,
            6 if collapsed else 17,
            18,
        )
        self.sidebar_brand.setVisible(not collapsed)
        self.sidebar_scroll.setVisible(not collapsed)
        self.sidebar_toggle_btn.setText("›" if collapsed else "‹")
        self.sidebar_toggle_btn.setToolTip("Afficher le menu" if collapsed else "Replier le menu")
        self.new_chat_btn.setText("＋" if collapsed else "＋  Nouvelle conversation")
        self.settings_nav.setText("⚙" if collapsed else "⚙  Paramètres")
        self.logout_btn.setText("⇥" if collapsed else "⇥  Se déconnecter")
        if save:
            save_sidebar_collapsed(collapsed)

    def mode_placeholder(self):
        if self.interaction_mode == "commande":
            return "Mode commande : ouvre Word, cherche sur Google, envoie un message..."
        return "Mode discussion : parle-moi normalement..."

    def mode_response(self):
        if self.interaction_mode == "commande":
            return "Mode Commande activé. Donne-moi une action claire et je l'exécute."
        return "Mode Discussion activé. On peut parler normalement, sans lancer d'action par erreur."

    def update_mode_ui(self):
        is_command = self.interaction_mode == "commande"
        if hasattr(self, "discussion_mode_btn"):
            self.discussion_mode_btn.setChecked(not is_command)
        if hasattr(self, "command_mode_btn"):
            self.command_mode_btn.setChecked(is_command)
        if hasattr(self, "command_input"):
            self.command_input.setPlaceholderText(self.mode_placeholder())
        if hasattr(self, "conversation_stack"):
            self.conversation_stack.setCurrentWidget(
                self.command_landing if is_command else self.conversation_view
            )
        if hasattr(self, "command_skateboard"):
            if is_command:
                self.command_skateboard.timer.start()
            else:
                self.command_skateboard.timer.stop()
        floating = getattr(self.app_window, "floating_assistant", None)
        if floating is not None:
            floating.set_interaction_mode(self.interaction_mode)

    def set_interaction_mode(self, mode, announce=False):
        mode = "commande" if mode == "commande" else "discussion"
        changed = mode != self.interaction_mode
        self.interaction_mode = mode
        self.update_mode_ui()
        if announce and changed:
            self.show_chat_view()
            self.app_window.broadcast_bubble(self.mode_response(), is_user=False)

    def invite_mode_choice(self):
        return

    def switch_mode_from_text(self, texte, announce=True):
        compact = (texte or "").lower().strip()
        compact = compact.replace("é", "e").replace("è", "e").replace("ê", "e").replace("à", "a")
        if re.search(r"\b(mode commande|passe en commande|active commande|commande mode)\b", compact):
            self.set_interaction_mode("commande", announce=announce)
            return True
        if re.search(r"\b(mode discussion|mode chat|mode blabla|passe en discussion|reviens au chat|parle normalement)\b", compact):
            self.set_interaction_mode("discussion", announce=announce)
            return True
        return False

    def split_mode_switch_command(self, texte):
        texte = (texte or "").strip()
        match = re.search(
            r"\b(?:passe en commande|active commande|mode commande|commande mode)\b\s*(?:et|puis|,|:|-)?\s*(?P<rest>.+)$",
            texte,
            flags=re.I
        )
        if not match:
            return None
        rest = match.group("rest").strip(" .,:;-")
        return rest or None

    def set_user(self, prenom, user_data=None):
        self.user_prenom = prenom or "Utilisateur"
        self.welcome_label.setText("iArtios")
        merged = {"prenom": self.user_prenom}
        if user_data:
            merged.update(user_data)
        self.current_user_data = merged
        self.active_historique = []
        self.historique = load_backend_account_history(merged)
        if self.historique is None:
            self.historique = []
        self.reload_history_list()
        self.conversation_view.clear_messages()
        self.app_window.floating_assistant.conversation_view.clear_messages()
        self.set_interaction_mode("discussion")
        self.invite_mode_choice()
        self.account_panel.set_user_data(merged)
        self.account_panel.update_history(self.historique)

    def show_settings_view(self):
        self.content_stack.setCurrentWidget(self.settings_page)
        self.welcome_label.setText("Paramètres")
        self.account_panel.set_edit_mode(True)
        self.account_panel.subtitle.setText("Vous pouvez modifier le compte")

    def show_chat_view(self):
        self.content_stack.setCurrentWidget(self.chat_page)
        self.welcome_label.setText("iArtios")

    def new_conversation(self):
        self.show_chat_view()
        self.process_strip.stop()
        self.active_historique = []
        self.set_interaction_mode("discussion")
        self.conversation_view.clear_messages()
        self.app_window.floating_assistant.conversation_view.clear_messages()
        self.invite_mode_choice()
        self.command_input.clear()
        self.command_input.setEnabled(True)
        self.app_window.floating_assistant.set_input_enabled(True)
        if self.app_window.floating_assistant.isVisible():
            self.app_window.floating_assistant.command_input.setFocus()
        else:
            self.command_input.setFocus()

    def enter_mini_mode(self):
        self.app_window.activate_floating_mode()
        self.app_window.floating_assistant.show_panel()

    def reload_history_list(self):
        self.historique_list.clear()
        for entry in self.historique:
            self.add_history_list_item(entry)
        if hasattr(self, "delete_history_btn"):
            self.delete_history_btn.setEnabled(bool(self.historique))

    def add_history_list_item(self, entry):
        question = str(entry.get("conversation", ""))
        title = question[:34] + ("..." if len(question) > 34 else "")
        item = QListWidgetItem()
        item.setToolTip(question)
        item.setData(Qt.ItemDataRole.UserRole, entry)

        row_widget = HistoryConversationRow(
            title,
            question,
            lambda _checked=False, current=item: self.delete_history_item(current),
        )

        row_widget.adjustSize()
        item.setSizeHint(QSize(row_widget.sizeHint().width(), 46))
        self.historique_list.addItem(item)
        self.historique_list.setItemWidget(item, row_widget)
        return item

    def delete_history_item(self, item):
        row = self.historique_list.row(item)
        if row < 0 or row >= len(self.historique):
            return
        entry = self.historique[row]
        question = str(entry.get("conversation", ""))
        dialog = ThemedDeleteDialog(question[:150], parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        self.historique.pop(row)
        self.active_historique = [
            active for active in self.active_historique
            if active is not entry and active != entry
        ]
        self.historique_list.takeItem(row)
        self.account_panel.update_history(self.historique)
        self.delete_history_btn.setEnabled(bool(self.historique))
        delete_backend_history_async(self.current_user_data, entry)

    def delete_selected_history(self):
        if not self.historique:
            return

        dialog = ThemedDeleteDialog(clear_all=True, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.historique.clear()
        self.active_historique.clear()
        self.historique_list.clear()
        delete_backend_history_async(self.current_user_data, clear_all=True)

        self.account_panel.update_history(self.historique)
        self.delete_history_btn.setEnabled(bool(self.historique))

    def show_history_item(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        self.show_chat_view()
        self.active_historique = [entry]
        self.conversation_view.clear_messages()
        self.app_window.floating_assistant.conversation_view.clear_messages()
        question = entry.get("conversation", "")
        result = entry.get("resultat", "")
        self.app_window.broadcast_bubble(question, is_user=True)
        self.app_window.broadcast_bubble(str(result), is_user=False)

    def handle_mic(self):
        self.toggle_voice_dictation(self.command_input)

    def toggle_touchless_mode(self):
        if self._touchless_active:
            self.stop_touchless_mode(announce=True)
        else:
            self.start_touchless_mode()

    def toggle_touchless_keyboard(self):
        if self.touchless_keyboard.isVisible():
            self.touchless_keyboard.hide()
        else:
            self.touchless_keyboard.show_near_bottom()

    def start_touchless_mode(self):
        if self._touchless_worker is not None and self._touchless_worker.isRunning():
            return
        self._touchless_active = True
        self._touchless_tracking = False
        self._reset_touchless_dwell()
        self._touchless_cursor_position = None
        self.touchless_btn.setChecked(True)
        self.touchless_btn.setText("◉")
        self.touchless_btn.setToolTip("Mode Touchless actif — cliquer pour arrêter")
        self.keyboard_btn.show()
        self.app_window.broadcast_bubble(
            "Mode Touchless : reste immobile 1 seconde pour cliquer, ou une demi-seconde sur le clavier. Deux doigts font défiler.",
            is_user=False,
        )
        self._touchless_worker = TouchlessWorker()
        self._touchless_worker.frame_ready.connect(self._on_touchless_frame)
        self._touchless_worker.tracking_changed.connect(self._on_touchless_tracking)
        self._touchless_worker.status_changed.connect(
            lambda message: log_debug(f"Touchless: {message}")
        )
        self._touchless_worker.failed.connect(self._on_touchless_failed)
        self._touchless_worker.finished.connect(self._on_touchless_finished)
        self._touchless_worker.start()

    def stop_touchless_mode(self, announce=False):
        was_active = self._touchless_active
        self._touchless_active = False
        worker = self._touchless_worker
        if worker is not None and worker.isRunning():
            worker.stop()
        self._reset_touchless_dwell()
        self._touchless_cursor_position = None
        self._touchless_tracking = False
        self.touchless_btn.setChecked(False)
        self.touchless_btn.setText("✋")
        self.touchless_btn.setToolTip("Contrôler l'écran avec la main")
        self.keyboard_btn.hide()
        self.touchless_keyboard.hide()
        if announce and was_active:
            self.app_window.broadcast_bubble("Mode Touchless arrêté.", is_user=False)

    def _reset_touchless_dwell(self):
        self._touchless_dwell_anchor = None
        self._touchless_dwell_started = 0.0
        self._touchless_dwell_clicked = False

    def _update_touchless_dwell(self, x, y, pyautogui):
        now = time.monotonic()
        position = (float(x), float(y))
        over_keyboard = (
            self.touchless_keyboard.isVisible()
            and self.touchless_keyboard.frameGeometry().contains(QPoint(int(x), int(y)))
        )
        dwell_duration = 0.5 if over_keyboard else 1.0
        waiting_label = "½" if over_keyboard else "1"
        if self._touchless_dwell_anchor is None:
            self._touchless_dwell_anchor = position
            self._touchless_dwell_started = now
            self.touchless_btn.setText(waiting_label)
            return

        distance = math.dist(position, self._touchless_dwell_anchor)
        if self._touchless_dwell_clicked:
            # Après un clic, un tout petit déplacement suffit pour réarmer la
            # souris. Le curseur reste suivi même pendant cette sécurité.
            if distance > 8:
                self._touchless_dwell_anchor = position
                self._touchless_dwell_started = now
                self._touchless_dwell_clicked = False
                self.touchless_btn.setText(waiting_label)
            else:
                self.touchless_btn.setText("●")
            return

        if distance > 26:
            self._touchless_dwell_anchor = position
            self._touchless_dwell_started = now
            self._touchless_dwell_clicked = False
            self.touchless_btn.setText(waiting_label)
            return

        elapsed = now - self._touchless_dwell_started
        if elapsed >= dwell_duration:
            pyautogui.click(_pause=False)
            self._touchless_dwell_clicked = True
            self.touchless_btn.setText("✓")
            return

        self.touchless_btn.setText(waiting_label)

    def _on_touchless_frame(self, normalized_x, normalized_y, pinched, scroll_delta, scrolling):
        del pinched
        if not self._touchless_active:
            return
        try:
            import pyautogui

            screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
            geometry = screen.geometry()
            # Une zone caméra légèrement réduite suffit pour atteindre tout
            # l'écran sans devoir sortir la main du champ.
            hand_x = max(0.0, min(1.0, (float(normalized_x) - 0.06) / 0.88))
            hand_y = max(0.0, min(1.0, (float(normalized_y) - 0.06) / 0.88))
            target_x = geometry.left() + 2 + hand_x * max(1, geometry.width() - 5)
            target_y = geometry.top() + 2 + hand_y * max(1, geometry.height() - 5)

            x, y = target_x, target_y
            self._touchless_cursor_position = (x, y)

            if scrolling:
                self._reset_touchless_dwell()
                self.touchless_btn.setText("↕")
                steps = int(scroll_delta * 34)
                if steps:
                    pyautogui.scroll(steps, _pause=False)
                return

            QCursor.setPos(int(x), int(y))
            self._update_touchless_dwell(x, y, pyautogui)
        except Exception as error:
            log_debug(f"Touchless pointer error: {error}")

    def _on_touchless_tracking(self, tracking):
        if not self._touchless_active:
            return
        self._touchless_tracking = bool(tracking)
        self.touchless_btn.setText("●" if tracking else "◉")
        if not tracking:
            self._reset_touchless_dwell()
            self._touchless_cursor_position = None

    def _on_touchless_failed(self, message):
        self.app_window.broadcast_bubble(message, is_user=False)
        self.stop_touchless_mode(announce=False)

    def _on_touchless_finished(self):
        if self._touchless_active:
            self.stop_touchless_mode(announce=False)
        self._touchless_worker = None

    def toggle_voice_dictation(self, target_input):
        if hasattr(self, "_voice_worker") and self._voice_worker.isRunning():
            self.stop_voice_dictation()
            return
        self.start_voice_dictation(target_input)

    def start_voice_dictation(self, target_input):
        if hasattr(self, "_voice_worker") and self._voice_worker.isRunning():
            return

        self._voice_target_input = target_input
        target_input.setPlaceholderText("J'écoute...")
        self.set_voice_recording(True)

        self._voice_worker = VoiceDictationWorker()
        self._voice_worker.transcribed.connect(self._on_voice_transcribed)
        self._voice_worker.failed.connect(self._on_voice_failed)
        self._voice_worker.level_changed.connect(self.set_voice_level)
        self._voice_worker.finished.connect(self._on_voice_finished)
        self._voice_worker.start()

    def stop_voice_dictation(self):
        if hasattr(self, "_voice_worker") and self._voice_worker.isRunning():
            self.command_input.setPlaceholderText("Transcription...")
            self.app_window.floating_assistant.command_input.setPlaceholderText("Transcription...")
            self._voice_worker.stop()

    def set_voice_recording(self, recording):
        self.voice_waveform.setVisible(recording)
        self.voice_waveform.set_level(0.0)
        self.mic_btn.setText("■" if recording else "🎤")
        self.mic_btn.setToolTip("Arrêter la dictée" if recording else "Dicter une commande")
        self.app_window.floating_assistant.set_voice_recording(recording)

    def set_voice_level(self, level):
        self.voice_waveform.set_level(level)
        self.app_window.floating_assistant.set_voice_level(level)

    def _on_voice_transcribed(self, text):
        target = getattr(self, "_voice_target_input", self.command_input)
        current = target.text().strip()
        target.setText(f"{current} {text}".strip() if current else text)
        target.setFocus()

    def _on_voice_failed(self, message):
        self.app_window.broadcast_bubble(message, is_user=False)
        self.app_window.floating_assistant.show_panel()

    def _on_voice_finished(self):
        self.set_voice_recording(False)
        self.update_mode_ui()

    def send_command(self):
        texte = self.command_input.text().strip()
        self.submit_command(texte)

    def submit_command(self, texte):
        if not texte:
            return
        self.show_chat_view()

        # On empeche d'envoyer une nouvelle commande tant que la precedente
        # n'est pas terminee (evite les requetes qui se chevauchent)
        if not self.command_input.isEnabled():
            worker_actif = self._worker is not None and self._worker.isRunning()
            if worker_actif:
                return
            # Un ancien traitement est termine mais l'UI est restee verrouillee.
            self._unlock_command_ui()

        command_after_switch = self.split_mode_switch_command(texte)
        if command_after_switch:
            self.set_interaction_mode("commande", announce=False)
            texte = command_after_switch
        elif self.switch_mode_from_text(texte, announce=False):
            self.command_input.clear()
            return

        self.app_window.ui_sounds.play_send()

        # 1) On affiche tout de suite le message de l'utilisateur, dans les
        # DEUX vues (tableau de bord + panneau flottant) en meme temps.
        self.app_window.broadcast_bubble(texte, is_user=True)
        self.conversation_stack.setCurrentWidget(self.conversation_view)
        self.command_input.clear()
        self.command_input.setEnabled(False)
        self.app_window.floating_assistant.set_input_enabled(False)
        # Petite bulle discrète dans le fil pendant que l'agent réfléchit.
        self._typing_pair = self.app_window.broadcast_bubble(
            "iArtios est en train d'écrire…", is_user=False, is_typing=True
        )
        self.app_window.ui_sounds.play_typing()

        # 3) L'agent tourne dans un thread a part : l'interface reste fluide
        # meme si Ollama met du temps ou qu'un outil fait une requete reseau
        # (comme la meteo).
        self._active_command_id += 1
        command_id = self._active_command_id
        self._worker = AgentWorker(texte, list(self.active_historique), self.interaction_mode, command_id)
        self._worker.termine.connect(self._on_agent_termine)
        self._worker.finished.connect(lambda worker=self._worker: self._cleanup_worker(worker))
        self._workers.append(self._worker)
        self._worker.start()
        safe_single_shot(22000, self, lambda: self._on_agent_timeout(command_id, texte))

    def _cleanup_worker(self, worker):
        if worker in self._workers:
            self._workers.remove(worker)
        if self._worker is worker:
            self._worker = None
            # Filet de securite si le signal de resultat n'a pas pu finir
            # toutes ses mises a jour d'interface.
            safe_single_shot(
                0,
                self,
                lambda: self._unlock_command_ui()
                if not self.command_input.isEnabled() and self._worker is None
                else None,
            )

    def _unlock_command_ui(self):
        """Rend toujours la saisie disponible apres une commande."""
        self.app_window.ui_sounds.stop_typing()
        self.process_strip.stop()
        self.command_input.setEnabled(True)
        self.app_window.floating_assistant.set_input_enabled(True)
        visible_input = (
            self.app_window.floating_assistant.command_input
            if self.app_window.floating_assistant.isVisible()
            else self.command_input
        )
        visible_input.setFocus()

    def _on_agent_timeout(self, command_id, texte_original):
        if command_id != self._active_command_id:
            return
        if self.command_input.isEnabled():
            return

        self._timed_out_command_ids.add(command_id)
        self.app_window.ui_sounds.stop_typing()
        self.process_strip.stop()
        if self._typing_pair is not None:
            self.app_window.broadcast_remove(self._typing_pair)
            self._typing_pair = None
        self.app_window.broadcast_bubble(
            "La commande prend trop de temps, donc j'ai débloqué l'interface. Réessaie avec une demande plus courte ou vérifie les permissions Capture d'écran.",
            is_user=False
        )
        self._unlock_command_ui()

    def _on_agent_termine(self, message, resultat, texte_original, command_id):
        if command_id in self._timed_out_command_ids or command_id != self._active_command_id:
            self._timed_out_command_ids.discard(command_id)
            return

        try:
            self.app_window.ui_sounds.stop_typing()
            self.process_strip.stop()
            if self._typing_pair is not None:
                self.app_window.broadcast_remove(self._typing_pair)
                self._typing_pair = None

            entry = {
                "conversation": texte_original,
                "resultat": resultat if resultat is not None else message
            }
            self.historique.append(entry)
            self.active_historique.append(entry)
            history_id = save_backend_history_entry(self.current_user_data, entry)
            if history_id is not None:
                entry["id"] = history_id
            self.add_history_list_item(entry)
            self.account_panel.update_history(self.historique)

            # On affiche d'abord ce que dit iArtios, puis le resultat de l'action s'il y en a un
            if self.interaction_mode == "discussion":
                self.app_window.broadcast_mark_latest_user_seen()
            self.app_window.broadcast_bubble(message, is_user=False)
            if resultat:
                self.app_window.broadcast_bubble(resultat, is_user=False)
        except Exception:
            log_debug(f"Agent completion UI error:\n{traceback.format_exc()}")
            self.app_window.broadcast_bubble(message, is_user=False)
        finally:
            self._unlock_command_ui()


class FloatingAssistant(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(340, 440)

        self._drag_offset = QPoint()

        outer = QVBoxLayout()
        outer.setContentsMargins(16, 16, 16, 16)

        panel = QFrame()
        panel.setObjectName("panel")
        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(40)
        shadow.setXOffset(0)
        shadow.setYOffset(8)
        shadow.setColor(QColor(0, 8, 22, 190))
        panel.setGraphicsEffect(shadow)

        panel_layout = QVBoxLayout()
        panel_layout.setContentsMargins(0, 0, 0, 0)
        panel_layout.setSpacing(0)

        header = QFrame()
        header.setObjectName("panelHeader")
        header_layout = QHBoxLayout()
        header_layout.setContentsMargins(12, 10, 12, 10)
        header_layout.addWidget(make_logo(18, 14))
        expand_btn = QPushButton("⤢")
        expand_btn.setObjectName("windowControl")
        expand_btn.setFixedSize(24, 24)
        expand_btn.clicked.connect(lambda: self.app_window.restore_main_window())
        header_layout.addWidget(expand_btn)
        close_btn = QPushButton("✕")
        close_btn.setObjectName("windowControl")
        close_btn.setFixedSize(24, 24)
        close_btn.clicked.connect(self.hide)
        header_layout.addWidget(close_btn)
        header.setLayout(header_layout)
        header.mousePressEvent = self._header_mouse_press
        header.mouseMoveEvent = self._header_mouse_move

        # Meme composant de conversation que le tableau de bord : les messages
        # ajoutes ici sont aussi ajoutes la-bas (et inversement), via
        # MainWindow.broadcast_bubble.
        self.conversation_view = ConversationView(COLORS["background_deep"])

        input_row = QHBoxLayout()
        input_row.setContentsMargins(8, 7, 8, 7)
        input_row.setSpacing(8)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Continuer la conversation...")
        self.command_input.setStyleSheet("border: none; background: transparent;")
        self.command_input.returnPressed.connect(self.send_panel_command)
        self.voice_waveform = VoiceWaveform()
        self.voice_waveform.setFixedSize(70, 30)
        self.mic_btn = QPushButton("🎤")
        self.mic_btn.setObjectName("mic")
        self.mic_btn.setFixedSize(36, 36)
        self.mic_btn.setToolTip("Dicter une commande")
        self.mic_btn.clicked.connect(self.handle_mic)
        self.send_btn = QPushButton("Envoyer")
        self.send_btn.setObjectName("primary")
        self.send_btn.clicked.connect(self.send_panel_command)
        input_row.addWidget(self.command_input)
        input_row.addWidget(self.voice_waveform)
        input_row.addWidget(self.mic_btn)
        input_row.addWidget(self.send_btn)

        mode_row = QHBoxLayout()
        mode_row.setContentsMargins(8, 8, 8, 0)
        mode_row.setSpacing(6)
        self.discussion_mode_btn = QPushButton("Discussion")
        self.discussion_mode_btn.setObjectName("modeButton")
        self.discussion_mode_btn.setCheckable(True)
        self.discussion_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.discussion_mode_btn.clicked.connect(
            lambda: self.app_window.dashboard_screen.set_interaction_mode("discussion", announce=False)
        )
        self.command_mode_btn = QPushButton("Commande")
        self.command_mode_btn.setObjectName("modeButton")
        self.command_mode_btn.setCheckable(True)
        self.command_mode_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.command_mode_btn.clicked.connect(
            lambda: self.app_window.dashboard_screen.set_interaction_mode("commande", announce=False)
        )
        mode_row.addWidget(self.discussion_mode_btn)
        mode_row.addWidget(self.command_mode_btn)

        self.composer = QFrame()
        self.composer.setObjectName("composer")
        self.composer.setLayout(input_row)

        panel_layout.addWidget(header)
        panel_layout.addWidget(self.conversation_view, 1)
        panel_layout.addLayout(mode_row)
        panel_layout.addWidget(self.composer)
        panel.setLayout(panel_layout)

        outer.addWidget(panel)
        self.setLayout(outer)

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.width() - self.width() - 30, screen.height() - self.height() - 80)

    def _header_mouse_press(self, event):
        self._drag_offset = event.globalPosition().toPoint() - self.pos()

    def _header_mouse_move(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def add_bubble(self, text, is_user, is_typing=False):
        return self.conversation_view.add_bubble(text, is_user, is_typing)

    def remove_bubble(self, row_widget):
        self.conversation_view.remove_bubble(row_widget)

    def show_panel(self):
        self.show()
        self.raise_()
        self.activateWindow()
        self.conversation_view.keep_latest_visible()
        self.command_input.setFocus()

    def send_panel_command(self):
        texte = self.command_input.text().strip()
        if not texte:
            return
        self.command_input.clear()
        self.app_window.dashboard_screen.submit_command(texte)

    def handle_mic(self):
        self.app_window.dashboard_screen.toggle_voice_dictation(self.command_input)
        self.show_panel()

    def set_input_enabled(self, enabled):
        self.command_input.setEnabled(enabled)
        self.send_btn.setEnabled(enabled)

    def set_mic_enabled(self, enabled):
        self.mic_btn.setEnabled(enabled)

    def set_voice_recording(self, recording):
        self.voice_waveform.setVisible(recording)
        self.voice_waveform.set_level(0.0)
        self.mic_btn.setText("■" if recording else "🎤")
        self.mic_btn.setToolTip("Arrêter la dictée" if recording else "Dicter une commande")

    def set_voice_level(self, level):
        self.voice_waveform.set_level(level)

    def set_interaction_mode(self, mode):
        is_command = mode == "commande"
        self.discussion_mode_btn.setChecked(not is_command)
        self.command_mode_btn.setChecked(is_command)
        if not self.command_input.placeholderText() in {"J'écoute...", "Transcription..."}:
            if is_command:
                self.command_input.setPlaceholderText("Commande à exécuter...")
            else:
                self.command_input.setPlaceholderText("Discussion libre...")


class FloatingBubble(QWidget):
    """
    Petite bulle circulaire IA, draggable, toujours au-dessus des autres
    fenetres. Reste visible quand la fenetre principale est masquee,
    et permet de rouvrir la conversation en un clic.
    """

    SIZE = 56

    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedSize(self.SIZE, self.SIZE)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        logo = LottieWidget("newlogo.json", self.SIZE - 8)
        glow = QGraphicsDropShadowEffect(logo)
        glow.setBlurRadius(24)
        glow.setOffset(0, 4)
        glow.setColor(QColor(14, 165, 233, 150))
        logo.setGraphicsEffect(glow)
        layout.addWidget(logo)

        self._drag_offset = QPoint()
        self._is_dragging = False

        screen = QApplication.primaryScreen().availableGeometry()
        self.move(screen.width() - self.SIZE - 24, screen.height() // 2)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
            self._is_dragging = False

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            self._is_dragging = True

    def mouseReleaseEvent(self, event):
        if not self._is_dragging:
            self.app_window.floating_assistant.show_panel()
        self._is_dragging = False


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        load_app_fonts()
        QApplication.instance().setFont(QFont("Outfit"))
        self.theme_mode = load_saved_theme_mode()
        palette = LIGHT_COLORS if self.theme_mode == "light" else DARK_COLORS
        COLORS.clear()
        COLORS.update(palette)
        QApplication.instance().setStyleSheet(build_style_sheet(COLORS))
        self.setWindowTitle("iArtios")
        self.setWindowIcon(make_lottie_icon("newlogo.json", 512))
        self.setGeometry(100, 70, 1100, 680)
        self.setMinimumSize(720, 560)
        self.theme_buttons = []
        self._transition_items = []

        self.ui_sounds = UiSounds(self)
        self.floating_assistant = FloatingAssistant(self)
        self.floating_bubble = FloatingBubble(self)

        self.stack = QStackedWidget()
        self.login_screen = LoginScreen(self)
        self.register_screen = RegisterScreen(self)
        self.profile_screen = ProfileCompletionScreen(self)
        self.transition_screen = TransitionLottieScreen(self)
        self.dashboard_screen = DashboardScreen(self)

        self.stack.addWidget(self.login_screen)
        self.stack.addWidget(self.register_screen)
        self.stack.addWidget(self.profile_screen)
        self.stack.addWidget(self.transition_screen)
        self.stack.addWidget(self.dashboard_screen)

        self.setCentralWidget(self.stack)

    def register_theme_button(self, button):
        self.theme_buttons.append(button)
        if hasattr(button, "set_theme_mode"):
            button.set_theme_mode(self.theme_mode)

    def closeEvent(self, event):
        dashboard = getattr(self, "dashboard_screen", None)
        if dashboard is not None:
            dashboard.stop_touchless_mode(announce=False)
            worker = getattr(dashboard, "_touchless_worker", None)
            if worker is not None and worker.isRunning():
                worker.wait(2500)
        super().closeEvent(event)

    def _fade_snapshot(self, parent, pixmap, duration=620):
        overlay = QLabel(parent)
        overlay.setPixmap(pixmap)
        overlay.setScaledContents(True)
        overlay.setGeometry(parent.rect())
        overlay.show()
        overlay.raise_()

        effect = QGraphicsOpacityEffect(overlay)
        overlay.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", overlay)
        animation.setDuration(duration)
        animation.setStartValue(1.0)
        animation.setEndValue(0.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        item = (overlay, effect, animation)
        self._transition_items.append(item)

        def cleanup():
            overlay.deleteLater()
            if item in self._transition_items:
                self._transition_items.remove(item)

        animation.finished.connect(cleanup)
        animation.start()

    def _slide_snapshot(self, parent, pixmap, direction, duration=620):
        overlay = QLabel(parent)
        overlay.setPixmap(pixmap)
        overlay.setScaledContents(True)
        overlay.setGeometry(parent.rect())
        overlay.show()
        overlay.raise_()

        animation = QPropertyAnimation(overlay, b"pos", overlay)
        animation.setDuration(duration)
        animation.setStartValue(QPoint(0, 0))
        animation.setEndValue(QPoint(-direction * parent.width(), 0))
        animation.setEasingCurve(QEasingCurve.Type.InOutCubic)
        item = (overlay, animation)
        self._transition_items.append(item)

        def cleanup():
            overlay.deleteLater()
            if item in self._transition_items:
                self._transition_items.remove(item)

        animation.finished.connect(cleanup)
        animation.start()

    def toggle_theme(self):
        snapshot = self.grab()
        self.theme_mode = "light" if self.theme_mode == "dark" else "dark"
        save_theme_mode(self.theme_mode)
        palette = LIGHT_COLORS if self.theme_mode == "light" else DARK_COLORS
        COLORS.clear()
        COLORS.update(palette)
        QApplication.instance().setStyleSheet(build_style_sheet(COLORS))

        next_mode = "Mode sombre" if self.theme_mode == "light" else "Mode clair"
        for button in self.theme_buttons:
            if hasattr(button, "set_theme_mode"):
                button.set_theme_mode(self.theme_mode)
            else:
                button.setText(next_mode)

        for conversation in self.findChildren(ConversationView):
            conversation.apply_theme(COLORS)
        self.floating_assistant.conversation_view.apply_theme(COLORS)

        for title in self.findChildren(FlyingLettersTitle):
            title.update()

        for frame in self.findChildren(QFrame):
            glow = getattr(frame, "_iartios_glow", None)
            if glow:
                glow_color = QColor(COLORS["accent"])
                glow_color.setAlpha(82 if self.theme_mode == "light" else 115)
                glow.setColor(glow_color)

        for widget in QApplication.allWidgets():
            widget.style().unpolish(widget)
            widget.style().polish(widget)
            widget.update()
        self._fade_snapshot(self, snapshot, 300)
        self.update()

    def show_screen(self, index):
        previous_index = self.stack.currentIndex()
        if previous_index == index:
            return

        snapshot = self.stack.grab()
        self.stack.setCurrentIndex(index)
        current = self.stack.currentWidget()
        current.ensurePolished()
        current.update()
        current.move(0, 0)
        self._fade_snapshot(self.stack, snapshot, 260)

    def play_transition(self, animation_file, target_index):
        self.show_screen(3)
        self.transition_screen.start(
            animation_file,
            lambda: self.show_screen(target_index)
        )

    def logout(self):
        self.dashboard_screen.stop_touchless_mode(announce=False)
        self.floating_bubble.hide()
        self.floating_assistant.hide()
        self.dashboard_screen.process_strip.stop()
        self.dashboard_screen.conversation_view.clear_messages()
        self.floating_assistant.conversation_view.clear_messages()
        self.dashboard_screen.command_input.clear()
        self.dashboard_screen.command_input.setEnabled(True)
        self.floating_assistant.command_input.clear()
        self.floating_assistant.set_input_enabled(True)
        self.play_transition("bye.json", 0)

    def broadcast_bubble(self, text, is_user, is_typing=False):
        """
        Ajoute une bulle a la fois dans le tableau de bord ET dans le panneau
        flottant : c'est TOUJOURS la meme conversation, peu importe la vue
        que l'utilisateur regarde a un instant donne.
        Retourne un tuple (bulle_dashboard, bulle_flottante) a passer a
        broadcast_remove() si besoin de la retirer plus tard (ex: message
        "en train d'écrire").
        """
        row_dashboard = self.dashboard_screen.conversation_view.add_bubble(text, is_user, is_typing)
        row_floating = self.floating_assistant.conversation_view.add_bubble(text, is_user, is_typing)
        return (row_dashboard, row_floating)

    def broadcast_remove(self, pair):
        if not pair:
            return
        row_dashboard, row_floating = pair
        self.dashboard_screen.conversation_view.remove_bubble(row_dashboard)
        self.floating_assistant.conversation_view.remove_bubble(row_floating)

    def broadcast_mark_latest_user_seen(self):
        self.dashboard_screen.conversation_view.mark_latest_user_seen()
        self.floating_assistant.conversation_view.mark_latest_user_seen()

    def activate_floating_mode(self):
        """Cache la fenetre principale et ne laisse que la bulle IA visible."""
        self.hide()
        self.floating_bubble.show()

    def restore_main_window(self):
        """Fait revenir l'app complete, cache la bulle et le panneau flottant."""
        self.floating_bubble.hide()
        self.floating_assistant.hide()
        self.show()
        self.raise_()
        self.activateWindow()


if __name__ == "__main__":
    try:
        with LOG_PATH.open("a", encoding="utf-8") as crash_log:
            faulthandler.enable(crash_log)
            log_debug("Starting iArtios desktop app")
            configure_application_identity()
            app = SafeApplication(sys.argv)
            app.setApplicationName("iArtios")
            app.setApplicationDisplayName("iArtios")
            app.setWindowIcon(make_lottie_icon("newlogo.json", 512))
            app.setStyleSheet(STYLE_SHEET)
            window = MainWindow()
            window.show()
            sys.exit(app.exec())
    except Exception:
        log_debug(f"Startup error:\n{traceback.format_exc()}")
        raise
