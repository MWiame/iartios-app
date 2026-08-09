import io
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import warnings
from pathlib import Path


def load_env_file():
    candidates = [Path(__file__).with_name(".env"), Path.cwd() / ".env"]
    try:
        candidates.extend(parent / ".env" for parent in Path(sys.executable).resolve().parents)
    except OSError:
        pass
    env_path = next((path for path in candidates if path.exists()), None)
    if env_path is None:
        return

    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value
    except OSError:
        pass


def prepare_screenshot(image):
    max_width = int(os.getenv("GEMINI_VISION_MAX_WIDTH", "960") or "960")
    if max_width > 0 and image.width > max_width:
        ratio = max_width / image.width
        new_size = (max_width, max(1, int(image.height * ratio)))
        image = image.resize(new_size)

    if image.mode != "RGB":
        image = image.convert("RGB")

    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=72, optimize=True)
    buffer.seek(0)
    return {
        "mime_type": "image/jpeg",
        "data": buffer.read(),
    }


def capture_screen_image():
    if sys.platform == "darwin":
        from PIL import Image

        fd, path = tempfile.mkstemp(prefix="iartios_screen_", suffix=".png")
        os.close(fd)
        try:
            result = subprocess.run(
                ["screencapture", "-x", path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=6
            )
            if result.returncode != 0 or not os.path.getsize(path):
                raise RuntimeError(
                    "macOS a refusé la capture d'écran. Autorise l'application dans Confidentialité et sécurité > Enregistrement de l'écran."
                )
            with Image.open(path) as image:
                return image.copy()
        finally:
            try:
                os.remove(path)
            except OSError:
                pass

    # ImageGrab utilise l'API native sous Windows et macOS. Sur Linux avec
    # session graphique X11, il est également disponible ; PyAutoGUI sert de
    # secours dans les autres environnements graphiques.
    try:
        from PIL import ImageGrab
        return ImageGrab.grab()
    except Exception:
        import pyautogui
        return pyautogui.screenshot()


def normalize_visual_response(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip()
    text = re.sub(r"^\(\s*", "", text).strip()
    if re.match(r"^(e|j)\s+vois\b", text, flags=re.I):
        text = re.sub(r"^(e|j)\s+vois\b", "Je vois", text, count=1, flags=re.I)
    if re.match(r"^vois\b", text, flags=re.I):
        text = re.sub(r"^vois\b", "Je vois", text, count=1, flags=re.I)

    if not text:
        return "J'ai regardé l'écran, mais je n'ai pas réussi à produire une réponse utile."

    last_word = re.sub(r"[^A-Za-zÀ-ÿ']", "", text.split()[-1]).lower()
    incomplete_words = {
        "a", "à", "au", "aux", "avec", "chez", "comme", "dans", "de", "du",
        "des", "en", "et", "la", "le", "les", "par", "pour", "sur", "un", "une"
    }
    if last_word in incomplete_words:
        return (
            text.rstrip(" .,:;")
            + ". La réponse s'est coupée, mais c'est l'élément principal que je distingue."
        )
    if text[-1] not in ".!?":
        text += "."
    return text


def _execute_visual_task_sync(instruction: str = "") -> str:
    instruction = (instruction or "").strip()
    if not instruction:
        return "Dis-moi ce que je dois regarder ou comprendre à l'écran."

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            import google.generativeai as genai
    except Exception:
        return "La vision n'est pas encore installée. Lance : pip3 install google-generativeai"

    load_env_file()
    api_key = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY")
    if not api_key:
        return "La vision a besoin d'une clé Google Gemini dans GOOGLE_API_KEY ou GEMINI_API_KEY."

    try:
        vision_timeout = int(os.getenv("GEMINI_VISION_REQUEST_TIMEOUT_SECONDS", "10") or "10")
        screenshot = prepare_screenshot(capture_screen_image())
        genai.configure(api_key=api_key)
        prompt = (
            "Tu es le module de vision d'un assistant desktop. "
            "Observe la capture d'écran et réponds en français, en 2 à 4 phrases maximum. "
            "Sois direct, concret et actionnable. "
            "Si l'utilisateur demande de cliquer ou manipuler l'interface, explique précisément quoi faire "
            "sans prétendre avoir cliqué.\n\n"
            f"Demande utilisateur : {instruction}"
        )

        preferred_model = os.getenv("GEMINI_VISION_MODEL", "gemini-2.0-flash-lite")
        model_candidates = [
            preferred_model,
            "gemini-2.0-flash-lite",
            "gemini-2.0-flash",
            "gemini-2.5-flash",
            "gemini-flash-latest",
        ]
        tried = []
        last_error = None
        for model_name in dict.fromkeys(name for name in model_candidates if name):
            tried.append(model_name)
            try:
                model = genai.GenerativeModel(model_name)
                response = model.generate_content(
                    [prompt, screenshot],
                    generation_config={
                        "max_output_tokens": 260,
                        "temperature": 0.2,
                    },
                    request_options={"timeout": vision_timeout},
                )
                text = normalize_visual_response(getattr(response, "text", "") or "")
                return text
            except Exception as model_error:
                last_error = model_error
                error_text = str(model_error).lower()
                can_try_next = (
                    "404" in error_text
                    or "not found" in error_text
                    or "429" in error_text
                    or "quota" in error_text
                    or "rate" in error_text
                )
                if not can_try_next:
                    break

        return f"Impossible d'analyser l'écran avec les modèles {', '.join(tried)} : {last_error}"
    except Exception as e:
        return f"Impossible d'analyser l'écran pour le moment : {e}"


def execute_visual_task(instruction: str = "") -> str:
    timeout = int(os.getenv("GEMINI_VISION_TIMEOUT_SECONDS", "14") or "14")
    result_queue = queue.Queue(maxsize=1)

    def run_visual_task():
        try:
            result_queue.put(_execute_visual_task_sync(instruction))
        except Exception as exc:
            result_queue.put(f"Impossible d'analyser l'écran pour le moment : {exc}")

    worker = threading.Thread(target=run_visual_task, daemon=True)
    worker.start()
    try:
        return result_queue.get(timeout=timeout)
    except queue.Empty:
        return (
            "La vision a pris trop de temps et j'ai arrêté l'attente. "
            "Vérifie l'autorisation Capture d'écran de l'application et la clé Gemini, puis réessaie."
        )
