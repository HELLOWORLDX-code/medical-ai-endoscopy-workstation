from io import BytesIO

from PIL import Image

from src.yolo_detector import detect_endoscopy_lesions, detector_readiness, risk_level


def _image_bytes() -> bytes:
    img = Image.new("RGB", (96, 96), (130, 65, 55))
    out = BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def test_yolo_risk_level_boundaries():
    assert risk_level(0.25) == "低可信疑似"
    assert risk_level(0.40) == "中可信疑似"
    assert risk_level(0.70) == "高可信疑似"


def test_yolo_detector_returns_structured_fallback_when_model_missing(monkeypatch, tmp_path):
    detector_readiness.cache_clear()
    monkeypatch.setattr("src.yolo_detector.model_path", lambda: tmp_path / "missing.pt")

    result = detect_endoscopy_lesions(_image_bytes(), "case.png", "默认模式")

    assert result["available"] is False
    assert result["findings"] == []
    assert "暂不可用" in result["message"]
    assert "未找到模型文件" in result["reason"]
    detector_readiness.cache_clear()
