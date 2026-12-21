"""face detection -> quality -> liveness -> embedding. Images stay in memory only."""
import cv2
import numpy as np
from insightface.app import FaceAnalysis

from .config import settings


class PipelineError(Exception):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


_app: FaceAnalysis | None = None


def _get_app() -> FaceAnalysis:
    global _app
    if _app is None:
        _app = FaceAnalysis(
            name="buffalo_l",
            providers=["CPUExecutionProvider"],
            allowed_modules=["detection", "recognition"],
        )
        _app.prepare(ctx_id=-1, det_size=(640, 640))
    return _app


def preload():
    _get_app()


# 1) decode + detect ------------------------------------------------------
def decode(data: bytes) -> np.ndarray:
    if len(data) > settings.max_image_bytes:
        raise PipelineError("image_too_large")
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise PipelineError("bad_image")
    return img


def detect(img: np.ndarray):
    faces = _get_app().get(img)
    if not faces:
        raise PipelineError("no_face")
    if len(faces) > 1:
        raise PipelineError("multiple_faces")
    return faces[0]


# 2) quality ----------------------------------------------------------------
def check_quality(img: np.ndarray, face) -> None:
    if float(face.det_score) < settings.min_det_score:
        raise PipelineError("low_confidence")
    x1, y1, x2, y2 = [max(int(v), 0) for v in face.bbox]
    if min(x2 - x1, y2 - y1) < settings.min_face_px:
        raise PipelineError("face_too_small")
    crop = cv2.cvtColor(img[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    if crop.size == 0:
        raise PipelineError("low_confidence")
    if cv2.Laplacian(crop, cv2.CV_64F).var() < settings.min_blur_var:
        raise PipelineError("blurry")
    if not 40 <= float(crop.mean()) <= 220:
        raise PipelineError("bad_lighting")


# 3) liveness (active head-turn challenge) -------------------------------------
def _nose_offset(face) -> float:
    """Nose x-position relative to eye centre, in units of eye distance (raw, unmirrored image).
    kps order: [eye_img_left, eye_img_right, nose, mouth_left, mouth_right]."""
    k = face.kps
    eye_dist = abs(k[1][0] - k[0][0]) or 1.0
    return float((k[2][0] - (k[0][0] + k[1][0]) / 2) / eye_dist)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def check_liveness(neutral, turned, action: str) -> None:
    """action 'left' / 'right' = the user's own left/right (nose moves the opposite way in a raw image)."""
    if abs(_nose_offset(neutral)) > settings.max_neutral_yaw:
        raise PipelineError("first_frame_not_frontal")
    delta = _nose_offset(turned) - _nose_offset(neutral)
    moved = delta <= -settings.min_yaw_delta if action == "right" else delta >= settings.min_yaw_delta
    if not moved:
        raise PipelineError("liveness_failed")
    # both frames must be the same person
    if cosine(neutral.normed_embedding, turned.normed_embedding) < settings.match_threshold:
        raise PipelineError("frames_identity_mismatch")


# 4) full pipeline -----------------------------------------------------------
def process(neutral_bytes: bytes, turned_bytes: bytes, action: str) -> np.ndarray:
    img1, img2 = decode(neutral_bytes), decode(turned_bytes)
    f1, f2 = detect(img1), detect(img2)
    check_quality(img1, f1)
    check_quality(img2, f2)
    check_liveness(f1, f2, action)
    return f1.normed_embedding.astype(np.float32)


# 5) single-image face login ----------------------------------------------
def process_login(image_bytes: bytes, enrolled_embedding: np.ndarray) -> np.ndarray:
    """Find a suitable face matching the enrolled identity in a camera frame."""
    img = decode(image_bytes)
    faces = _get_app().get(img)

    if not faces:
        raise PipelineError("no_face")

    height, width = img.shape[:2]
    matching_face = None
    best_similarity = -1.0
    suitable_faces = 0

    for face in faces:
        try:
            x1, y1, x2, y2 = [int(v) for v in face.bbox]

            # Ignore faces that are cut off by the image boundary.
            if x1 <= 2 or y1 <= 2 or x2 >= width - 2 or y2 >= height - 2:
                continue

            check_quality(img, face)

            # Ignore side-facing faces.
            if abs(_nose_offset(face)) > settings.max_neutral_yaw:
                continue

            suitable_faces += 1
            embedding = face.normed_embedding.astype(np.float32)
            similarity = cosine(embedding, enrolled_embedding)

            if similarity > best_similarity:
                best_similarity = similarity
                matching_face = embedding

        except PipelineError:
            # Ignore unsuitable faces and evaluate the remaining faces.
            continue

    if suitable_faces == 0:
        raise PipelineError("no_suitable_face")

    if matching_face is None or best_similarity < settings.match_threshold:
        raise PipelineError("face_login_failed")

    return matching_face
