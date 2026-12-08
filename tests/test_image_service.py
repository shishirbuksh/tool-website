"""Tests for ImageService: dependency gating, data validation, and error handling."""

import pytest

from apps.core.exceptions import ServiceError, ValidationException
from apps.tools_api.services.image_service import ImageService


class TestImageService:
    def test_remove_background_missing_deps(self, settings):
        svc = ImageService(settings)
        # Pillow installed -> invalid bytes raise Validation; without rembg -> ServiceError.
        with pytest.raises((ServiceError, ValidationException)):
            svc.remove_background(b"fake-image-data")

    def test_remove_watermark_missing_deps(self, settings, monkeypatch):
        svc = ImageService(settings)

        def mock_get_cv2():
            raise ServiceError("OpenCV not installed")

        monkeypatch.setattr(svc, "_get_cv2", mock_get_cv2)
        with pytest.raises((ServiceError, ValidationException), match="(OpenCV|NumPy|Invalid|empty)"):
            svc.remove_watermark(b"image-data", b"mask-data")

    def test_remove_watermark_invalid_data(self, settings):
        svc = ImageService(settings)
        with pytest.raises(ValidationException, match="must not be empty"):
            svc.remove_watermark(b"", b"")

    def test_bg_color_and_pixel_probe(self):
        import io

        from PIL import Image

        from apps.tools_api.services.image_service import _check_pixels_before_decode, _validate_bg_color

        assert _validate_bg_color("") == ""
        assert _validate_bg_color("transparent") == "transparent"
        assert _validate_bg_color("#ff00aa") == "#ff00aa"
        with pytest.raises(ValidationException, match="Invalid bg_color"):
            _validate_bg_color("red;bad")

        buf = io.BytesIO()
        Image.new("RGB", (4, 3)).save(buf, format="PNG")
        assert _check_pixels_before_decode(buf.getvalue()) == (4, 3)
