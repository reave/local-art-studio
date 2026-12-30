"""Art-technique helpers for the local-ai-art skill (numpy, Pillow, scipy only; OpenCV is optional)."""
import json
import sys
from pathlib import Path

# Exit code for "an optional dependency is missing" (documented in the skill's reference notes).
EXIT_MISSING_DEPENDENCY = 6

_MANIFEST = Path(__file__).resolve().parents[2] / "assets" / "models.json"


def _opencv_download_mb():
    """Approximate download size of the OpenCV wheel in MB, from the catalogue's python_packages entry."""
    try:
        packages = json.loads(_MANIFEST.read_text(encoding="utf-8-sig")).get("python_packages", [])
        pkg = next(p for p in packages if p.get("name") == "opencv-python-headless")
        return round(pkg["bytes_approx"] / 1e6)
    except (OSError, ValueError, StopIteration, KeyError, TypeError):
        return 48  # the wheel pinned in models.json when this was written


def require_cv2(what="loop-repick"):
    """Return the cv2 module, or exit with code 6 and the way to install it (`what` is the command that needs it)."""
    try:
        import cv2
    except ImportError:
        print(f"{what} needs opencv-python-headless; run Install-Stack.ps1 -Plan then -Install "
              f"(adds ~{_opencv_download_mb()} MB)", file=sys.stderr)
        raise SystemExit(EXIT_MISSING_DEPENDENCY) from None
    return cv2
