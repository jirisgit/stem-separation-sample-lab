"""File names: 003_kick_paperbasket_c#.wav. Only letters, digits, # and underscores."""
import re
import unicodedata

_SPECIAL = str.maketrans({"ß": "ss", "ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue",
                          "ø": "o", "ł": "l", "đ": "d", "æ": "ae", "♯": "#"})
_RESERVED = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)", re.I)
NUMBER = re.compile(r"^(\d{3,5})(?=_|$)")


def clean(text) -> str:
    text = unicodedata.normalize("NFC", str(text or "")).translate(_SPECIAL)
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9#]+", "_", text)).strip("_")


def build(parts, use, number=None) -> str:
    """parts: type, original, name, variant, bpm, pitch, octave, root, scale. use: which to include."""
    out = []
    if use.get("number") and number is not None:
        out.append(f"{number:03d}")
    out += [clean(parts.get("type"))]
    if use.get("original"):
        out.append(clean(parts.get("original")))
    out.append(clean(parts.get("name")))
    if use.get("variant"):
        out.append(clean(parts.get("variant")))
    if use.get("bpm") and parts.get("bpm"):
        out.append(f"{round(float(parts['bpm']))}bpm")
    if use.get("pitch") and parts.get("pitch"):
        octave = parts.get("octave")
        out.append(clean(parts["pitch"]) + (str(octave) if use.get("octave") and octave is not None else ""))
    if use.get("scale") and parts.get("root") and parts.get("scale"):
        out.append(clean(f"{parts['root']}_{parts['scale']}"))
    name = "_".join(p for p in out if p)[:150].strip("_") or "sample"
    return f"{name}_" if _RESERVED.fullmatch(name) else name


def number_of(stem):
    m = NUMBER.match(stem)
    return int(m[1]) if m else None
