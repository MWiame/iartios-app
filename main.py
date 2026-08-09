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
import http.server
import socketserver
import webbrowser
import urllib.parse
from pathlib import Path
from agent import traiter_commande
from touchless import TouchlessWorker
from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout, QBoxLayout,
    QLineEdit, QPushButton, QLabel, QStackedWidget, QScrollArea, QCalendarWidget,
    QFrame, QListWidget, QListWidgetItem, QGraphicsDropShadowEffect, QDialog,
    QGraphicsOpacityEffect, QSizePolicy, QGridLayout, QDateTimeEdit
)
from PyQt6.QtCore import (
    Qt, QPoint, QPointF, QSize, QThread, pyqtSignal, QTimer, QRect, QRectF,
    QElapsedTimer, QVariantAnimation, QPropertyAnimation, QEasingCurve, QDate, QTime, QDateTime,
    QCoreApplication,
    pyqtProperty
)
from PyQt6.QtGui import (
    QPainter, QColor, QFont, QFontDatabase, QFontMetricsF,
    QPainterPath, QLinearGradient, QRadialGradient, QIcon, QPixmap, QPen, QBrush, QCursor, QPolygonF
)
from PyQt6.QtSvg import QSvgRenderer
from lottie.exporters.svg import export_svg
from lottie.parsers.tgs import parse_tgs
import requests

# ----------------------------------------------------------------
# URL du backend Flask (doit tourner en parallele : python3 app.py)
# ----------------------------------------------------------------
BACKEND_URL = "http://127.0.0.1:5000"

# ----------------------------------------------------------------
# Backend embarqué : on lance l'exécutable Flask compilé (backend_bin/)
# automatiquement au démarrage, pour que l'utilisateur n'ait jamais besoin
# d'ouvrir un terminal ou d'installer quoi que ce soit d'autre.
# ----------------------------------------------------------------
_BACKEND_PROCESS = None


def _backend_executable_path():
    """Chemin de l'exécutable backend, que l'app soit lancée depuis les
    sources (python3 main.py) ou depuis le .app packagé par PyInstaller."""
    if getattr(sys, "frozen", False):
        base_dir = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    else:
        base_dir = ASSET_DIR
    name = "iartios-backend.exe" if sys.platform.startswith("win") else "iartios-backend"
    return base_dir / "backend_bin" / name


def _backend_already_running():
    try:
        response = requests.get(f"{BACKEND_URL}/historique", params={"utilisateur_id": 0}, timeout=0.5)
        return response.status_code in (200, 400, 404)
    except requests.exceptions.RequestException:
        return False


def start_embedded_backend():
    """Démarre le backend local s'il n'est pas déjà lancé."""
    global _BACKEND_PROCESS

    if _backend_already_running():
        log_debug("Backend déjà actif, pas de nouveau lancement.")
        return

    executable = _backend_executable_path()
    if not executable.exists():
        log_debug(f"Backend embarqué introuvable à {executable} (mode développement sans build ?)")
        return

    try:
        _BACKEND_PROCESS = subprocess.Popen(
            [str(executable)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        log_debug(f"Backend embarqué démarré (PID {_BACKEND_PROCESS.pid}).")
    except OSError as error:
        log_debug(f"Impossible de démarrer le backend embarqué : {error}")
 

def stop_embedded_backend():
    global _BACKEND_PROCESS
    if _BACKEND_PROCESS is None:
        return
    try:
        _BACKEND_PROCESS.terminate()
        _BACKEND_PROCESS.wait(timeout=3)
    except Exception:
        try:
            _BACKEND_PROCESS.kill()
        except Exception:
            pass
    _BACKEND_PROCESS = None
    
    
def request_with_retry(method, url, retries=20, delay=0.5, **kwargs):
    """Réessaie automatiquement en cas d'erreur de connexion, pour laisser
    le temps au backend embarqué de finir de démarrer sans afficher
    d'erreur inutile juste après le lancement de l'app."""
    last_error = None
    for attempt in range(retries):
        try:
            return method(url, **kwargs)
        except requests.exceptions.ConnectionError as error:
            last_error = error
            time.sleep(delay)
    raise last_error
    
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
            # Les versions récentes du backend peuvent conserver le fil complet.
            # On reste compatible avec les anciennes entrées (un seul échange).
            messages = entry.get("messages")
            if isinstance(messages, list):
                normalized_messages = []
                for message in messages:
                    if not isinstance(message, dict):
                        continue
                    text = str(message.get("conversation") or message.get("question") or "")
                    answer = str(message.get("resultat") or message.get("reponse") or "")
                    reply = str(message.get("message") or "")
                    if text or answer or reply:
                        normalized_messages.append({
                            "conversation": text,
                            "resultat": answer,
                            "message": reply,
                        })
                if normalized_messages:
                    normalized["messages"] = normalized_messages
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
            "messages": entry.get("messages", []),
        }, timeout=5)
        if response.status_code not in {200, 201}:
            return None
        payload = response_payload(response)
        return payload.get("id") if isinstance(payload, dict) else None
    except requests.exceptions.RequestException:
        return None


def update_backend_history_entry(account, entry):
    """Met à jour le fil distant sans créer une nouvelle ligne d'historique."""
    user_id = account_user_id(account)
    history_id = entry.get("id") or entry.get("history_id") or entry.get("historique_id")
    if not user_id or not history_id:
        return False

    payload = {
        "utilisateur_id": user_id,
        "user_id": user_id,
        "conversation": entry.get("conversation", ""),
        "commande": entry.get("conversation", ""),
        "resultat": entry.get("resultat", ""),
        "reponse": entry.get("resultat", ""),
        "messages": entry.get("messages", []),
    }
    for method in (requests.patch, requests.put):
        try:
            response = method(f"{BACKEND_URL}/historique/item/{history_id}", json=payload, timeout=5)
            if response.status_code in {200, 204}:
                return True
        except requests.exceptions.RequestException:
            return False
    return False


def update_backend_history_async(account, entry):
    """Synchronise un fil enrichi sans bloquer l'interface Qt."""
    account_snapshot = dict(account or {})
    entry_snapshot = {
        **dict(entry or {}),
        "messages": [dict(message) for message in (entry or {}).get("messages", []) if isinstance(message, dict)],
    }
    threading.Thread(
        target=update_backend_history_entry,
        args=(account_snapshot, entry_snapshot),
        daemon=True,
    ).start()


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

QPushButton#googleButton {
    background-color: __SURFACE__;
    color: __TEXT__;
    border: 1px solid __BORDER__;
    border-radius: 15px;
    padding: 12px 16px;
    font-size: 14px;
    font-weight: 700;
}

QPushButton#googleButton:hover {
    background-color: __SURFACE_HOVER__;
    border: 1px solid __CYAN__;
    color: __CYAN__;
}

QPushButton#forgotPassword {
    background: transparent;
    color: __MUTED__;
    border: none;
    padding: 3px;
    font-size: 13px;
    font-weight: 650;
    text-align: center;
}

QPushButton#forgotPassword:hover {
    color: __CYAN__;
   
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
    background-color: __SURFACE_SOFT__;
    border: 1px solid __BORDER__;
    border-radius: 16px;
}

QFrame#composer:hover {
    border: 1px solid __BORDER_FOCUS__;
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
    background: transparent;
    border: none;
}

QFrame#accountPanel:hover {
    border: none;
}

QFrame#settingsField {
    background: transparent;
    border: none;
    border-bottom: 1px solid __BORDER__;
}

QFrame#settingsField:hover {
    border-bottom: 1px solid __ACCENT__;
}

QFrame#activityRail {
    background: transparent;
    border: none;
    border-left: 2px solid __CYAN__;
}

QFrame#settingsField QLineEdit {
    background: transparent;
    border: none;
    border-radius: 0;
    padding: 2px 0 9px 0;
    font-size: 15px;
}

QFrame#settingsField QLineEdit:focus {
    background: transparent;
    border: none;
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
    background: transparent;
    border: none;
    border-right: 3px solid __ACCENT__;
}

QFrame#bubbleAgent {
    background: transparent;
    border: none;
    border-left: 3px solid __CYAN__;
}

QFrame#bubbleTyping {
    background: transparent;
    border: none;
    border-left: 3px solid __BORDER_FOCUS__;
}

QLabel#bubbleTextUser {
    color: __TEXT__;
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


class ModeIconButton(QPushButton):
    """Icône de mode compacte avec une animation douce au survol et à l'activation."""

    def __init__(self, icon, tooltip, accent, checkable=True, parent=None):
        super().__init__("", parent)
        self.icon = icon
        self.accent = accent
        self._hover = 0.0
        self.setToolTip(tooltip)
        self.setCheckable(checkable)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(46, 46)
        self._hover_animation = QVariantAnimation(self)
        self._hover_animation.setDuration(180)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._hover_animation.valueChanged.connect(self._set_hover)
        self.toggled.connect(lambda _checked: self.update())

    def _set_hover(self, value):
        self._hover = float(value)
        self.update()

    def enterEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover)
        self._hover_animation.setEndValue(1.0)
        self._hover_animation.start()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover)
        self._hover_animation.setEndValue(0.0)
        self._hover_animation.start()
        super().leaveEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        accent = QColor(self.accent)
        if self.isChecked():
            fill = QColor(accent)
            fill.setAlpha(220)
            pen = QColor("#FFFFFF")
            icon_color = QColor("#FFFFFF")
        else:
            fill = QColor(COLORS["surface_hover"] if self._hover else COLORS["surface_soft"])
            pen = QColor(accent if self._hover else COLORS["border"])
            icon_color = QColor(COLORS["text"])
        painter.setPen(QPen(pen, 1.2 + self._hover))
        painter.setBrush(fill)
        painter.drawEllipse(rect)
        if self._hover and not self.isChecked():
            glow = QColor(accent)
            glow.setAlpha(int(42 * self._hover))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(rect.adjusted(5, 5, -5, -5))
        painter.setPen(icon_color)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        icon_rect = rect.adjusted(12, 12, -12, -12)
        if self.icon == "discussion":
            painter.setPen(QPen(icon_color, 2.1, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawRoundedRect(icon_rect.adjusted(0, 1, 0, -3), 5, 5)
            painter.drawLine(
                QPointF(icon_rect.left() + 5, icon_rect.bottom() - 2),
                QPointF(icon_rect.left() + 8, icon_rect.bottom() + 3),
            )
            for ratio in (0.30, 0.50, 0.70):
                painter.setBrush(icon_color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(QPointF(icon_rect.left() + icon_rect.width() * ratio, icon_rect.center().y()), 1.35, 1.35)
        elif self.icon == "command":
            painter.setPen(QPen(icon_color, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            points = [
                QPointF(icon_rect.center().x() + 1, icon_rect.top()),
                QPointF(icon_rect.left() + 5, icon_rect.center().y() + 1),
                QPointF(icon_rect.center().x() - 1, icon_rect.center().y() + 1),
                QPointF(icon_rect.center().x() - 2, icon_rect.bottom()),
                QPointF(icon_rect.right() - 5, icon_rect.center().y() - 1),
                QPointF(icon_rect.center().x() + 1, icon_rect.center().y() - 1),
            ]
            painter.drawPolyline(QPolygonF(points))
        elif self.icon in {"mic", "recording"}:
            if self.icon == "recording":
                painter.setBrush(icon_color)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.drawEllipse(icon_rect.center(), 5.0, 5.0)
                return
            mic = QRectF(icon_rect.center().x() - 3.6, icon_rect.top(), 7.2, icon_rect.height() * 0.60)
            painter.setPen(QPen(icon_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawRoundedRect(mic, 3.6, 3.6)
            painter.drawArc(
                QRectF(icon_rect.center().x() - 7.4, icon_rect.top() + 3, 14.8, icon_rect.height() * 0.68),
                200 * 16,
                140 * 16,
            )
            painter.drawLine(
                QPointF(icon_rect.center().x(), icon_rect.bottom() - 5),
                QPointF(icon_rect.center().x(), icon_rect.bottom()),
            )
            painter.drawLine(
                QPointF(icon_rect.center().x() - 4, icon_rect.bottom()),
                QPointF(icon_rect.center().x() + 4, icon_rect.bottom()),
            )
        elif self.icon == "touch":
            painter.setPen(QPen(icon_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            pointer = QPolygonF([
                QPointF(icon_rect.left() + 2, icon_rect.top()),
                QPointF(icon_rect.left() + 2, icon_rect.bottom() - 2),
                QPointF(icon_rect.left() + 6, icon_rect.bottom() - 7),
                QPointF(icon_rect.left() + 10, icon_rect.bottom()),
                QPointF(icon_rect.right() - 1, icon_rect.bottom() - 3),
                QPointF(icon_rect.left() + 8, icon_rect.center().y() + 1),
            ])
            painter.drawPolyline(pointer)
        elif self.icon == "keyboard":
            painter.setPen(QPen(icon_color, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            painter.drawRoundedRect(icon_rect.adjusted(0, 2, 0, -2), 3, 3)
            for row in range(2):
                for col in range(4):
                    painter.drawPoint(
                        QPointF(icon_rect.left() + 4 + col * 4.2, icon_rect.top() + 7 + row * 4.2)
                    )
            painter.drawLine(
                QPointF(icon_rect.left() + 5, icon_rect.bottom() - 5),
                QPointF(icon_rect.right() - 5, icon_rect.bottom() - 5),
            )
        else:
            painter.setPen(QPen(icon_color, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawEllipse(icon_rect)
            painter.drawLine(icon_rect.center(), QPointF(icon_rect.center().x(), icon_rect.top() + 5))
            painter.drawLine(icon_rect.center(), QPointF(icon_rect.right() - 5, icon_rect.center().y() + 3))


class CommandAtmosphereWidget(QWidget):
    """Noyau LED animé affiché lorsque l'agent est prêt à exécuter une commande."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.phase = 0.0
        self.setMinimumSize(320, 300)
        self.setMaximumSize(520, 460)
        self.timer = QTimer(self)
        self.timer.setInterval(16)
        self.timer.timeout.connect(safe_timer_call(self, self._advance))
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def _advance(self):
        self.phase = (self.phase + 0.007) % 1.0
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
        center = QPointF(self.width() / 2, self.height() * 0.43)
        radius = min(self.width(), self.height()) * 0.22

        for ring_index, scale in enumerate((1.72, 1.34, 1.0)):
            ring = QColor(COLORS["cyan"] if ring_index % 2 == 0 else COLORS["green"])
            ring.setAlpha(38 + ring_index * 20)
            painter.setPen(QPen(ring, 1.2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(center, radius * scale, radius * scale)

        for index in range(18):
            angle = (index / 18) * math.tau + self.phase * math.tau * (1.0 if index % 2 else -0.55)
            orbit = radius * (1.36 if index % 2 else 1.72)
            point = QPointF(center.x() + math.cos(angle) * orbit, center.y() + math.sin(angle) * orbit)
            led = QColor(COLORS["green"] if index % 3 else COLORS["cyan"])
            led.setAlpha(145 + int(95 * (math.sin(angle * 2 + self.phase * math.tau) + 1) / 2))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(led)
            painter.drawEllipse(point, 3.2 if index % 2 else 2.2, 3.2 if index % 2 else 2.2)

        core = QRadialGradient(center, radius * 0.92)
        core.setColorAt(0.0, QColor("#E7FBFF"))
        core.setColorAt(0.20, QColor(COLORS["cyan"]))
        core.setColorAt(0.58, QColor(COLORS["accent"]))
        core.setColorAt(1.0, QColor(COLORS["background"]))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(core)
        painter.drawEllipse(center, radius * 0.88, radius * 0.88)

        painter.setPen(QColor(COLORS["text"]))
        label_font = QFont("Outfit")
        label_font.setWeight(QFont.Weight.Black)
        label_font.setPixelSize(18)
        painter.setFont(label_font)
        painter.drawText(QRectF(0, center.y() + radius * 2.0, self.width(), 30), Qt.AlignmentFlag.AlignCenter, "COMMAND CENTER")
        painter.setPen(QColor(COLORS["muted"]))
        caption_font = QFont("Outfit")
        caption_font.setPixelSize(13)
        painter.setFont(caption_font)
        painter.drawText(QRectF(0, center.y() + radius * 2.0 + 30, self.width(), 25), Qt.AlignmentFlag.AlignCenter, "Prêt à transformer une intention en action")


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
        self._selected = False
        self.setStyleSheet("background: transparent; border: none;")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 4, 5, 4)
        layout.setSpacing(5)

        self.label = QLabel(title)
        self.label.setObjectName("historyItemLabel")
        self.label.setToolTip(tooltip)
        self.label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.set_selected(False)

        self.trash = AnimatedTrashButton()
        self.trash.setFixedSize(28, 28)
        self.trash.setToolTip("Supprimer uniquement cette conversation")
        self.trash.clicked.connect(delete_callback)

        self.trash_opacity = QGraphicsOpacityEffect(self.trash)
        self.trash_opacity.setOpacity(0.0)
        self.trash.setGraphicsEffect(self.trash_opacity)
        # Le bouton doit rester actif lorsque le pointeur quitte la ligne pour
        # venir dessus ; seule sa visibilité est animée.
        self.trash.setEnabled(True)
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
        self._animate_trash(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._animate_trash(0.0)
        super().leaveEvent(event)

    def set_selected(self, selected):
        """Distingue l'échange actif sans assombrir les autres lignes."""
        self._selected = bool(selected)
        inactive = "#BFC9D6" if COLORS["background"].lower() != "#ffffff" else "#6B7280"
        color = COLORS["text"] if self._selected else inactive
        weight = 750 if self._selected else 600
        self.label.setStyleSheet(
            f"color: {color}; background: transparent; border: none; "
            f"font-size: 13px; font-weight: {weight};"
        )
        if self._selected:
            self.setStyleSheet(
                f"background-color: {COLORS['surface_hover']}; "
                f"border-left: 2px solid {COLORS['accent']}; border-radius: 9px;"
            )
        else:
            self.setStyleSheet("background: transparent; border: none;")


def show_success_toast(parent, message, title_text="Action effectuée"):
    """Confirmation visuelle courte après une action réussie."""
    toast = QFrame(parent)
    toast.setFixedSize(350, 70)
    toast.setStyleSheet(f"""
        QFrame {{
            background-color: {COLORS['surface_soft']};
            border: 1px solid {COLORS['success']};
            border-radius: 18px;
        }}
        QLabel#toastIcon {{
            color: white;
            background-color: {COLORS['success']};
            border: none;
            border-radius: 16px;
            font-size: 17px;
            font-weight: 850;
        }}
        QLabel#toastTitle {{
            color: {COLORS['text']};
            background: transparent;
            border: none;
            font-size: 13px;
            font-weight: 800;
        }}
        QLabel#toastCopy {{
            color: {COLORS['muted']};
            background: transparent;
            border: none;
            font-size: 12px;
        }}
    """)
    layout = QHBoxLayout(toast)
    layout.setContentsMargins(14, 11, 16, 11)
    layout.setSpacing(10)
    icon = QLabel("✓")
    icon.setObjectName("toastIcon")
    icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
    icon.setFixedSize(32, 32)
    copy = QVBoxLayout()
    copy.setSpacing(1)
    title = QLabel(title_text)
    title.setObjectName("toastTitle")
    detail = QLabel(message)
    detail.setObjectName("toastCopy")
    copy.addWidget(title)
    copy.addWidget(detail)
    layout.addWidget(icon)
    layout.addLayout(copy, 1)

    toast.move(max(18, parent.width() - toast.width() - 28), 24)
    opacity = QGraphicsOpacityEffect(toast)
    opacity.setOpacity(0.0)
    toast.setGraphicsEffect(opacity)
    enter = QPropertyAnimation(opacity, b"opacity", toast)
    enter.setDuration(180)
    enter.setStartValue(0.0)
    enter.setEndValue(1.0)
    enter.setEasingCurve(QEasingCurve.Type.OutCubic)
    leave = QPropertyAnimation(opacity, b"opacity", toast)
    leave.setDuration(220)
    leave.setStartValue(1.0)
    leave.setEndValue(0.0)
    leave.setEasingCurve(QEasingCurve.Type.InCubic)
    leave.finished.connect(toast.deleteLater)
    toast.show()
    toast.raise_()
    enter.start()
    QTimer.singleShot(2200, leave.start)


class ThemedDeleteDialog(QDialog):
    """Confirmation de suppression intégrée au thème iArtios."""

    def __init__(self, detail="", clear_all=False, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Confirmer la suppression")
        self.setModal(True)
        self.setWindowFlags(Qt.WindowType.Dialog | Qt.WindowType.FramelessWindowHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFixedWidth(448)
        self.setObjectName("deleteDialog")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 10, 10, 10)
        card = QFrame()
        self.card = card
        card.setObjectName("deleteDialogCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(16)
        outer.addWidget(card)

        title = QLabel(
            "Voulez-vous vraiment vider l’historique ?"
            if clear_all else "Voulez-vous vraiment supprimer cette conversation ?"
        )
        title.setObjectName("deleteDialogTitle")

        description = QLabel(
            "Cette action supprimera toutes les conversations affichées."
            if clear_all
            else (detail or "Cette conversation sera supprimée de l’historique.")
        )
        description.setObjectName("deleteDialogDescription")
        description.setWordWrap(True)

        header = QHBoxLayout()
        header.setSpacing(13)
        icon = QLabel("×")
        icon.setObjectName("deleteDialogIcon")
        icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon.setFixedSize(44, 44)
        copy = QVBoxLayout()
        copy.setSpacing(5)
        copy.addWidget(title)
        copy.addWidget(description)
        header.addWidget(icon)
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
                background: transparent;
            }}
            QFrame#deleteDialogCard {{
                background-color: {COLORS['surface_soft']};
                border: 1px solid {COLORS['border']};
                border-radius: 20px;
            }}
            QLabel#deleteDialogIcon {{
                color: white;
                background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 1,
                    stop: 0 {COLORS['danger']}, stop: 1 #E11D48);
                border-radius: 22px;
                font-size: 28px;
                font-weight: 400;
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
                background: qlineargradient(x1: 0, y1: 0, x2: 1, y2: 0,
                    stop: 0 {COLORS['danger']}, stop: 1 #E11D48);
                border: none;
                border-radius: 14px;
                padding: 11px 18px;
                font-size: 13px;
                font-weight: 750;
            }}
            QPushButton#deleteConfirmButton:hover {{
                border: 1px solid #FDA4AF;
            }}
        """)

        self._card_opacity = QGraphicsOpacityEffect(card)
        self._card_opacity.setOpacity(0.0)
        card.setGraphicsEffect(self._card_opacity)
        self._card_entrance = QPropertyAnimation(self._card_opacity, b"opacity", self)
        self._card_entrance.setDuration(200)
        self._card_entrance.setStartValue(0.0)
        self._card_entrance.setEndValue(1.0)
        self._card_entrance.setEasingCurve(QEasingCurve.Type.OutCubic)

    def showEvent(self, event):
        super().showEvent(event)
        self._card_entrance.start()


class CelebrationBubblesWidget(QWidget):
    """Étincelles colorées, légères et animées derrière le robot d'accueil."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.setInterval(32)
        self.timer.timeout.connect(self.update)
        self.bubbles = (
            (0.14, 0.22, 4, QColor("#38BDF8"), 0.75, 0.2),
            (0.80, 0.18, 3, QColor("#F4C542"), 0.95, 1.7),
            (0.10, 0.64, 3, QColor("#22C55E"), 0.62, 3.0),
            (0.86, 0.68, 5, QColor("#0EA5E9"), 0.55, 4.5),
            (0.27, 0.84, 3, QColor("#F4C542"), 1.05, 5.4),
            (0.71, 0.88, 4, QColor("#22C55E"), 0.80, 2.7),
            (0.22, 0.43, 3, QColor("#38BDF8"), 1.15, 4.0),
        )

    def start(self):
        self.clock.start()
        self.timer.start()
        self.show()

    def stop(self):
        self.timer.stop()
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        seconds = (self.clock.elapsed() / 1000) if self.clock.isValid() else 0.0
        for relative_x, relative_y, radius, color, speed, offset in self.bubbles:
            wave = math.sin(seconds * speed * 2.1 + offset)
            flash = (math.sin(seconds * speed * 3.4 + offset) + 1) / 2
            center = QPointF(
                relative_x * self.width() + wave * 12,
                relative_y * self.height() - math.cos(seconds * speed + offset) * 10,
            )
            size = radius * (0.78 + flash * 0.36)
            glow = QColor(color)
            glow.setAlpha(int(20 + flash * 28))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(glow)
            painter.drawEllipse(center, size * 3.2, size * 3.2)
            bright = QColor(color)
            bright.setAlpha(int(130 + flash * 110))
            painter.setPen(QPen(bright, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawLine(center - QPointF(size * 1.8, 0), center + QPointF(size * 1.8, 0))
            painter.drawLine(center - QPointF(0, size * 1.8), center + QPointF(0, size * 1.8))
            painter.setBrush(QColor(255, 255, 255, int(175 + flash * 70)))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(center, max(1.5, size * 0.55), max(1.5, size * 0.55))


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
        if not path.exists():
            return None
        try:
            if sys.platform.startswith("win"):
                import winsound
                winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC)
                return None
            command = ["afplay", str(path)] if sys.platform == "darwin" else ["paplay", str(path)]
            return subprocess.Popen(
                command,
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
        if self.clock.isValid() and self.clock.elapsed() >= 650:
            self.timer.stop()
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
        progress = self._ease_out_cubic(elapsed / 520)

        for line_index, line in enumerate(self.lines):
            rendered_width = metrics.horizontalAdvance(line)
            if self.align == "left":
                x = 0.0
            else:
                x = max(0.0, (available_width - rendered_width) / 2)
            baseline = first_baseline + line_index * line_height
            y_offset = 12 * (1 - progress)
            line_center = QPointF(x + rendered_width / 2, baseline - metrics.ascent() / 2)

            painter.save()
            painter.setOpacity(progress)
            painter.translate(line_center.x(), line_center.y() + y_offset)
            painter.translate(-rendered_width / 2, metrics.ascent() / 2)
            gradient = QLinearGradient(0, 0, rendered_width, 0)
            gradient.setColorAt(0.0, self._gradient_color(0.05))
            gradient.setColorAt(0.55, self._gradient_color(0.48))
            gradient.setColorAt(1.0, self._gradient_color(0.90))
            painter.setPen(QPen(QBrush(gradient), 1))
            painter.drawText(QPointF(0, 0), line)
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
        # Le visuel doit pouvoir se contracter sur une petite fenêtre au lieu
        # de forcer une grande zone vide ou de repousser le formulaire.
        self.setMinimumWidth(300)
        self.setMinimumHeight(0)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 18, 12)
        layout.setSpacing(4)

        is_register = mode == "register"
        eyebrow = QLabel("BIENVENUE" if is_register else "AGENT IA")
        eyebrow.setObjectName("eyebrow")
        eyebrow.setAlignment(Qt.AlignmentFlag.AlignCenter)

        title = ModernAuthTitle(
            "L'IA qui passe\nà l'action."
            if is_register
            else "Ravi de vous\nrevoir."
        )
        self.title = title

        copy = QLabel(
            (
                "Un agent qui exécute vos commandes, pas seulement qui en parle."
            )
            if is_register
            else (
                "Votre agent reste prêt à agir, à tout moment."
            )
        )
        copy.setObjectName("heroCopy")
        copy.setTextFormat(Qt.TextFormat.PlainText)
        copy.setWordWrap(True)
        copy.setAlignment(Qt.AlignmentFlag.AlignCenter)

        robot = LottieWidget("robot.json")
       
        robot.setMinimumSize(300, 340)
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


GOOGLE_G_SVG = """
<svg width="18" height="18" viewBox="0 0 48 48" xmlns="http://www.w3.org/2000/svg">
<path fill="#FFC107" d="M43.611,20.083H42V20H24v8h11.303c-1.649,4.657-6.08,8-11.303,8c-6.627,0-12-5.373-12-12
c0-6.627,5.373-12,12-12c3.059,0,5.842,1.154,7.961,3.039l5.657-5.657C34.046,6.053,29.268,4,24,4C12.955,4,4,12.955,4,24
c0,11.045,8.955,20,20,20c11.045,0,20-8.955,20-20C44,22.659,43.862,21.35,43.611,20.083z"/>
<path fill="#FF3D00" d="M6.306,14.691l6.571,4.819C14.655,15.108,18.961,12,24,12c3.059,0,5.842,1.154,7.961,3.039
l5.657-5.657C34.046,6.053,29.268,4,24,4C16.318,4,9.656,8.337,6.306,14.691z"/>
<path fill="#4CAF50" d="M24,44c5.166,0,9.86-1.977,13.409-5.192l-6.19-5.238C29.211,35.091,26.715,36,24,36
c-5.202,0-9.619-3.317-11.283-7.946l-6.522,5.025C9.505,39.556,16.227,44,24,44z"/>
<path fill="#1976D2" d="M43.611,20.083H42V20H24v8h11.303c-0.792,2.237-2.231,4.166-4.087,5.571
c0.001-0.001,0.002-0.001,0.003-0.002l6.19,5.238C36.971,39.205,44,34,44,24C44,22.659,43.862,21.35,43.611,20.083z"/>
</svg>
"""


def make_google_icon(size=18):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(GOOGLE_G_SVG.encode("utf-8")).render(painter, QRectF(0, 0, size, size))
    painter.end()
    return QIcon(pixmap)

LOCK_SVG = """
<svg width="14" height="14" viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">
<path d="M6 10V8a6 6 0 1 1 12 0v2h1a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h1zm2 0h8V8a4 4 0 1 0-8 0v2z" fill="#38BDF8"/>
</svg>
"""


def make_lock_icon(size=14):
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(LOCK_SVG.encode("utf-8")).render(painter, QRectF(0, 0, size, size))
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

        self.welcome_label = QLabel(self.scroll.viewport())
        self.welcome_label.setObjectName("conversationWelcome")
        self.welcome_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.welcome_label.setWordWrap(True)
        self.welcome_label.setVisible(False)
        self.welcome_label.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.welcome_label.setAutoFillBackground(False)
        self.welcome_label.setStyleSheet(
            f"color: {COLORS['cyan']}; font-size: 32px; font-weight: 850; background: transparent;"
        )
        self.welcome_glow = QGraphicsDropShadowEffect(self.welcome_label)
        self.welcome_glow.setBlurRadius(28)
        self.welcome_glow.setOffset(0, 0)
        glow_color = QColor(COLORS["accent"])
        glow_color.setAlpha(160)
        self.welcome_glow.setColor(glow_color)
        self.welcome_label.setGraphicsEffect(self.welcome_glow)

        layout.addWidget(self.scroll)
        self.setLayout(layout)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "welcome_label"):
            self.welcome_label.setGeometry(self.scroll.viewport().rect().adjusted(32, 0, -32, 0))

    def set_welcome(self, text):
        self.welcome_label.setText(text)
        self.welcome_label.setGeometry(self.scroll.viewport().rect().adjusted(32, 0, -32, 0))
        self.welcome_label.setVisible(bool(text))
        if text:
            self.welcome_label.raise_()

    def hide_welcome(self):
        if self.welcome_label.isVisible():
            self.welcome_label.hide()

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
        if hasattr(self, "welcome_label"):
            self.welcome_label.setStyleSheet(
                f"color: {colors['cyan']}; font-size: 32px; font-weight: 850; background: transparent;"
            )
            self.welcome_glow.setColor(QColor(colors["accent"]))

    def add_bubble(self, text, is_user, is_typing=False, animate_text=False):
        self.hide_welcome()
        row = QHBoxLayout()
        bubble = MessageBubble(text, is_user=is_user, is_typing=is_typing, animate_text=animate_text)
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

    def add_music_mood_choices(self, choices, on_choice):
        """Ajoute des choix d'ambiance directement dans le fil de discussion."""
        card = QFrame()
        card.setObjectName("musicMoodChoices")
        card.setStyleSheet(f"""
            QFrame#musicMoodChoices {{
                background: {COLORS['surface_soft']};
                border: 1px solid {COLORS['border']};
                border-radius: 14px;
            }}
            QPushButton {{
                color: {COLORS['text']};
                background: {COLORS['surface']};
                border: 1px solid {COLORS['border']};
                border-radius: 11px;
                padding: 7px 10px;
                font-size: 12px;
                font-weight: 650;
            }}
            QPushButton:hover {{
                background: {COLORS['surface_hover']};
                border-color: {COLORS['accent']};
            }}
            QPushButton:disabled {{ color: {COLORS['muted']}; }}
        """)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 12)
        card_layout.setSpacing(8)
        title = QLabel("Choisis une ambiance")
        title.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px; font-weight: 700;")
        card_layout.addWidget(title)

        buttons = []
        choices_layout = QGridLayout()
        choices_layout.setSpacing(7)
        for index, (label, query) in enumerate(choices):
            button = QPushButton(label)
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            buttons.append(button)

            def select_mood(_checked=False, selected_query=query):
                for choice_button in buttons:
                    choice_button.setEnabled(False)
                on_choice(selected_query)

            button.clicked.connect(select_mood)
            choices_layout.addWidget(button, index // 2, index % 2)
        card_layout.addLayout(choices_layout)

        row = QHBoxLayout()
        row.addWidget(card)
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
    def __init__(self, text, is_user=False, is_typing=False, animate_text=False):
        super().__init__()
        self.is_user = is_user
        self.is_typing = is_typing
        self.sent_time = QTime.currentTime().toString("HH:mm")
        if is_typing:
            self.setObjectName("bubbleTyping")
        else:
            self.setObjectName("bubbleUser" if is_user else "bubbleAgent")
        layout = QVBoxLayout()
        # Des messages ouverts et larges : pas de cartes ni de rectangles
        # autour du texte, seulement un repère discret sur le côté.
        layout.setContentsMargins(14, 8, 14, 6)
        label = QLabel("")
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
        self.message_label = label
        self._reveal_timer = None
        if animate_text and not is_typing:
            self._reveal_text = text
            self._reveal_index = 0
            self._reveal_timer = QTimer(self)
            self._reveal_timer.setInterval(22)
            self._reveal_timer.timeout.connect(self._reveal_next_character)
            self._reveal_timer.start()
        else:
            label.setText(text)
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
        # Une largeur généreuse réduit la hauteur des réponses longues. Qt
        # réduit toujours le message automatiquement dans le panneau flottant.
        self.setMaximumWidth(780)

    def _reveal_next_character(self):
        self._reveal_index += 1
        self.message_label.setText(self._reveal_text[:self._reveal_index])
        if self._reveal_index >= len(self._reveal_text):
            self._reveal_timer.stop()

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


class AccountPanel(QWidget):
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.setSpacing(26)
        self.entrance_widgets = []

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("Paramètres")
        title.setObjectName("sectionTitle")
        self.subtitle = QLabel("Personnalisez votre espace")
        self.subtitle.setObjectName("sectionMeta")
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box)
        header.addStretch()
        self.edit_btn = QPushButton("Modifier le profil")
        self.edit_btn.setObjectName("softButton")
        self.edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.edit_btn.clicked.connect(self.toggle_edit)
        header.addWidget(self.edit_btn)
        layout.addLayout(header)

        profile_section = QWidget()
        profile_layout = QVBoxLayout(profile_section)
        profile_layout.setContentsMargins(0, 0, 0, 0)
        profile_layout.setSpacing(14)
        self.prenom_input = QLineEdit()
        self.prenom_input.setPlaceholderText("Prénom")
        self.nom_input = QLineEdit()
        self.nom_input.setPlaceholderText("Nom")
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Email")
        self.telephone_input = QLineEdit()
        self.telephone_input.setPlaceholderText("Téléphone")
        self.field_rows = []
        for index, (label_text, widget) in enumerate([
            ("Prénom", self.prenom_input),
            ("Nom", self.nom_input),
            ("Email", self.email_input),
            ("Téléphone", self.telephone_input),
        ]):
            field = QFrame()
            field.setObjectName("settingsField")
            field_layout = QHBoxLayout(field)
            field_layout.setContentsMargins(0, 7, 0, 2)
            field_layout.setSpacing(22)
            label = QLabel(label_text)
            label.setObjectName("sectionMeta")
            label.setMinimumWidth(130)
            field_layout.addWidget(label, 0)
            field_layout.addWidget(widget, 1)
            profile_layout.addWidget(field)
            self.field_rows.append(field)
        layout.addWidget(profile_section)
        layout.addStretch(1)

        self.activity_card = QFrame()
        self.activity_card.setObjectName("activityRail")
        activity_layout = QHBoxLayout(self.activity_card)
        activity_layout.setContentsMargins(13, 4, 0, 4)
        activity_layout.setSpacing(18)
        activity_text = QVBoxLayout()
        activity_text.setSpacing(2)
        activity_title = QLabel("Actions importantes")
        activity_title.setObjectName("sectionTitle")
        self.history_count = QLabel("0 conversation")
        self.history_count.setObjectName("metricValue")
        self.last_history = QLabel("Aucune action importante pour le moment.")
        self.last_history.setObjectName("sectionMeta")
        self.last_history.setWordWrap(True)
        activity_text.addWidget(activity_title)
        activity_text.addWidget(self.last_history)
        activity_layout.addLayout(activity_text, 1)
        activity_layout.addWidget(self.history_count, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(self.activity_card)

        self.save_btn = QPushButton("Enregistrer")
        self.save_btn.setObjectName("softButton")
        self.save_btn.setFixedHeight(40)
        self.save_btn.clicked.connect(self.save_changes)
        save_row = QHBoxLayout()
        save_row.addStretch()
        save_row.addWidget(self.save_btn)
        layout.addLayout(save_row)
        self.entrance_widgets = [*self.field_rows, self.activity_card, self.save_btn]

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

    def play_entrance(self):
        """Fait apparaître les réglages en séquence, sans animation lourde."""
        self._settings_animations = []
        for index, widget in enumerate(self.entrance_widgets):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setDuration(220)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._settings_animations.append((effect, animation))
            QTimer.singleShot(index * 55, animation.start)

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
        show_success_toast(
            self.window(), "Vos modifications ont été enregistrées.", "Modifications enregistrées"
        )

    def update_history(self, historique):
        total = len(historique)
        self.history_count.setText(f"{total} conversation" + ("" if total == 1 else "s"))
        if not historique:
            self.last_history.setText("Aucune action importante pour le moment.")
            return
        dernier = historique[-1]
        question = dernier.get("conversation", "")
        resultat = dernier.get("resultat", "")
        preview = question[:70] + ("..." if len(question) > 70 else "")
        answer = str(resultat)[:90] + ("..." if len(str(resultat)) > 90 else "")
        self.last_history.setText(f"Dernière conversation : {preview}\nAction / réponse : {answer}")



GOOGLE_CLIENT_ID = "906330367166-f3b8jl92qgl7314pae6nlhmrgvjnb1g7.apps.googleusercontent.com"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"


class GoogleCallbackHandler(http.server.BaseHTTPRequestHandler):
   def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        code = params.get("code", [None])[0]
        self.server.received_code = code
        self.send_response(200)
        self.send_header("Content-type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write("""
            <html>
            <head>
                <meta charset="utf-8">
                <style>
                    body {
                        margin: 0;
                        height: 100vh;
                        display: flex;
                        align-items: center;
                        justify-content: center;
                        background: linear-gradient(135deg, #07182D 0%, #0B2440 100%);
                        font-family: 'Segoe UI', Arial, sans-serif;
                    }
                    .card {
                        text-align: center;
                        padding: 40px 48px;
                        border-radius: 22px;
                        background: rgba(255,255,255,0.03);
                        border: 1px solid rgba(56,189,248,0.35);
                        box-shadow: 0 20px 60px rgba(0,0,0,0.4);
                    }
                    .logo {
                        font-size: 26px;
                        font-weight: 900;
                        background: linear-gradient(90deg, #0EA5E9, #38BDF8, #22C55E);
                        -webkit-background-clip: text;
                        -webkit-text-fill-color: transparent;
                        margin-bottom: 14px;
                    }
                    h2 {
                        color: #EFF6FF;
                        font-size: 18px;
                        font-weight: 700;
                        margin: 0 0 6px 0;
                    }
                    p {
                        color: #94A3B8;
                        font-size: 13px;
                        margin: 0;
                    }
                    .dot {
                        width: 10px;
                        height: 10px;
                        border-radius: 50%;
                        background: #22C55E;
                        display: inline-block;
                        margin-right: 8px;
                        box-shadow: 0 0 12px #22C55E;
                    }
                </style>
            </head>
            <body>
                <div class="card">
                    <div class="logo">iArtios</div>
                    <h2><span class="dot"></span>Vérification en cours</h2>
                    <p>Revenez sur l'application iArtios pour voir le résultat.</p>
                </div>
                <script>
                    setTimeout(function(){ window.close(); }, 1200);
                </script>
            </body>
            </html>
        """.encode("utf-8"))

        def log_message(self, format, *args):
            pass


class GoogleAuthWorker(QThread):
    succeeded = pyqtSignal(str, str)
    failed = pyqtSignal(str)

    def run(self):
        try:
            with socketserver.TCPServer(("127.0.0.1", 0), GoogleCallbackHandler) as httpd:
                httpd.received_code = None
                port = httpd.server_address[1]
                redirect_uri = f"http://127.0.0.1:{port}"
                params = {
                    "client_id": GOOGLE_CLIENT_ID,
                    "redirect_uri": redirect_uri,
                    "response_type": "code",
                    "scope": "openid email profile",
                    "access_type": "offline",
                    "prompt": "select_account",
                }
                auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
                webbrowser.open(auth_url)
                httpd.timeout = 120
                httpd.handle_request()
                if httpd.received_code:
                    self.succeeded.emit(httpd.received_code, redirect_uri)
                else:
                    self.failed.emit("Connexion Google annulée ou expirée.")
        except Exception as error:
            self.failed.emit(f"Erreur Google : {error}")

class PasswordResetDialog(QDialog):
    """Dialogue en 2 étapes : demande du code par email, puis reset."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mot de passe oublié")
        self.setModal(True)
        self.setFixedWidth(380)

        self.stack = QStackedWidget()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.addWidget(self.stack)

        step1 = QWidget()
        step1_layout = QVBoxLayout(step1)
        step1_layout.setSpacing(12)
        step1_layout.addWidget(QLabel("Entrez votre email pour recevoir un code."))
        self.email_input = QLineEdit()
        self.email_input.setPlaceholderText("Adresse email")
        self.error_label_1 = QLabel("")
        self.error_label_1.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        send_btn = QPushButton("Envoyer le code")
        send_btn.setObjectName("primary")
        send_btn.clicked.connect(self.send_code)
        step1_layout.addWidget(self.email_input)
        step1_layout.addWidget(self.error_label_1)
        step1_layout.addWidget(send_btn)
        self.stack.addWidget(step1)

        step2 = QWidget()
        step2_layout = QVBoxLayout(step2)
        step2_layout.setSpacing(12)
        step2_layout.addWidget(QLabel("Entrez le code reçu par email et votre nouveau mot de passe."))
        self.code_input = QLineEdit()
        self.code_input.setPlaceholderText("Code à 6 chiffres")
        self.new_password_input = QLineEdit()
        self.new_password_input.setPlaceholderText("Nouveau mot de passe")
        self.new_password_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.error_label_2 = QLabel("")
        self.error_label_2.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        confirm_btn = QPushButton("Réinitialiser le mot de passe")
        confirm_btn.setObjectName("primary")
        confirm_btn.clicked.connect(self.confirm_reset)
        step2_layout.addWidget(self.code_input)
        step2_layout.addWidget(self.new_password_input)
        step2_layout.addWidget(self.error_label_2)
        step2_layout.addWidget(confirm_btn)
        self.stack.addWidget(step2)

    def send_code(self):
        email = self.email_input.text().strip()
        if not email:
            self.error_label_1.setText("Merci d'entrer un email.")
            return
        try:
            response = requests.post(f"{BACKEND_URL}/password/forgot", json={"email": email})
            data = response_payload(response)
            if response.status_code == 200:
                self._email = email
                self.stack.setCurrentIndex(1)
            else:
                self.error_label_1.setText(data.get("error", "Erreur inconnue."))
        except requests.exceptions.ConnectionError:
            self.error_label_1.setText("Impossible de contacter le serveur.")

    def confirm_reset(self):
        code = self.code_input.text().strip()
        new_password = self.new_password_input.text()
        if not code or not new_password:
            self.error_label_2.setText("Remplis tous les champs.")
            return
        try:
            response = requests.post(f"{BACKEND_URL}/password/reset", json={
                "email": self._email,
                "code": code,
                "new_password": new_password,
            })
            data = response_payload(response)
            if response.status_code == 200:
                self.accept()
            else:
                self.error_label_2.setText(data.get("error", "Erreur inconnue."))
        except requests.exceptions.ConnectionError:
            self.error_label_2.setText("Impossible de contacter le serveur.")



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
        box.setSpacing(10)
        box.setContentsMargins(48, 44, 48, 44)
        self.form_box = box

        logo_wrap = QHBoxLayout()
        logo_wrap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        logo_wrap.addWidget(make_logo(32, 24))
        box.addLayout(logo_wrap)

        title = FlyingLettersTitle("Accès à votre espace.", font_size=32, min_width=320)
        box.addWidget(title)

        subtitle = QLabel("Connectez-vous pour continuer.")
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

        forgot_btn = QPushButton("  Mot de passe oublié ?")
        forgot_btn.setIcon(make_lock_icon(14))
        forgot_btn.setIconSize(QSize(14, 14))
        forgot_btn.setObjectName("forgotPassword")
        forgot_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        forgot_btn.clicked.connect(self.show_password_recovery_hint)
                        
        google_btn = QPushButton("  Continuer avec Google")
        google_btn.setIcon(make_google_icon(18))
        google_btn.setIconSize(QSize(18, 18))
        google_btn.setObjectName("googleButton")
        google_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        google_btn.clicked.connect(self.show_google_login_hint)

        goto_register_btn = QPushButton("Pas de compte ? Inscrivez-vous")
        goto_register_btn.setObjectName("forgotPassword")
        goto_register_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        goto_register_btn.clicked.connect(lambda: self.app_window.show_screen(1))

        box.addWidget(self.email_input)
        box.addWidget(self.password_input)
        box.addWidget(forgot_btn)
        box.addSpacing(-6)
        box.addWidget(self.error_label)
        box.addWidget(login_btn)
        box.addWidget(google_btn)
        box.addWidget(goto_register_btn)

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
        self.intro_bubbles = CelebrationBubblesWidget(self.intro_overlay)
        self.intro_robot = LottieWidget("robot.json", parent=self.intro_overlay)
        self.intro_robot.setMinimumSize(220, 290)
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
            self.intro_bubbles.setGeometry(self.intro_overlay.rect())
            self._fit_intro_robot()
            if not self.intro_sliding:
                self.intro_robot.move(
                    (self.width() - self.intro_robot.width()) // 2,
                    (self.height() - self.intro_robot.height()) // 2
                )

    def _fit_intro_robot(self):
        # Même pendant l'animation d'introduction, le robot garde ses
        # proportions et occupe seulement l'espace réellement disponible.
        robot_ratio = 560 / 690
        max_width = max(220, self.width() * 0.74)
        max_height = max(290, self.height() * 0.78)
        robot_height = min(690, max_height, max_width / robot_ratio)
        robot_width = robot_height * robot_ratio
        self.intro_robot.setFixedSize(int(robot_width), int(robot_height))

    def showEvent(self, event):
        super().showEvent(event)
        if not self.intro_started:
            self.intro_started = True
            safe_single_shot(0, self, self._start_intro)

    def _start_intro(self):
        self.intro_overlay.setGeometry(self.rect())
        self.intro_overlay.setGraphicsEffect(None)
        self.intro_bubbles.setGeometry(self.intro_overlay.rect())
        self.intro_bubbles.start()
        self.intro_bubbles.lower()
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
        self.intro_bubbles.stop()
        self.intro_overlay.hide()
        self.intro_overlay.setGraphicsEffect(None)

    def handle_login(self):
        email = self.email_input.text().strip()
        password = self.password_input.text()
        if not email or not password:
            self.error_label.setText("Merci de remplir tous les champs.")
            return

        try:
            response = request_with_retry(requests.post, f"{BACKEND_URL}/login", json={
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

    def show_google_login_hint(self):
        self.error_label.setStyleSheet(f"color: {COLORS['muted']}; font-size: 12px;")
        self.error_label.setText("Ouverture du navigateur pour la connexion Google...")
        self._google_worker = GoogleAuthWorker()
        self._google_worker.succeeded.connect(self._on_google_code_received)
        self._google_worker.failed.connect(self._on_google_failed)
        self._google_worker.start()
        self.app_window.raise_()
        self.app_window.activateWindow()

    def _on_google_code_received(self, code, redirect_uri):
        try:
            response = requests.post(f"{BACKEND_URL}/auth/google", json={"code": code, "redirect_uri": redirect_uri})
            data = response_payload(response)
            if response.status_code == 200:
                self.error_label.setText("")
                self.app_window.dashboard_screen.set_user(data.get("prenom", "Utilisateur"), data)
                self.app_window.play_transition("bye.json", 4)
            else:
                self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
                self.error_label.setText(data.get("error", "Connexion Google impossible."))
        except requests.exceptions.ConnectionError:
            self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
            self.error_label.setText("Impossible de contacter le serveur.")

    def _on_google_failed(self, message):
        self.error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        self.error_label.setText(message)

    def show_password_recovery_hint(self):
        dialog = PasswordResetDialog(self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.error_label.setStyleSheet(f"color: {COLORS['success']}; font-size: 12px;")
            self.error_label.setText("Mot de passe modifié. Connecte-toi maintenant.")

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

        title = FlyingLettersTitle("Créez votre espace.", font_size=32, min_width=320)
        box.addWidget(title)

        subtitle = QLabel("Quelques infos, et c'est parti.")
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
        goto_login_btn.setObjectName("forgotPassword")
        goto_login_btn.setCursor(Qt.CursorShape.PointingHandCursor)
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
            response = request_with_retry(requests.post, f"{BACKEND_URL}/register", json={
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
    f"{prenom}, finalisons votre profil." if prenom else "Finalisons votre profil."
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


class LiveDateTimeWidget(QFrame):
    """Horloge centrale, actualisée en direct avec une transition discrète."""

    WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")
    MONTHS = (
        "janvier", "février", "mars", "avril", "mai", "juin",
        "juillet", "août", "septembre", "octobre", "novembre", "décembre",
    )

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("liveDateTime")
        self.setFixedWidth(224)
        self.setFixedHeight(40)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(11, 4, 11, 4)
        layout.setSpacing(8)
        self.time_label = QLabel()
        self.time_label.setObjectName("liveTime")
        self.time_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.date_label = QLabel()
        self.date_label.setObjectName("liveDate")
        self.date_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.time_label)
        layout.addWidget(self.date_label, 1)

        self._effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._effect)
        self._fade = QPropertyAnimation(self._effect, b"opacity", self)
        self._fade.setDuration(360)
        self._fade.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._last_time = ""
        self.apply_theme()
        self.update_display(force=True)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(safe_timer_call(self, self.update_display))
        self._timer.start()

    def apply_theme(self):
        self.setStyleSheet(f"""
            QFrame#liveDateTime {{
                background: {COLORS['surface_soft']};
                border: 1px solid {COLORS['border']};
                border-radius: 13px;
            }}
            QLabel#liveTime {{
                color: {COLORS['text']};
                font-size: 15px;
                font-weight: 800;
                letter-spacing: 0.4px;
                border: none;
                background: transparent;
            }}
            QLabel#liveDate {{
                color: {COLORS['muted']};
                font-size: 10px;
                font-weight: 650;
                border: none;
                background: transparent;
            }}
        """)

    def update_display(self, force=False):
        now = QDateTime.currentDateTime()
        time_text = now.toString("HH:mm")
        date = now.date()
        date_text = f"{self.WEEKDAYS[date.dayOfWeek() - 1]} {date.day()} {self.MONTHS[date.month() - 1]}"
        if not force and time_text == self._last_time:
            return
        self._last_time = time_text
        self.time_label.setText(time_text)
        self.date_label.setText(date_text)
        if not force:
            self._fade.stop()
            self._fade.setStartValue(0.35)
            self._fade.setEndValue(1.0)
            self._fade.start()
        else:
            self._effect.setOpacity(1.0)


class DashboardScreen(QWidget):
    def __init__(self, app_window):
        super().__init__()
        self.app_window = app_window
        self.user_prenom = "Utilisateur"
        self.current_user_data = {}
        self.historique = []
        self.active_historique = []
        self._active_history_thread = None
        self._typing_pair = None
        self._worker = None
        self._workers = []
        self._active_command_id = 0
        self._timed_out_command_ids = set()
        self._scheduled_command_timers = []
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

        self.new_chat_btn = QPushButton("Nouvelle conversation")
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
        self.historique_list.currentItemChanged.connect(self.update_history_selection)
        self.historique_list.setMinimumHeight(260)
        sidebar_body_layout.addWidget(self.historique_list, 1)
        sidebar_body_layout.addStretch()

        self.settings_nav = QPushButton("Paramètres")
        self.settings_nav.setObjectName("navPill")
        self.settings_nav.setToolTip("Paramètres")
        self.settings_nav.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_nav.clicked.connect(self.show_settings_view)

        self.sidebar_scroll.setWidget(sidebar_body)
        sidebar_layout.addWidget(self.sidebar_scroll, 1)
        sidebar_layout.addWidget(self.settings_nav)

        self.logout_btn = QPushButton("Se déconnecter")
        self.logout_btn.setObjectName("link")
        self.logout_btn.setToolTip("Se déconnecter")
        self.logout_btn.clicked.connect(self.app_window.logout)
        sidebar_layout.addWidget(self.logout_btn)

        self.sidebar.setLayout(sidebar_layout)

        content_layout = QVBoxLayout()
        content_layout.setContentsMargins(34, 28, 34, 26)
        content_layout.setSpacing(12)

        self.dashboard_theme_btn = make_theme_button(self.app_window)

        self.discussion_mode_btn = ModeIconButton("discussion", "Mode Discussion", COLORS["accent"])
        self.discussion_mode_btn.clicked.connect(lambda: self.set_interaction_mode("discussion", announce=False))

        self.command_mode_btn = ModeIconButton("command", "Mode Commande", COLORS["cyan"])
        self.command_mode_btn.clicked.connect(lambda: self.set_interaction_mode("commande", announce=False))

        self.schedule_mode_btn = ModeIconButton("schedule", "Programmer une commande", COLORS["green"], checkable=False)
        self.schedule_mode_btn.clicked.connect(self.open_schedule_dialog)

        self.mode_switch = QFrame()
        self.mode_switch.setObjectName("modeSwitch")
        mode_buttons = QHBoxLayout(self.mode_switch)
        mode_buttons.setContentsMargins(5, 5, 5, 5)
        mode_buttons.setSpacing(7)
        mode_buttons.addWidget(self.discussion_mode_btn)
        mode_buttons.addWidget(self.command_mode_btn)
        mode_buttons.addWidget(self.schedule_mode_btn)

        self.live_date_time = LiveDateTimeWidget()

        # Zone de conversation : c'est la MEME conversation que celle affichee
        # dans le panneau flottant, donc rien n'est perdu quand on revient ici.
        self.conversation_view = ConversationView(COLORS["background"])
        self.process_strip = ProcessingStrip()
        self.process_strip.hide()

        self.command_landing = QWidget()
        command_landing_layout = QVBoxLayout(self.command_landing)
        command_landing_layout.setContentsMargins(0, 0, 0, 0)
        command_landing_layout.addStretch()
        self.command_atmosphere = CommandAtmosphereWidget()
        command_landing_layout.addWidget(
            self.command_atmosphere,
            0,
            Qt.AlignmentFlag.AlignCenter,
        )
        command_landing_layout.addStretch()

        self.conversation_stack = QStackedWidget()
        self.conversation_stack.addWidget(self.conversation_view)
        self.conversation_stack.addWidget(self.command_landing)
        self.account_panel = AccountPanel()

        input_row = QHBoxLayout()
        input_row.setContentsMargins(8, 7, 8, 7)
        input_row.setSpacing(8)
        self.command_input = QLineEdit()
        self.command_input.setPlaceholderText("Tapez une commande à iArtios...")
        self.command_input.setStyleSheet("border: none; background: transparent;")
        self.command_input.returnPressed.connect(self.send_command)
        self.voice_waveform = VoiceWaveform()

        self.mic_btn = ModeIconButton("mic", "Dicter une commande", COLORS["cyan"], checkable=False)
        self.mic_btn.setFixedSize(40, 40)
        self.mic_btn.clicked.connect(self.handle_mic)

        self.touchless_btn = ModeIconButton("touch", "Contrôler l'écran avec la main", COLORS["green"])
        self.touchless_btn.setFixedSize(42, 40)
        self.touchless_btn.clicked.connect(self.toggle_touchless_mode)

        self.keyboard_btn = ModeIconButton("keyboard", "Afficher le clavier Touchless", COLORS["accent"], checkable=False)
        self.keyboard_btn.setFixedSize(42, 40)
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
        left_spacer = QWidget()
        left_spacer.setFixedWidth(270)
        header_row.addWidget(left_spacer)
        header_row.addStretch()
        header_row.addWidget(self.mode_switch, 0, Qt.AlignmentFlag.AlignCenter)
        header_row.addStretch()
        header_actions = QWidget()
        header_actions.setFixedWidth(270)
        header_actions_layout = QHBoxLayout(header_actions)
        header_actions_layout.setContentsMargins(0, 0, 0, 0)
        header_actions_layout.setSpacing(8)
        header_actions_layout.addWidget(self.live_date_time)
        header_actions_layout.addWidget(self.dashboard_theme_btn)
        header_actions_layout.addStretch()
        header_row.addWidget(header_actions, 0, Qt.AlignmentFlag.AlignRight)
        content_layout.addLayout(header_row)

        composer = QFrame()
        composer.setObjectName("composer")
        composer.setLayout(input_row)
        self.composer = composer

        self.chat_page = QWidget()
        chat_layout = QVBoxLayout(self.chat_page)
        chat_layout.setContentsMargins(0, 0, 0, 0)
        chat_layout.setSpacing(12)
        chat_layout.addWidget(self.conversation_stack, 1)
        chat_layout.addWidget(self.composer)

        self.settings_page = QWidget()
        settings_layout = QVBoxLayout(self.settings_page)
        settings_layout.setContentsMargins(8, 18, 8, 0)
        settings_layout.setSpacing(12)
        settings_layout.addWidget(self.account_panel, 1)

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
        QTimer.singleShot(0, self.play_dashboard_entrance)

    def play_dashboard_entrance(self):
        """Entrée discrète des contrôles, sans perturber la conversation."""
        self._entry_animations = []
        for widget, delay in ((self.mode_switch, 0), (self.composer, 90)):
            effect = QGraphicsOpacityEffect(widget)
            effect.setOpacity(0.0)
            widget.setGraphicsEffect(effect)
            animation = QPropertyAnimation(effect, b"opacity", self)
            animation.setStartValue(0.0)
            animation.setEndValue(1.0)
            animation.setDuration(260)
            animation.setEasingCurve(QEasingCurve.Type.OutCubic)
            self._entry_animations.append((effect, animation))
            QTimer.singleShot(delay, animation.start)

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
        self.new_chat_btn.setText("N" if collapsed else "Nouvelle conversation")
        self.settings_nav.setText("P" if collapsed else "Paramètres")
        self.logout_btn.setText("S" if collapsed else "Se déconnecter")
        if save:
            save_sidebar_collapsed(collapsed)

    def mode_placeholder(self):
        if self.interaction_mode == "commande":
            return "Écrivez une commande…"
        return "Écrivez votre message…"

    def mode_response(self):
        if self.interaction_mode == "commande":
            return "Mode Commande activé. Donne-moi une action claire et je l'exécute."
        return "Mode Discussion activé. On peut parler normalement, sans lancer d'action par erreur."

    def open_schedule_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Programmer une commande")
        dialog.setMinimumWidth(430)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(24, 22, 24, 22)
        layout.setSpacing(12)

        title = QLabel("Programmer une commande")
        title.setStyleSheet("font-size: 20px; font-weight: 800;")
        subtitle = QLabel("iArtios l'exécutera à l'heure choisie, tant que l'application reste ouverte.")
        subtitle.setWordWrap(True)
        subtitle.setObjectName("subtitle")

        command_input = QLineEdit(self.command_input.text().strip())
        command_input.setPlaceholderText("Ex. ouvre Word et crée un document")
        when_input = QDateTimeEdit(QDateTime.currentDateTime().addSecs(300))
        when_input.setCalendarPopup(True)
        when_input.setDisplayFormat("dd/MM/yyyy  HH:mm")
        error_label = QLabel("")
        error_label.setStyleSheet(f"color: {COLORS['danger']}; font-size: 12px;")
        confirm_btn = QPushButton("Programmer")
        confirm_btn.setObjectName("primary")

        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addWidget(QLabel("Commande"))
        layout.addWidget(command_input)
        layout.addWidget(QLabel("Date et heure"))
        layout.addWidget(when_input)
        layout.addWidget(error_label)
        layout.addWidget(confirm_btn)

        def schedule():
            command = command_input.text().strip()
            delay_ms = QDateTime.currentDateTime().msecsTo(when_input.dateTime())
            if not command:
                error_label.setText("Écris la commande à programmer.")
                return
            if delay_ms < 1000:
                error_label.setText("Choisis une date et une heure dans le futur.")
                return

            timer = QTimer(self)
            timer.setSingleShot(True)

            def run_scheduled_command():
                if timer in self._scheduled_command_timers:
                    self._scheduled_command_timers.remove(timer)
                self.set_interaction_mode("commande", announce=False)
                self.app_window.broadcast_bubble(
                    f"C'est l'heure : j'exécute la commande programmée « {command} ».",
                    is_user=False,
                )
                self.submit_command(command)

            timer.timeout.connect(run_scheduled_command)
            timer.start(delay_ms)
            self._scheduled_command_timers.append(timer)
            self.app_window.broadcast_bubble(
                f"Commande programmée pour le {when_input.dateTime().toString('dd/MM à HH:mm')} : « {command} ».",
                is_user=False,
            )
            dialog.accept()

        confirm_btn.clicked.connect(schedule)
        dialog.exec()

    def update_mode_ui(self):
        is_command = self.interaction_mode == "commande"
        if hasattr(self, "discussion_mode_btn"):
            self.discussion_mode_btn.setChecked(not is_command)
        if hasattr(self, "command_mode_btn"):
            self.command_mode_btn.setChecked(is_command)
        if hasattr(self, "command_input"):
            self.command_input.setPlaceholderText(self.mode_placeholder())
        if hasattr(self, "conversation_stack"):
            self.conversation_stack.setCurrentWidget(self.conversation_view)
        if hasattr(self, "command_atmosphere"):
            if is_command:
                self.command_atmosphere.timer.start()
            else:
                self.command_atmosphere.timer.stop()
        floating = getattr(self.app_window, "floating_assistant", None)
        if floating is not None:
            floating.set_interaction_mode(self.interaction_mode)

    def set_interaction_mode(self, mode, announce=False):
        mode = "commande" if mode == "commande" else "discussion"
        changed = mode != self.interaction_mode
        self.interaction_mode = mode
        self.update_mode_ui()
        if changed and not self.active_historique:
            self.conversation_view.clear_messages()
            self.app_window.floating_assistant.conversation_view.clear_messages()
            self.invite_mode_choice()
        if announce and changed:
            self.show_chat_view()
            self.app_window.broadcast_bubble(self.mode_response(), is_user=False)

    def invite_mode_choice(self):
        self.conversation_view.hide_welcome()
        self.app_window.floating_assistant.conversation_view.hide_welcome()
        message = (
            "Quelle commande voulez-vous exécuter ?"
            if self.interaction_mode == "commande"
            else "Bonjour, comment puis-je vous aider ?"
        )
        self.app_window.broadcast_bubble(message, is_user=False, animate_text=True)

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
        merged = {"prenom": self.user_prenom}
        if user_data:
            merged.update(user_data)
        self.current_user_data = merged
        self.active_historique = []
        self._active_history_thread = None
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
        self.account_panel.set_edit_mode(True)
        self.account_panel.subtitle.setText("Vous pouvez modifier le compte")
        self.account_panel.play_entrance()

    def show_chat_view(self):
        self.content_stack.setCurrentWidget(self.chat_page)

    def new_conversation(self):
        self.show_chat_view()
        self.process_strip.stop()
        self.active_historique = []
        self._active_history_thread = None
        self.historique_list.setCurrentItem(None)
        self.historique_list.clearSelection()
        self.update_history_selection(None, None)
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
        # L'historique interne reste chronologique pour le contexte de l'agent,
        # tandis que l'interface affiche d'abord les conversations récentes.
        for entry in reversed(self.historique):
            self.add_history_list_item(entry)
        self.update_history_selection(self.historique_list.currentItem(), None)
        if hasattr(self, "delete_history_btn"):
            self.delete_history_btn.setEnabled(bool(self.historique))

    def update_history_selection(self, current, _previous=None):
        """Garde l'échange actif lisible et les autres lignes gris clair."""
        for row in range(self.historique_list.count()):
            item = self.historique_list.item(row)
            row_widget = self.historique_list.itemWidget(item)
            if isinstance(row_widget, HistoryConversationRow):
                row_widget.set_selected(item is current)

    def add_history_list_item(self, entry, prepend=False):
        question = str(entry.get("conversation", ""))
        title = question[:34] + ("..." if len(question) > 34 else "")
        item = QListWidgetItem()
        item.setToolTip(question)
        item.setData(Qt.ItemDataRole.UserRole, entry)

        row_widget = HistoryConversationRow(
            title,
            question,
            lambda _checked=False, current=item, current_entry=entry: self.delete_history_item(
                current, current_entry
            ),
        )

        row_widget.adjustSize()
        item.setSizeHint(QSize(row_widget.sizeHint().width(), 46))
        if prepend:
            self.historique_list.insertItem(0, item)
        else:
            self.historique_list.addItem(item)
        self.historique_list.setItemWidget(item, row_widget)
        return item

    def refresh_history_list_item(self, entry):
        """Actualise une ligne après un nouveau message, sans en ajouter une autre."""
        for row in range(self.historique_list.count()):
            item = self.historique_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) is entry:
                question = str(entry.get("conversation", ""))
                title = question[:34] + ("..." if len(question) > 34 else "")
                item.setToolTip(question)
                row_widget = self.historique_list.itemWidget(item)
                if isinstance(row_widget, HistoryConversationRow):
                    row_widget.label.setText(title)
                    row_widget.label.setToolTip(question)
                return

    def delete_history_item(self, item, entry=None):
        entry = entry or item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        history_index = next(
            (index for index, candidate in enumerate(self.historique) if candidate is entry),
            -1,
        )
        if history_index < 0:
            return
        question = str(entry.get("conversation", ""))
        dialog = ThemedDeleteDialog(question[:150], parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        self.historique.pop(history_index)
        self.active_historique = [
            active for active in self.active_historique
            if active is not entry and active != entry
        ]
        if self._active_history_thread is entry:
            self._active_history_thread = None
        self.historique_list.takeItem(self.historique_list.row(item))
        self.account_panel.update_history(self.historique)
        self.delete_history_btn.setEnabled(bool(self.historique))
        delete_backend_history_async(self.current_user_data, entry)
        show_success_toast(self, "La conversation a bien été supprimée.", "Suppression effectuée")

    def delete_selected_history(self):
        if not self.historique:
            return

        dialog = ThemedDeleteDialog(clear_all=True, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.historique.clear()
        self.active_historique.clear()
        self._active_history_thread = None
        self.historique_list.clear()
        delete_backend_history_async(self.current_user_data, clear_all=True)

        self.account_panel.update_history(self.historique)
        self.delete_history_btn.setEnabled(bool(self.historique))
        show_success_toast(self, "Toutes les conversations ont été supprimées.", "Suppression effectuée")

    def show_history_item(self, item):
        entry = item.data(Qt.ItemDataRole.UserRole)
        if not entry:
            return
        self.show_chat_view()
        messages = entry.get("messages")
        self.active_historique = list(messages) if isinstance(messages, list) and messages else [entry]
        self._active_history_thread = entry
        self.conversation_view.clear_messages()
        self.app_window.floating_assistant.conversation_view.clear_messages()
        for turn in self.active_historique:
            question = turn.get("conversation", "")
            result = turn.get("resultat", "")
            message = turn.get("message", "")
            if question:
                self.app_window.broadcast_bubble(str(question), is_user=True)
            if message:
                self.app_window.broadcast_bubble(str(message), is_user=False)
            if result and result != message:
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
        self.touchless_btn.icon = "touch"
        self.touchless_btn.update()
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
        self.mic_btn.icon = "recording" if recording else "mic"
        self.mic_btn.update()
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

    def is_generic_music_request(self, texte):
        """Détecte « lance-moi une musique » sans titre ni ambiance précisée."""
        if self.interaction_mode != "commande":
            return False
        text = " ".join((texte or "").casefold().split())
        if not re.search(r"\b(?:lance|lancer|mets|mettre|joue|jouer|ecoute|écoute)\b", text):
            return False
        media = re.search(r"\b(?:musique|music|chanson|son)\b(?P<tail>.*)$", text)
        if not media:
            return False
        tail = media.group("tail").strip(" .,!?:;-")
        tail = re.sub(r"\b(?:stp|svp|s'il te plait|s il te plait|please|pour moi)\b", "", tail).strip(" .,!?:;-")
        return not tail

    def offer_music_moods(self):
        choices = [
            ("Détente", "chill relaxante"),
            ("Énergie", "énergique motivante"),
            ("Concentration", "pour se concentrer"),
            ("Nostalgie", "nostalgique"),
            ("Soirée", "pour faire la fête"),
            ("Surprise", "pop du moment"),
        ]
        self.app_window.broadcast_bubble("Bien sûr ! Quelle ambiance veux-tu ?", is_user=False)
        self.app_window.broadcast_music_mood_choices(
            choices,
            lambda query: self.submit_command(f"lance une musique {query}"),
        )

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
        if self.is_generic_music_request(texte):
            self.command_input.clear()
            self.app_window.floating_assistant.command_input.clear()
            self.offer_music_moods()
            return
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

            turn = {
                "conversation": texte_original,
                "resultat": resultat if resultat is not None else message,
                "message": message,
            }
            # Une conversation est une seule ligne dans la barre latérale. Les
            # échanges suivants enrichissent cette même entrée au lieu d'en
            # créer une nouvelle pour chaque message.
            entry = self._active_history_thread
            if entry is None:
                entry = {
                    "conversation": texte_original,
                    "resultat": turn["resultat"],
                    "messages": [turn],
                }
                self.historique.append(entry)
                self._active_history_thread = entry
                history_id = save_backend_history_entry(self.current_user_data, entry)
                if history_id is not None:
                    entry["id"] = history_id
                created_item = self.add_history_list_item(entry, prepend=True)
                self.historique_list.setCurrentItem(created_item)
                self.update_history_selection(created_item, None)
            else:
                messages = entry.setdefault("messages", [])
                # Une entrée créée avec une ancienne version peut ne pas avoir
                # encore de liste de messages : on préserve alors son échange.
                if not messages and (entry.get("conversation") or entry.get("resultat")):
                    messages.append({
                        "conversation": entry.get("conversation", ""),
                        "resultat": entry.get("resultat", ""),
                    })
                messages.append(turn)
                entry["resultat"] = turn["resultat"]
                update_backend_history_async(self.current_user_data, entry)
                self.refresh_history_list_item(entry)

            self.active_historique.append(turn)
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
        self.mic_btn = ModeIconButton("mic", "Dicter une commande", COLORS["cyan"], checkable=False)
        self.mic_btn.setFixedSize(36, 36)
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
        self.discussion_mode_btn = ModeIconButton("discussion", "Mode Discussion", COLORS["accent"])
        self.discussion_mode_btn.clicked.connect(
            lambda: self.app_window.dashboard_screen.set_interaction_mode("discussion", announce=False)
        )
        self.command_mode_btn = ModeIconButton("command", "Mode Commande", COLORS["cyan"])
        self.command_mode_btn.clicked.connect(
            lambda: self.app_window.dashboard_screen.set_interaction_mode("commande", announce=False)
        )
        self.schedule_mode_btn = ModeIconButton("schedule", "Programmer une commande", COLORS["green"], checkable=False)
        self.schedule_mode_btn.clicked.connect(
            lambda: self.app_window.dashboard_screen.open_schedule_dialog()
        )
        mode_row.addWidget(self.discussion_mode_btn)
        mode_row.addWidget(self.command_mode_btn)
        mode_row.addWidget(self.schedule_mode_btn)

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
        self.mic_btn.icon = "recording" if recording else "mic"
        self.mic_btn.update()
        self.mic_btn.setToolTip("Arrêter la dictée" if recording else "Dicter une commande")

    def set_voice_level(self, level):
        self.voice_waveform.set_level(level)

    def set_interaction_mode(self, mode):
        is_command = mode == "commande"
        self.discussion_mode_btn.setChecked(not is_command)
        self.command_mode_btn.setChecked(is_command)
        if not self.command_input.placeholderText() in {"J'écoute...", "Transcription..."}:
            if is_command:
                self.command_input.setPlaceholderText("Écrivez une commande…")
            else:
                self.command_input.setPlaceholderText("Écrivez votre message…")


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
        self.dashboard_screen.update_history_selection(
            self.dashboard_screen.historique_list.currentItem(), None
        )
        for clock in self.findChildren(LiveDateTimeWidget):
            clock.apply_theme()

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

    def broadcast_bubble(self, text, is_user, is_typing=False, animate_text=False):
        """
        Ajoute une bulle a la fois dans le tableau de bord ET dans le panneau
        flottant : c'est TOUJOURS la meme conversation, peu importe la vue
        que l'utilisateur regarde a un instant donne.
        Retourne un tuple (bulle_dashboard, bulle_flottante) a passer a
        broadcast_remove() si besoin de la retirer plus tard (ex: message
        "en train d'écrire").
        """
        row_dashboard = self.dashboard_screen.conversation_view.add_bubble(
            text, is_user, is_typing, animate_text
        )
        row_floating = self.floating_assistant.conversation_view.add_bubble(
            text, is_user, is_typing, animate_text
        )
        return (row_dashboard, row_floating)

    def broadcast_music_mood_choices(self, choices, on_choice):
        """Affiche les mêmes choix musicaux dans la vue principale et flottante."""
        dashboard_row = self.dashboard_screen.conversation_view.add_music_mood_choices(choices, on_choice)
        floating_row = self.floating_assistant.conversation_view.add_music_mood_choices(choices, on_choice)
        return (dashboard_row, floating_row)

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
            start_embedded_backend()
            app = SafeApplication(sys.argv)
            app.setApplicationName("iArtios")
            app.setApplicationDisplayName("iArtios")
            app.setWindowIcon(make_lottie_icon("newlogo.json", 512))
            app.setStyleSheet(STYLE_SHEET)
            app.aboutToQuit.connect(stop_embedded_backend)
            window = MainWindow()
            window.show()
            sys.exit(app.exec())
    except Exception:
        log_debug(f"Startup error:\n{traceback.format_exc()}")
        raise
