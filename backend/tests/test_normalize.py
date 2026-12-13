
from app.services.normalize import normalize_name

def test_normalize():
    assert normalize_name("Cámara  Digital") == "camara digital"
    assert normalize_name("PENDRIVE USB ") == "pendrive usb"
    assert normalize_name("  ÁéíóúÑ  ") == "aeioun"
    assert normalize_name("a" * 250) == "a" * 200
