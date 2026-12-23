"""
Vision I/O module for Echo Speak.
Handles screen capture and OCR operations.
"""

from __future__ import annotations

import os
import sys
from typing import Optional, Tuple
from loguru import logger

try:
    import cv2
    import numpy as np
    from PIL import Image
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False
    logger.warning("OpenCV not available")

try:
    import pytesseract
    TESSERACT_AVAILABLE = True
except ImportError:
    TESSERACT_AVAILABLE = False
    logger.warning("pytesseract not available")


_TESSERACT_BINARY_OK: Optional[bool] = None

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import config


class ScreenCaptureError(RuntimeError):
    """The screen could not be captured; the message says why, in words for the owner."""


_last_error = ""


def last_capture_error() -> str:
    """Why the last capture_screen() returned None ('' if it didn't)."""
    return _last_error


def _capture_wayland(env: dict) -> "np.ndarray":
    """Every output through the compositor's screencopy (grim). mss goes through XWayland, which gives a black
    frame on Hyprland with no error, so it is never used on a Wayland session."""
    import shutil
    import subprocess

    grim = shutil.which("grim", path=env.get("PATH"))
    if not grim:
        raise ScreenCaptureError("Screen capture on this Wayland desktop needs grim (the compositor's screenshot "
                                 "tool), and it isn't installed.")
    try:
        result = subprocess.run([grim, "-t", "png", "-"], capture_output=True, timeout=15, env=env)
    except subprocess.TimeoutExpired as exc:
        raise ScreenCaptureError("The screen capture (grim) took too long and was stopped.") from exc
    if result.returncode or not result.stdout:
        detail = result.stderr.decode(errors="replace").strip()[:300]
        raise ScreenCaptureError("The screen capture (grim) failed" + (f": {detail}" if detail else "."))
    image = cv2.imdecode(np.frombuffer(result.stdout, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ScreenCaptureError("The screen capture (grim) returned something that isn't an image.")
    return image


def capture_screen_checked() -> "np.ndarray":
    """Capture the screen or raise ScreenCaptureError saying why. A completely black frame is an error."""
    if not CV2_AVAILABLE:
        raise ScreenCaptureError("OpenCV isn't available for screen capture.")
    from agent.desktop_open import session_env

    env, _ = session_env()
    if env.get("WAYLAND_DISPLAY"):
        img = _capture_wayland(env)
    else:
        try:
            import mss

            with mss.mss() as sct:
                img = cv2.cvtColor(np.array(sct.grab(sct.monitors[1])), cv2.COLOR_BGRA2BGR)
        except Exception as e:
            raise ScreenCaptureError(f"Screen capture failed: {e}") from e
    if not img.size or int(img.max()) == 0:
        raise ScreenCaptureError("The screen capture came back completely black, so there is nothing to read. "
                                 "The desktop may be locked or the capture tool is blocked.")
    return img


def capture_screen() -> Optional[np.ndarray]:
    """
    Capture the current screen.

    Returns:
        Screen image as numpy array, or None on failure (last_capture_error() says why).
    """
    global _last_error
    try:
        img = capture_screen_checked()
        _last_error = ""
        logger.debug("Screen captured successfully")
        return img
    except Exception as e:
        _last_error = str(e)
        logger.error(f"Screen capture failed: {e}")
        return None


def capture_region(left: int, top: int, width: int, height: int) -> Optional[np.ndarray]:
    """
    Capture a specific region of the screen.

    Args:
        left: X coordinate of left edge.
        top: Y coordinate of top edge.
        width: Width of region.
        height: Height of region.

    Returns:
        Captured region as numpy array or None on failure.
    """
    if not CV2_AVAILABLE:
        logger.error("OpenCV not available for region capture")
        return None

    try:
        import mss

        with mss.mss() as sct:
            monitor = {
                "left": left,
                "top": top,
                "width": width,
                "height": height
            }
            screenshot = sct.grab(monitor)

            img = np.array(screenshot)
            img = cv2.cvtColor(img, cv2.COLOR_BGRA2BGR)
            logger.debug(f"Region captured: {left}x{top} {width}x{height}")
            return img

    except Exception as e:
        logger.error(f"Region capture failed: {e}")
        return None


def perform_ocr(image: np.ndarray, lang: str = 'eng') -> str:
    """
    Perform OCR on an image to extract text.

    Args:
        image: Input image as numpy array.
        lang: Language for OCR (default: 'eng').

    Returns:
        Extracted text as string.
    """
    global _TESSERACT_BINARY_OK

    if not TESSERACT_AVAILABLE:
        return ""

    try:
        tesseract_path = config.tesseract_path
        if tesseract_path:
            pytesseract.tesseract_cmd = tesseract_path

        if _TESSERACT_BINARY_OK is None:
            try:
                pytesseract.get_tesseract_version()
                _TESSERACT_BINARY_OK = True
            except Exception as e:
                _TESSERACT_BINARY_OK = False
                logger.warning(f"Tesseract OCR engine not available: {e}")

        if not _TESSERACT_BINARY_OK:
            return ""

        if len(image.shape) == 3:
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
        else:
            gray = image

        _, thresh = cv2.threshold(gray, 150, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        text = pytesseract.image_to_string(thresh, lang=lang)
        logger.debug(f"OCR extracted {len(text)} characters")
        return text.strip()

    except Exception as e:
        logger.error(f"OCR failed: {e}")
        return ""


def perform_ocr_with_boxes(image: np.ndarray, lang: str = 'eng') -> Tuple[str, list]:
    """
    Perform OCR with bounding box information.

    Args:
        image: Input image as numpy array.
        lang: Language for OCR.

    Returns:
        Tuple of (extracted text, list of bounding boxes).
    """
    global _TESSERACT_BINARY_OK

    if not TESSERACT_AVAILABLE:
        return "", []

    try:
        tesseract_path = config.tesseract_path
        if tesseract_path:
            pytesseract.tesseract_cmd = tesseract_path

        if _TESSERACT_BINARY_OK is None:
            try:
                pytesseract.get_tesseract_version()
                _TESSERACT_BINARY_OK = True
            except Exception as e:
                _TESSERACT_BINARY_OK = False
                logger.warning(f"Tesseract OCR engine not available: {e}")

        if not _TESSERACT_BINARY_OK:
            return "", []

        data = pytesseract.image_to_data(
            image,
            lang=lang,
            output_type=pytesseract.Output.DICT
        )

        text_parts = []
        boxes = []

        for i, text in enumerate(data['text']):
            if text.strip() and int(data['conf'][i]) > 30:
                text_parts.append(text)
                boxes.append({
                    'text': text,
                    'x': data['left'][i],
                    'y': data['top'][i],
                    'width': data['width'][i],
                    'height': data['height'][i],
                    'confidence': data['conf'][i]
                })

        return " ".join(text_parts), boxes

    except Exception as e:
        logger.error(f"OCR with boxes failed: {e}")
        return "", []


def save_image(image: np.ndarray, path: str) -> bool:
    """
    Save an image to disk.

    Args:
        image: Image to save.
        path: File path to save to.

    Returns:
        True on success, False on failure.
    """
    try:
        if isinstance(image, np.ndarray):
            if len(image.shape) == 3:
                image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
            image = Image.fromarray(image)

        image.save(path)
        logger.info(f"Image saved to: {path}")
        return True
    except Exception as e:
        logger.error(f"Failed to save image: {e}")
        return False


def analyze_screen_content(image: Optional[np.ndarray] = None) -> dict:
    """
    Analyze screen content and extract information.

    Args:
        image: Optional pre-captured screen image.

    Returns:
        Dictionary with analysis results.
    """
    if image is None:
        image = capture_screen()
        if image is None:
            return {"error": last_capture_error() or "Failed to capture screen"}

    ocr_text = perform_ocr(image)

    return {
        "text": ocr_text,
        "text_length": len(ocr_text),
        "has_text": bool(ocr_text.strip()),
        "image_size": {
            "width": image.shape[1],
            "height": image.shape[0]
        }
    }


def get_screen_info() -> dict:
    """
    Get information about the screen/monitor.

    Returns:
        Dictionary with screen information.
    """
    try:
        import mss
        with mss.mss() as sct:
            monitors = []
            for i, monitor in enumerate(sct.monitors[1:], 1):
                monitors.append({
                    "index": i,
                    "left": monitor["left"],
                    "top": monitor["top"],
                    "width": monitor["width"],
                    "height": monitor["height"]
                })

            return {
                "monitor_count": len(monitors),
                "monitors": monitors,
                "primary": monitors[0] if monitors else None
            }
    except Exception as e:
        logger.error(f"Failed to get screen info: {e}")
        return {"error": str(e)}


class VisionManager:
    """Manager class for vision operations."""

    def __init__(self):
        """Initialize the vision manager."""
        self.last_capture = None
        logger.info("Vision manager initialized")

    def capture_and_analyze(self) -> dict:
        """
        Capture screen and perform full analysis.

        Returns:
            Analysis results dictionary.
        """
        image = capture_screen()
        if image is None:
            return {"error": last_capture_error() or "Screen capture failed"}

        self.last_capture = image
        return analyze_screen_content(image)

    def capture_and_ocr(self) -> str:
        """
        Capture screen and extract text.

        Returns:
            Extracted text string.
        """
        image = capture_screen()
        if image is None:
            return last_capture_error() or "Failed to capture screen"

        return perform_ocr(image)

    def get_screen_info(self) -> dict:
        """Get screen information."""
        return get_screen_info()


def create_vision_manager() -> VisionManager:
    """
    Create a vision manager instance.

    Returns:
        Configured VisionManager instance.
    """
    return VisionManager()
