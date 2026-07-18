"""Contrôle gestuel macOS avec la webcam et Vision, sans MediaPipe."""

import math
import threading
import time

from PyQt6.QtCore import QThread, pyqtSignal


_CAMERA_DELEGATE_CLASS = None


def _out_value(value):
    """PyObjC renvoie parfois (résultat, NSError) pour les arguments out."""
    if isinstance(value, tuple):
        return value[0]
    return value


def _clamp(value, low=0.0, high=1.0):
    return max(low, min(high, value))


class TouchlessWorker(QThread):
    frame_ready = pyqtSignal(float, float, bool, float, bool)
    tracking_changed = pyqtSignal(bool)
    status_changed = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._stop_requested = False
        self._session = None
        self._delegate = None
        self._processing_lock = threading.Lock()
        self._last_frame_at = 0.0
        self._last_diagnostic_at = 0.0
        self._last_tracking = None
        self._vision_request = None
        self._scroll_y = None
        self._pinch_latched = False

    def stop(self):
        self._stop_requested = True

    def run(self):
        global _CAMERA_DELEGATE_CLASS
        try:
            import AVFoundation
            import Vision
            import dispatch
            import objc
            from Foundation import NSObject
        except ImportError:
            self.failed.emit(
                "Mode Touchless indisponible. Réinstalle les dépendances avec pip install -r requirements.txt."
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
                    self.worker._process_sample(sample_buffer, Vision)

            _CAMERA_DELEGATE_CLASS = CameraDelegate

        try:
            status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(
                AVFoundation.AVMediaTypeVideo
            )
            if status == AVFoundation.AVAuthorizationStatusDenied:
                self.failed.emit(
                    "Caméra refusée. Autorise iArtios ou Terminal dans Réglages Système > Confidentialité et sécurité > Caméra."
                )
                return
            if status == AVFoundation.AVAuthorizationStatusRestricted:
                self.failed.emit("La caméra est restreinte sur ce Mac.")
                return
            if status == AVFoundation.AVAuthorizationStatusNotDetermined:
                permission_event = threading.Event()
                permission = {"granted": False}

                def permission_callback(granted):
                    permission["granted"] = bool(granted)
                    permission_event.set()

                AVFoundation.AVCaptureDevice.requestAccessForMediaType_completionHandler_(
                    AVFoundation.AVMediaTypeVideo, permission_callback
                )
                permission_event.wait(20)
                if not permission["granted"]:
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
            queue = dispatch.dispatch_queue_create(
                b"ai.iartios.touchless.camera", dispatch.DISPATCH_QUEUE_SERIAL
            )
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

    def _set_tracking(self, tracking):
        tracking = bool(tracking)
        if not tracking:
            self._pinch_latched = False
        if tracking != self._last_tracking:
            self._last_tracking = tracking
            self.tracking_changed.emit(tracking)

    def _process_sample(self, sample_buffer, Vision):
        if self._stop_requested:
            return
        now = time.monotonic()
        if now - self._last_frame_at < 1 / 30:
            return
        if not self._processing_lock.acquire(blocking=False):
            return
        self._last_frame_at = now
        try:
            request = self._vision_request
            if request is None:
                return
            handler = Vision.VNImageRequestHandler.alloc().initWithCMSampleBuffer_orientation_options_(
                sample_buffer, 1, None
            )
            performed = handler.performRequests_error_([request], None)
            if isinstance(performed, tuple) and not performed[0]:
                self._set_tracking(False)
                return
            results = request.results() or []
            if not results:
                self._set_tracking(False)
                self._scroll_y = None
                return

            recognized = results[0].recognizedPointsForJointsGroupName_error_(
                Vision.VNHumanHandPoseObservationJointsGroupNameAll, None
            )
            points = _out_value(recognized) or {}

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
            if not all((index_tip, thumb_tip, middle_mcp, wrist)):
                self._set_tracking(False)
                return

            self._set_tracking(True)
            # Coordonnées brutes : le léger filtrage est fait une seule fois
            # côté curseur afin de ne pas créer de retard cumulatif.
            target_x = _clamp(1.0 - index_tip[0])
            # Vision utilise une origine en bas à gauche, contrairement à
            # l'écran Qt dont l'origine est en haut à gauche.
            target_y = _clamp(1.0 - index_tip[1])
            if now - self._last_diagnostic_at >= 1.0:
                self._last_diagnostic_at = now
                self.status_changed.emit(
                    f"index normalisé x={target_x:.3f}, y={target_y:.3f}"
                )

            palm_scale = max(0.04, math.dist(wrist, middle_mcp))
            pinch_ratio = math.dist(index_tip, thumb_tip) / palm_scale
            # Deux seuils différents empêchent le clic de trembler entre
            # appuyé/relâché lorsque les doigts sont presque joints.
            if self._pinch_latched:
                self._pinch_latched = pinch_ratio < 0.78
            else:
                self._pinch_latched = pinch_ratio < 0.55
            pinched = self._pinch_latched

            two_fingers = bool(
                index_pip
                and middle_tip
                and middle_pip
                and ring_tip
                and ring_pip
                and little_tip
                and little_pip
                and index_tip[1] > index_pip[1] + 0.025
                and middle_tip[1] > middle_pip[1] + 0.025
                and ring_tip[1] < ring_pip[1] + 0.015
                and little_tip[1] < little_pip[1] + 0.015
                and math.dist(index_tip, middle_tip) > palm_scale * 0.38
                and not pinched
            )
            scroll_delta = 0.0
            if two_fingers:
                current_scroll_y = (index_tip[1] + middle_tip[1]) / 2
                if self._scroll_y is not None:
                    scroll_delta = current_scroll_y - self._scroll_y
                self._scroll_y = current_scroll_y
            else:
                self._scroll_y = None

            self.frame_ready.emit(
                target_x,
                target_y,
                pinched,
                scroll_delta,
                two_fingers,
            )
        except Exception:
            self._set_tracking(False)
        finally:
            self._processing_lock.release()
