"""ISA-5.1 identification letters: turns 'PSHH' into words, by rule rather than by model."""
import re

FIRST = {"A": "Analysis", "B": "Burner / flame", "C": "Conductivity", "D": "Density", "E": "Voltage", "F": "Flow",
         "G": "Gauging / position", "H": "Hand", "I": "Current", "J": "Power", "K": "Time / schedule", "L": "Level",
         "M": "Moisture", "N": "User-defined", "O": "User-defined", "P": "Pressure", "Q": "Quantity", "R": "Radiation",
         "S": "Speed / solenoid", "T": "Temperature", "U": "Multivariable", "V": "Vibration", "W": "Weight",
         "X": "Unclassified", "Y": "Event / state", "Z": "Position"}
SPECIAL = {"PSV": "Pressure safety (relief) valve", "PRV": "Pressure relief valve", "TSV": "Thermal relief valve",
           "SDV": "Shutdown valve", "ESDV": "Emergency shutdown valve", "XV": "On/off valve", "BDV": "Blowdown valve",
           "SY": "Solenoid / shutdown relay", "HS": "Hand switch", "FO": "Restriction orifice", "RO": "Restriction orifice",
           "PSE": "Rupture disc", "MOV": "Motor-operated valve", "HV": "Hand valve", "I": "Interlock",
           "FE": "Flow element", "TW": "Thermowell", "PCV": "Self-acting pressure control valve"}
FUNC = {"A": "alarm", "C": "controller", "E": "element", "G": "gauge", "I": "indicator", "K": "control station",
        "L": "light", "Q": "totaliser", "R": "recorder", "S": "switch", "T": "transmitter", "V": "valve", "W": "well",
        "X": "function", "Y": "relay / compute", "Z": "actuator"}
LEVEL = {"HHH": "high-high-high", "LLL": "low-low-low", "HH": "high-high", "LL": "low-low", "H": "high", "L": "low"}


def split(tag):
    """'PSV-30103A' -> ('PSV', '30103', 'A'). Tolerates unit prefixes such as '20-PT-1001'."""
    m = re.search(r"(?:^|[-_ ])([A-Z]{1,5})[-_ ]?(\d{1,}(?:[-.]\d+)*)[-_ ]?([A-Z]{0,2}(?:/[A-Z])*)$", (tag or "").upper().strip())
    return (m.group(1), m.group(2), m.group(3)) if m else ("", "", "")


def normalise(tag):
    a, n, s = split(tag)
    t = re.sub(r"\s+", "", (tag or "").upper())
    return f"{a}-{n}{s}" if a and re.fullmatch(r"[A-Z]{1,5}-?\d[\d.\-]*[A-Z/]*", t) else t


def describe(letters):
    if letters in SPECIAL:
        return SPECIAL[letters]
    if not letters or letters[0] not in FIRST:
        return ""
    var, rest = FIRST[letters[0]], letters[1:]
    if rest[:1] == "D" and len(rest) > 1:
        var, rest = "Differential " + var.lower(), rest[1:]
    level = ""
    m = re.match(r"^(.*?[AS])(HHH|LLL|HH|LL|H|L)$", rest)
    if m:
        rest, level = m.group(1), LEVEL[m.group(2)]
    words = [FUNC.get(c, "") for c in rest]
    if rest == "IT":
        words = ["indicating transmitter"]
    elif rest == "IC":
        words = ["indicating controller"]
    return " ".join(w for w in [var, *words, level] if w)


def variable(letters):
    if letters in ("SDV", "ESDV", "XV", "BDV", "SY", "I", "MOV"):
        return "Safety / on-off"
    return FIRST.get(letters[:1], "")
