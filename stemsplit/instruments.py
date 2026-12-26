"""The model's 53 outputs, in head order, with display names and overlap info."""

# Order matters: index in this list == index of the mask head in the checkpoint.
STEMS = [
    "accordion", "acoustic-guitar", "back-vocal", "banjo", "bass", "bassoon", "bells",
    "bowed_strings", "brass", "cello", "clarinet", "congas", "digital-piano", "dobro",
    "double-bass", "drums", "electric-guitar", "flute", "french-horn", "glockenspiel",
    "guitar", "harmonica", "harp", "harpsichord", "hh", "keys", "kick", "lead-vocal",
    "mandolin", "marimba", "oboe", "organ", "percussion", "piano", "saxophone", "sitar",
    "snare", "strings", "synth", "tambourine", "timpani", "toms", "triangle", "trombone",
    "trumpet", "tuba", "ukulele", "viola", "violin", "vocal", "wind", "wind-chimes",
    "woodwind",
]

FAMILIES = [
    ("Woodwind", ["flute", "clarinet", "oboe", "bassoon", "saxophone", "woodwind", "wind"]),
    ("Brass", ["trumpet", "trombone", "french-horn", "tuba", "brass"]),
    ("Voice", ["vocal", "lead-vocal", "back-vocal"]),
    ("Strings", ["violin", "viola", "cello", "double-bass", "bowed_strings", "strings"]),
    ("Guitar and plucked", ["guitar", "acoustic-guitar", "electric-guitar", "bass", "banjo",
                            "dobro", "mandolin", "ukulele", "sitar", "harp"]),
    ("Keys", ["piano", "digital-piano", "organ", "harpsichord", "synth", "keys",
              "accordion", "harmonica"]),
    ("Drums", ["drums", "kick", "snare", "toms", "hh"]),
    ("Percussion", ["percussion", "congas", "tambourine", "triangle", "timpani", "marimba",
                    "glockenspiel", "bells", "wind-chimes"]),
]

_LABELS = {
    "back-vocal": "Backing vocals", "lead-vocal": "Lead vocals", "vocal": "All vocals",
    "bowed_strings": "All bowed strings", "strings": "String section", "hh": "Hi-hat",
    "brass": "All brass", "woodwind": "All woodwind", "wind": "All wind",
    "guitar": "All guitars", "keys": "All keys", "drums": "Drum kit",
    "percussion": "All percussion", "bass": "Bass guitar",
}

# Group outputs contain their members. Used so "everything else" does not subtract
# the same sound twice when a group and one of its members are both selected.
_BRASS = {"trumpet", "trombone", "french-horn", "tuba"}
_WOODWIND = {"flute", "clarinet", "oboe", "bassoon", "saxophone"}
_BOWED = {"violin", "viola", "cello", "double-bass"}
CONTAINS = {
    "woodwind": _WOODWIND,
    "brass": _BRASS,
    "wind": _WOODWIND | _BRASS | {"woodwind", "brass"},
    "vocal": {"lead-vocal", "back-vocal"},
    "bowed_strings": _BOWED,
    "strings": _BOWED | {"bowed_strings"},
    "guitar": {"acoustic-guitar", "electric-guitar"},
    "keys": {"piano", "digital-piano", "organ", "harpsichord"},
    "drums": {"kick", "snare", "toms", "hh"},
    "percussion": {"congas", "tambourine", "triangle", "timpani", "marimba",
                   "glockenspiel", "bells", "wind-chimes"},
}


def label(stem: str) -> str:
    return _LABELS.get(stem, stem.replace("-", " ").capitalize())


def is_group(stem: str) -> bool:
    return stem in CONTAINS


def without_overlaps(stems: list[str]) -> list[str]:
    """Drop stems already contained in another selected stem."""
    covered = set().union(*(CONTAINS.get(s, set()) for s in stems))
    return [s for s in stems if s not in covered]


def parse(names: list[str]) -> list[str]:
    """Resolve user input ("Flute", "bowed strings", "hi-hat") to stem ids."""
    def norm(s):
        return "".join(c for c in s.lower() if c.isalnum())
    lookup = {norm(label(s)): s for s in STEMS} | {norm(s): s for s in STEMS}
    lookup |= {"vocals": "vocal", "voice": "vocal", "sax": "saxophone", "horn": "french-horn"}
    out = []
    for n in names:
        if norm(n) not in lookup:
            raise ValueError(f"Unknown instrument '{n}'. Run the 'instruments' command for the list.")
        if lookup[norm(n)] not in out:
            out.append(lookup[norm(n)])
    return out
