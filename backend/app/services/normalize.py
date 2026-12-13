import unicodedata

def normalize_name(text: str) -> str:
    """
    Normaliza un nombre: NFKD, elimina marcas diacríticas, minúsculas, colapsa espacios, strip, máx 200.
    Ejemplos: 'Cámara  Digital' -> 'camara digital'; 'PENDRIVE USB ' -> 'pendrive usb'.
    """
    if not text:
        return ""
    # NFKD decomposition
    nfkd = unicodedata.normalize('NFKD', text)
    # Strip non-spacing marks (diacritics)
    no_diacritics = "".join([c for c in nfkd if unicodedata.category(c) != 'Mn'])
    # Lowercase
    lower = no_diacritics.lower()
    # Collapse whitespace
    collapsed = " ".join(lower.split())
    # Max 200 length
    return collapsed[:200]
