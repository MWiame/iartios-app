"""Contrôle gestuel multiplateforme avec webcam, OpenCV et MediaPipe.

Le module ne dépend d'aucun framework natif : il fonctionne sur macOS,
Windows et Linux dès lors que la caméra et les permissions système sont
disponibles.
"""

import math
import os
import sys
import threading
import time
from pathlib import Path

from PyQt6.QtCore import QThread, pyqtSignal


MODEL_PATH = Path(__file__).resolve().parent / "assets" / "hand_landmarker.task"
_CAMERA_DELEGATE_CLASS = None


def _out_value(value):
    """PyObjC peut renvoyer (résultat, NSError) pour les arguments out."""
    return value[0] if isinstance(value, tuple) else value

def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


class TouchlessWorker(QThread):
    """Lit la webcam et publie les gestes sans bloquer l'interface Qt."""

    frame_ready = pyqtSignal(float, float, bool, float, bool)
    tracking_changed = pyqtSignal(bool)
    status_changed = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._stop_requested = False
        self._last_tracking = None
        self._scroll_y = None
        self._pinch_latched = False
        self._session = None
        self._delegate = None
        self._vision_request = None
        self._processing_lock = threading.Lock()
        self._last_frame_at = 0.0

    def stop(self):
        self._stop_requested = True

    def _set_tracking(self, tracking):
        tracking = bool(tracking)
        if not tracking:
            self._pinch_latched = False
        if tracking != self._last_tracking:
            self._last_tracking = tracking
            self.tracking_changed.emit(tracking)

    def run(self):
        # Apple Vision est plus stable et plus léger sur macOS. MediaPipe est
        # employé pour Windows et Linux afin de garder la même interaction.
        if sys.platform == "darwin":
            self._run_macos_vision()
            return
        try:
            # MediaPipe importe Matplotlib comme dépendance. Un cache local
            # persistant évite de reconstruire les polices à chaque lancement.
            cache_dir = Path(__file__).resolve().parent / ".cache" / "matplotlib"
            cache_dir.mkdir(parents=True, exist_ok=True)
            os.environ.setdefault("MPLCONFIGDIR", str(cache_dir))
            import cv2
            import mediapipe as mp
            from mediapipe.tasks import python
            from mediapipe.tasks.python import vision
        except ImportError:
            self.failed.emit(
                "Mode Touchless indisponible. Installe les dépendances avec : pip install -r requirements.txt"
            )
            return

        if not MODEL_PATH.is_file():
            self.failed.emit(
                "Le modèle de détection de main est introuvable. Réinstalle l'application ou ajoute assets/hand_landmarker.task."
            )
            return

        # CAP_DSHOW réduit le délai d'ouverture caméra sous Windows. Les autres
        # plateformes utilisent le backend OpenCV sélectionné automatiquement.
        backend = cv2.CAP_DSHOW if sys.platform.startswith("win") else cv2.CAP_ANY
        camera = cv2.VideoCapture(0, backend)
        if not camera.isOpened():
            self.failed.emit(
                "Impossible d'ouvrir la caméra. Vérifie qu'elle n'est pas utilisée par une autre application et autorise son accès."
            )
            return

        camera.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
        camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
        camera.set(cv2.CAP_PROP_FPS, 30)
        last_diagnostic_at = 0.0

        try:
            options = vision.HandLandmarkerOptions(
                base_options=python.BaseOptions(
                    model_asset_path=str(MODEL_PATH),
                    delegate=python.BaseOptions.Delegate.CPU,
                ),
                running_mode=vision.RunningMode.VIDEO,
                num_hands=1,
                min_hand_detection_confidence=0.55,
                min_hand_presence_confidence=0.55,
                min_tracking_confidence=0.55,
            )
            with vision.HandLandmarker.create_from_options(options) as hands:
                self.status_changed.emit("Caméra active — montre une main face à l'écran.")
                while not self._stop_requested:
                    ok, frame = camera.read()
                    if not ok:
                        self._set_tracking(False)
                        self.msleep(30)
                        continue

                    # La vue est miroir pour que le mouvement soit intuitif.
                    frame = cv2.flip(frame, 1)
                    rgb_frame = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb_frame)
                    timestamp_ms = int(time.monotonic() * 1000)
                    result = hands.detect_for_video(image, timestamp_ms)
                    landmarks = result.hand_landmarks[0] if result.hand_landmarks else None
                    if not landmarks:
                        self._set_tracking(False)
                        self._scroll_y = None
                        continue

                    self._process_landmarks(landmarks)
                    now = time.monotonic()
                    if now - last_diagnostic_at >= 1.0:
                        last_diagnostic_at = now
                        index = landmarks[8]
                        self.status_changed.emit(
                            f"index normalisé x={index.x:.3f}, y={index.y:.3f}"
                        )
        except Exception as error:
            self.failed.emit(f"Le mode Touchless n'a pas pu démarrer : {error}")
        finally:
            camera.release()
            self._set_tracking(False)

    def _run_macos_vision(self):
        global _CAMERA_DELEGATE_CLASS
        try:
            import AVFoundation
            import Vision
            import dispatch
            import objc
            from Foundation import NSObject
        except ImportError:
            self.failed.emit(
                "Mode Touchless indisponible. Installe les dépendances avec : pip install -r requirements.txt"
            )
            return

        owner = self
        if _CAMERA_DELEGATE_CLASS is None:
            class CameraDelegate(NSObject):
                def initWithOwner_(self, worker):
                    self = objc.super(CameraDelegate, self).init()
                    if self is not None:
                        self.worker = worker
                    return self

                def captureOutput_didOutputSampleBuffer_fromConnection_(
                    self, output, sample_buffer, connection
                ):
                    del output, connection
                    self.worker._process_macos_sample(sample_buffer, Vision)

            _CAMERA_DELEGATE_CLASS = CameraDelegate

        try:
            status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
                AVFoundation.AVMediaTypeVideo
            )
            if status in {
                AVFoundation.AVAuthorizationStatusDenied,
                AVFoundation.AVAuthorizationStatusRestricted,
            }:
                self.failed.emit("Caméra refusée ou restreinte. Autorise iArtios dans les réglages de confidentialité macOS.")
                return
            if status == AVFoundation.AVAuthorizationStatusNotDetermined:
                permission_event = threading.Event()
                granted = {"value": False}

                def permission_callback(value):
                    granted["value"] = bool(value)
                    permission_event.set()

                AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                    AVFoundation.AVMediaTypeVideo, permission_callback
                )
                permission_event.wait(20)
                if not granted["value"]:
                    self.failed.emit("L'autorisation caméra est nécessaire pour le mode Touchless.")
                    return

            device = AVFoundation.AVCaptureDevice.defaultDeviceWithMediaType_(
                AVFoundation.AVMediaTypeVideo
            )
            if device is None:
                self.failed.emit("Aucune caméra détectée.")
                return
            camera_input = _out_value(
                AVFoundation.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
            )
            if camera_input is None:
                self.failed.emit("Impossible d'ouvrir la caméra.")
                return

            session = AVFoundation.AVCaptureSession.alloc().init()
            session.beginConfiguration()
            if session.canSetSessionPreset_(AVFoundation.AVCaptureSessionPreset640x480):
                session.setSessionPreset_(AVFoundation.AVCaptureSessionPreset640x480)
            if not session.canAddInput_(camera_input):
                session.commitConfiguration()
                self.failed.emit("La caméra ne peut pas être ajoutée à la session Touchless.")
                return
            session.addInput_(camera_input)
            output = AVFoundation.AVCaptureVideoDataOutput.alloc().init()
            output.setAlwaysDiscardsLateVideoFrames_(True)
            delegate = _CAMERA_DELEGATE_CLASS.alloc().initWithOwner_(owner)
            queue = dispatch.dispatch_queue_create(b"ai.iartios.touchless.camera", dispatch.DISPATCH_QUEUE_SERIAL)
            output.setSampleBufferDelegate_queue_(delegate, queue)
            if not session.canAddOutput_(output):
                session.commitConfiguration()
                self.failed.emit("Impossible de lire les images de la caméra.")
                return
            session.addOutput_(output)
            session.commitConfiguration()

            self._session = session
            self._delegate = delegate
            self._vision_request = Vision.VNDetectHumanHandPoseRequest.alloc().init()
            self._vision_request.setMaximumHandCount_(1)
            self.status_changed.emit("Caméra active — montre une main face à l'écran.")
            session.startRunning()
            while not self._stop_requested:
                self.msleep(80)
        except Exception as error:
            self.failed.emit(f"Le mode Touchless n'a pas pu démarrer : {error}")
        finally:
            try:
                if self._session is not None and self._session.isRunning():
                    self._session.stopRunning()
            except Exception:
                pass
            self._session = None
            self._delegate = None
            self._vision_request = None

    def _process_macos_sample(self, sample_buffer, Vision):
        if self._stop_requested or not self._processing_lock.acquire(blocking=False):
            return
        try:
            now = time.monotonic()
            if now - self._last_frame_at < 1 / 30:
                return
            self._last_frame_at = now
            if self._vision_request is None:
                return
            handler = Vision.VNImageRequestHandler.alloc().initWithCMSampleBuffer_orientation_options_(
                sample_buffer, 1, None
            )
            performed = handler.performRequests_error_([self._vision_request], None)
            if isinstance(performed, tuple) and not performed[0]:
                self._set_tracking(False)
                return
            results = self._vision_request.results() or []
            if not results:
                self._set_tracking(False)
                self._scroll_y = None
                return
            points = _out_value(results[0].recognizedPointsForJointsGroupName_error_(
                Vision.VNHumanHandPoseObservationJointsGroupNameAll, None
            )) or {}

            def point(name):
                candidate = points.get(name)
                if candidate is None or candidate.confidence() < 0.35:
                    return None
                location = candidate.location()
                return float(location.x), float(location.y)

            index_tip = point(Vision.VNHumanHandPoseObservationJointNameIndexTip)
            index_pip = point(Vision.VNHumanHandPoseObservationJointNameIndexPIP)
            thumb_tip = point(Vision.VNHumanHandPoseObservationJointNameThumbTip)
            middle_tip = point(Vision.VNHumanHandPoseObservationJointNameMiddleTip)
            middle_pip = point(Vision.VNHumanHandPoseObservationJointNameMiddlePIP)
            middle_mcp = point(Vision.VNHumanHandPoseObservationJointNameMiddleMCP)
            ring_tip = point(Vision.VNHumanHandPoseObservationJointNameRingTip)
            ring_pip = point(Vision.VNHumanHandPoseObservationJointNameRingPIP)
            little_tip = point(Vision.VNHumanHandPoseObservationJointNameLittleTip)
            little_pip = point(Vision.VNHumanHandPoseObservationJointNameLittlePIP)
            wrist = point(Vision.VNHumanHandPoseObservationJointNameWrist)
            # L'index suffit pour déplacer le curseur. Exiger toute la main
            # rendait le suivi instable dès qu'un doigt sortait légèrement du
            # champ de la webcam ; les autres points ne servent qu'aux gestes.
            if index_tip is None:
                self._set_tracking(False)
                return

            self._set_tracking(True)
            palm_scale = max(0.04, math.dist(wrist, middle_mcp)) if wrist and middle_mcp else 0.12
            pinch_ratio = math.dist(index_tip, thumb_tip) / palm_scale if thumb_tip else float("inf")
            self._pinch_latched = bool(thumb_tip) and pinch_ratio < (
                0.78 if self._pinch_latched else 0.55
            )
            pinched = self._pinch_latched
            two_fingers = bool(
                index_pip and middle_tip and middle_pip and ring_tip and ring_pip and little_tip and little_pip
                and index_tip[1] > index_pip[1] + 0.025
                and middle_tip[1] > middle_pip[1] + 0.025
                and ring_tip[1] < ring_pip[1] + 0.015
                and little_tip[1] < little_pip[1] + 0.015
                and math.dist(index_tip, middle_tip) > palm_scale * 0.38 and not pinched
            )
            scroll_delta = 0.0
            if two_fingers:
                current_scroll_y = (index_tip[1] + middle_tip[1]) / 2
                if self._scroll_y is not None:
                    scroll_delta = current_scroll_y - self._scroll_y
                self._scroll_y = current_scroll_y
            else:
                self._scroll_y = None
            self.frame_ready.emit(1.0 - index_tip[0], 1.0 - index_tip[1], pinched, scroll_delta, two_fingers)
        except Exception:
            self._set_tracking(False)
        finally:
            self._processing_lock.release()

    def _process_landmarks(self, points):
        def point(index):
            value = points[index]
            return float(value.x), float(value.y)

        wrist = point(0)
        thumb_tip = point(4)
        index_mcp, index_pip, index_tip = point(5), point(6), point(8)
        middle_mcp, middle_pip, middle_tip = point(9), point(10), point(12)
        ring_pip, ring_tip = point(14), point(16)
        little_pip, little_tip = point(18), point(20)

        self._set_tracking(True)
        # OpenCV a l'origine en haut à gauche : les coordonnées correspondent
        # directement à celles de l'écran après l'effet miroir de la caméra.
        target_x = _clamp(index_tip[0])
        target_y = _clamp(index_tip[1])
        palm_scale = max(0.04, math.dist(wrist, middle_mcp))
        pinch_ratio = math.dist(index_tip, thumb_tip) / palm_scale
        # Hystérésis : deux seuils pour éviter l'oscillation du geste pincé.
        self._pinch_latched = pinch_ratio < (0.78 if self._pinch_latched else 0.55)
        pinched = self._pinch_latched

        two_fingers = bool(
            index_tip[1] < index_pip[1] - 0.025
            and middle_tip[1] < middle_pip[1] - 0.025
            and ring_tip[1] > ring_pip[1] - 0.015
            and little_tip[1] > little_pip[1] - 0.015
            and math.dist(index_tip, middle_tip) > palm_scale * 0.38
            and not pinched
        )
        scroll_delta = 0.0
        if two_fingers:
            current_scroll_y = (index_tip[1] + middle_tip[1]) / 2
            if self._scroll_y is not None:
                scroll_delta = self._scroll_y - current_scroll_y
            self._scroll_y = current_scroll_y
        else:
            self._scroll_y = None

        self.frame_ready.emit(target_x, target_y, pinched, scroll_delta, two_fingers)
