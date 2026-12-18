"""
Address Normalization Script
----------------------------
Reads a CSV exported from Google Sheets, normalizes the US polling place addresses
in one column, and writes a new CSV ready to re-import. Last updated 2026-12-18.

Usage:
    pip3 install pandas usaddress
    python3 normalize_addresses.py --input addresses.csv --column "Address" --output normalized.csv

Required file:
    known_cities.csv must sit in the same folder as this script. It lists real place
    names by state (the 2024 US Census Gazetteer places and county subdivisions, plus
    postal town names found in past polling files) and is used to find the city when
    there is no comma before it, as in "115 DAVIS EL PASO TX 79907". Add a row
    (state, city) for any real city that is flagged "city not in known_cities.csv".
    Without the file the script still runs, but prints a warning and skips that check.

Guiding rule:
    This is polling location data, so a wrong change could send voters to the wrong
    place. When the script cannot be sure, it leaves the text alone and flags the row
    for review instead of guessing. Each flag says why in Normalization_Notes.

What the script does, in order:
  1. Cleans the text: trims and collapses spaces, turns web codes back into
     characters ("&amp;" -> "&"), removes double quotes, removes periods (keeping
     decimals such as "112.3" and road names such as "P.5 Road"), and turns a
     leading number word into a digit ("One Main St" -> "1 Main St", but not the
     town of Three Oaks).
  2. Joins or separates text that confuses the parser: "U S Hwy" -> "US Hwy",
     "P O Box" -> "PO Box", "US-14 / 34" -> "US-14/34", "NH-Rt 175" -> "NH Route 175",
     a ZIP+4 split by a space, a state stuck to its ZIP ("CA93306" -> "CA 93306"),
     and spells out unclear road abbreviations
     ("St Rt 95" -> "State Route 95", "Co Rd 12" -> "County Road 12").
  3. Parses the address with usaddress, then checks the city it chose. A comma before
     the city is trusted; with no comma, the last words are compared with
     known_cities.csv ("1100 Brickyard Pkwy Mt Pleasant" -> city "Mt Pleasant").
  4. Rebuilds a single line in the original word order:
     "{street}, {building}, {unit}, {PO box}, {city}, {state} {ZIP}".
  5. Applies the house style:
       - Street types and directions abbreviated (Street -> St, North -> N), except a
         direction that is the street name itself ("South St").
       - County Road -> CR; Route, State Route and NH Route spelled out (USPS Pub 28,
         Appendix F); a bare "SR" left alone because it can mean State Road or Route.
       - Floor -> "Fl 2", Building -> "Bldg", Suite -> "Ste", Room -> "Rm".
       - Saint, Mount and Fort in city names -> St, Mt, Ft.
       - Title case, with capitals kept for road designators (US, FM, CR, NC 268,
         Hwy UU), names (McDonough, MacVicar, DeKalb), initials (AD Lewis Ave) and
         short capital words in mixed-case sources (USAA Blvd).
       - Lowercase ordinals (1st), "'s" (McDonald's), "Land O' Lakes" kept.
  6. Flags rows for review (see find_problems and correct_city), including: could not
     be parsed, not a street address, words lost from the original, unclear or repeated
     city, city not in the list, bad or placeholder ZIP, ZIP not in the state, phone
     number, house number typed twice, text before a colon, unit with no number,
     bracket notes, and road names split in two.
  7. Writes the output CSV with three new columns: Normalized_Address,
     Normalization_Status (ok, review or empty) and Normalization_Notes.
"""

import argparse
import csv
import html
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import usaddress

# ---------------------------------------------------------------------------
# Abbreviation maps (full name → abbreviation)
# ---------------------------------------------------------------------------
STREET_TYPES = {
    "Street": "St", "Avenue": "Ave", "Boulevard": "Blvd", "Drive": "Dr",
    "Road": "Rd", "Lane": "Ln", "Court": "Ct", "Place": "Pl",
    "Parkway": "Pkwy", "Highway": "Hwy", "Freeway": "Fwy",
    "Circle": "Cir", "Terrace": "Ter", "Trail": "Trl",
    "Square": "Sq", "Alley": "Aly", "Bend": "Bnd", "Bridge": "Brg",
    "Bypass": "Byp", "Crossing": "Xing", "Way": "Way", "Wy": "Way",
    "Av": "Ave", "Terr": "Ter", "Extension": "Ext", "Expressway": "Expy",
    "Turnpike": "Tpke", "Plaza": "Plz", "Cove": "Cv",
    "Pky": "Pkwy", "Blv": "Blvd", "Bvd": "Blvd", "Lp": "Loop",
    "Center": "Ctr", "Cntr": "Ctr", "Streets": "Sts",
    "Crescent": "Cres", "Tpk": "Tpke", "Trnpk": "Tpke", "Tnpk": "Tpke",
    "Pwky": "Pkwy", "Pkw": "Pkwy", "Str": "St",
    "Rte": "Route", "Rt": "Route",
    # Rural / numbered road types — preserve as title case
    "Route": "Route", "County Road": "CR", "County Rd": "CR", "Us Highway": "US Hwy",
    "County Highway": "County Hwy", "County Hiway": "County Hwy", "County Hwy": "County Hwy",
    "State Highway": "State Hwy", "State Road": "State Rd", "Farm Road": "Farm Rd",
    "State Route": "State Route",
    "Township Road": "Twp Rd", "Twp Road": "Twp Rd", "Twp Rd": "Twp Rd",
    "Township Rd": "Twp Rd",
}

CARDINAL_DIRECTIONS = {
    "North": "N", "South": "S", "East": "E", "West": "W",
    "Northeast": "NE", "Northwest": "NW", "Southeast": "SE", "Southwest": "SW",
    # Already-abbreviated inputs (title-cased by usaddress)
    "Ne": "NE", "Nw": "NW", "Se": "SE", "Sw": "SW",
    "N": "N", "S": "S", "E": "E", "W": "W",
}

SPELLED_OUT_DIRECTIONS = {
    "North", "South", "East", "West", "Northeast", "Northwest", "Southeast", "Southwest",
}

UNIT_TYPES = {
    "Apartment": "Apt", "Suite": "Ste", "Floor": "Fl", "Flr": "Fl",
    "Room": "Rm", "Department": "Dept", "Building": "Bldg",
    # already short — keep as-is
    "Apt": "Apt", "Ste": "Ste", "Unit": "Unit", "Fl": "Fl", "Rm": "Rm",
}

# Shortened in city names only: "Saint Louis" -> "St Louis", but "Saint Charles Ave" is kept.
CITY_WORDS = {"Saint": "St", "Mount": "Mt", "Fort": "Ft"}

# Used to catch a city word that was mistaken for a state ("New, LONDON 03257").
VALID_STATES = set(
    "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO "
    "MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY "
    "DC PR VI GU AS MP".split()
)


# Street types that usaddress sometimes leaves inside the street name ("Kings Square W").
NAME_ENDING_TYPES = {"Square", "Trail", "Crescent", "Street", "Avenue", "Road", "Drive",
                     "Lane", "Boulevard", "Parkway", "Circle", "Terrace"}

# First words of many city names. One left at the end of a street ("461 LCR 502 Point")
# usually means the city was cut in half.
CITY_FIRST_WORDS = {
    "Mt", "Mount", "Ft", "Fort", "Pt", "Point", "El", "La", "Port", "San", "Santa", "Los",
    "Las", "New", "Van", "Corpus", "Cape", "Pass", "Bay", "Saint",
}

# First three ZIP digits used in each state, as ranges.
ZIP_PREFIXES = {
    "AL": "350-369", "AK": "995-999", "AZ": "850-865", "AR": "716-729", "CA": "900-961",
    "CO": "800-816", "CT": "060-069", "DE": "197-199", "DC": "200-205 569", "FL": "320-349",
    "GA": "300-319 398-399", "HI": "967-968", "ID": "832-838", "IL": "600-629", "IN": "460-479",
    "IA": "500-528", "KS": "660-679", "KY": "400-427", "LA": "700-714", "ME": "039-049",
    "MD": "206-219", "MA": "010-027 055", "MI": "480-499", "MN": "550-567", "MS": "386-397",
    "MO": "630-658", "MT": "590-599", "NE": "680-693", "NV": "889-898", "NH": "030-038",
    "NJ": "070-089", "NM": "870-884", "NY": "005 063 100-149", "NC": "270-289", "ND": "580-588",
    "OH": "430-459", "OK": "730-749", "OR": "970-979", "PA": "150-196", "RI": "028-029",
    "SC": "290-299", "SD": "570-577", "TN": "370-385", "TX": "733 750-799 885", "UT": "840-847",
    "VT": "050-059", "VA": "201 220-246", "WA": "980-994", "WV": "247-268", "WI": "530-549",
    "WY": "820-831 834", "PR": "006-007 009", "VI": "008", "GU": "969", "MP": "969", "AS": "967",
}

# Numbered Texas roads that usaddress can mistake for a unit or a rural mail route.
NUMBERED_ROAD_PREFIXES = {"RR", "HCR", "LCR"}


# ---------------------------------------------------------------------------
# Core normalization helpers
# ---------------------------------------------------------------------------

def clean_whitespace(text: str) -> str:
    """
    Strip leading/trailing space and collapse internal whitespace. Web codes such as
    "&amp;" and "&#39;" are turned back into "&" and "'", and double quotes, which are
    never part of an address ('2009 " 7TH AVE"'), are removed.
    """
    text = html.unescape(str(text))
    text = text.replace('"', " ")
    return re.sub(r"\s+", " ", text.strip()).strip(" ,")



def remove_periods(text: str) -> str:
    """
    Remove periods, except decimal points, so "Mile Marker 112.3" does not become 1123.
    A period with no space after it becomes a space ("E.Clark" -> "E Clark"), but
    initials stay together ("S.W." -> "SW"). Decimal road names ("P.5 Road") are kept.
    """
    decimal_road = r"(?!(?<=\b[A-Za-z]\.)\d+ (?:Road|Rd)\b)"
    text = re.sub(rf"(?<=[A-Za-z])\.{decimal_road}(?=[A-Za-z]{{2}}|\d)", " ", text, flags=re.IGNORECASE)
    return re.sub(rf"(?<!\d)\.{decimal_road}|\.(?!\d)", "", text, flags=re.IGNORECASE)


# What must follow "County Road" for it to become CR: a number or a lettered name.
# A two-letter name must be doubled ("NN") or end the street part ("PB,"), so
# "County Rd St Cloud" is not read as a road called "ST".
COUNTY_ROAD_ID = r"(?=\d|[A-Z]\b(?!')|([A-Z])\1\b|(?!NE\b|NW\b|SE\b|SW\b)[A-Z]{2}(?:,|$))"


def replace_ignoring_case(pattern: str, replacement: str, text: str) -> str:
    return re.sub(pattern, replacement, text, flags=re.IGNORECASE)


def spell_out_road_names(text: str) -> str:
    """
    Spell out unclear road abbreviations before parsing, because usaddress reads
    full names more reliably. abbreviate_county_road() shortens them afterwards.
    Each rule needs a road number or letter to follow, so "Genesee St Rd" is left alone.
    """
    text = replace_ignoring_case(
        rf"\b(?:County|Cnty|Cty|Co) (?:Road|Rd) {COUNTY_ROAD_ID}", "County Road ", text)

    # A bare "SR" is left alone, because it can mean State Road or State Route.
    # "St" means State only right after the house number or a direction. In
    # "Main St Hwy 12" it means Street.
    state_word = r"(?:\bState|(?:(?<=^)|(?<=\d )|(?<=\b[NSEW] )|(?<=\bNorth )|(?<=\bSouth )|(?<=\bEast )|(?<=\bWest ))St)"
    text = replace_ignoring_case(rf"{state_word} (?:Route|Rte|Rt) (?=\d)", "State Route ", text)
    text = replace_ignoring_case(rf"{state_word} (?:Road|Rd) (?=\d)", "State Road ", text)
    text = replace_ignoring_case(rf"{state_word} (?:Highway|Hwy) (?=\d)", "State Highway ", text)

    text = replace_ignoring_case(
        r"\b(?:County|Cnty|Cty|Co) (?:Route|Rte|Rt) (?=\d)", "County Route ", text)
    # "CO Hwy 7" in Colorado is a state highway, so "Co" is left alone there.
    if not re.search(r"\bCO\b[\s,]*[\d-]*$", text, re.IGNORECASE):
        text = replace_ignoring_case(r"\bCo (?:Highway|Hwy) (?=\d)", "County Highway ", text)
    return text


def fix_spacing_before_parsing(text: str) -> str:
    """
    Join or separate characters that confuse usaddress:
      "U S Hwy 63" -> "US Hwy 63", "P O Box 67" -> "PO Box 67", "US-14 / 34" -> "US-14/34",
      "NH-Rt 175" -> "NH Route 175", and "Main St-Weirton" -> "Main St - Weirton", so a
      word stuck to the street with a dash is checked like any other extra text.
    Also separates a state code typed against its ZIP at the end of the address:
      "Bakersfield, CA93306" -> "Bakersfield, CA 93306". Only a real two-letter state
      code right before a 5- or 9-digit ZIP, at the very end, is split, so "Rm 12345"
      or a road number in the middle of the address is never touched.
    """
    text = re.sub(
        r"(?<=[\s,])([A-Za-z]{2})(\d{5}(?:-?\d{4})?)\s*$",
        lambda m: f"{m.group(1)} {m.group(2)}" if m.group(1).upper() in VALID_STATES else m.group(0),
        text)
    text = re.sub(r"\bU S\b(?= (?:Hwy|Highway|Route|Rte|Rt)\b)", "US", text, flags=re.IGNORECASE)
    text = re.sub(r"\bP O Box\b", "PO Box", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<=\d) / (?=\d)", "/", text)
    text = re.sub(r"\b([A-Za-z]{2})-(?:Rte|Rt)\b", lambda m: f"{m.group(1)} Route", text, flags=re.IGNORECASE)
    street_type_words = "|".join(sorted({*STREET_TYPES, *STREET_TYPES.values()}, key=len, reverse=True))
    return re.sub(rf"\b({street_type_words})-(?=[A-Za-z])", r"\1 - ", text, flags=re.IGNORECASE)


def put_floor_number_last(text: str) -> str:
    """Rewrite "2nd Floor" and "Second Floor" as "Floor 2", which later becomes "Fl 2"."""
    floor_words = {
        "first": "1", "second": "2", "third": "3", "fourth": "4", "fifth": "5",
        "sixth": "6", "seventh": "7", "eighth": "8", "ninth": "9", "tenth": "10",
    }

    def rewrite(match: re.Match) -> str:
        number = match.group(1) or floor_words[match.group(2).lower()]
        return f"Floor {number}"

    # "Fl" followed by a ZIP, or ending the address, is Florida and not a floor.
    floor = r"(?:Floor|Flr|Fl(?!,?\s+\d{5}\b|,?$))"
    return re.sub(
        rf"\b(?:Fl )?(?:(\d+)(?:st|nd|rd|th)|({'|'.join(floor_words)})) {floor}\b",
        rewrite, text, flags=re.IGNORECASE)


def abbreviate_county_road(normalized: str, original: str) -> str:
    """
    Shorten any remaining "County Rd" to CR after parsing.

    usaddress reads the E in "County Road E" as the direction East, and "County Road
    East" ends up looking the same. The original shows which one it was, so a road is
    treated as lettered only if the original has the single letter.
    """
    has_lettered_road = re.search(r"\bCounty Road [NSEW]\b", original, re.IGNORECASE)
    if not has_lettered_road and re.search(r"\bCounty (?:Rd|Road) [NSEW]\b", normalized):
        return normalized
    return replace_ignoring_case(rf"\bCounty (?:Road|Rd) {COUNTY_ROAD_ID}", "CR ", normalized)


def restore_inner_capitals(text: str, original: str) -> str:
    """
    Put back capitals the source had on purpose:
      - inside a name: Macvicar -> MacVicar, Dekalb -> DeKalb
      - initials written with periods: "A.D. Lewis Ave" -> "AD Lewis Ave"
      - short all-capital words in a source that is not all capitals: "USAA Blvd",
        "SF-Presidio", "WC 10". Street, unit and direction words are left to the usual rules.
    """
    for word in re.findall(r"\b[A-Z][a-z]+[A-Z][a-z]+\b", original):
        text = re.sub(rf"\b{word.title()}\b", word, text)
    for initials in re.findall(r"\b(?:[A-Za-z]\.){2,3}(?=[\s,]|$)", original):
        joined = initials.replace(".", "")
        text = re.sub(rf"\b{joined.title()}\b", joined.upper(), text)
    # Only parts written in mixed case count: in "201 MAIN ST, Albert Lea" the street
    # is simply in capitals, so MAIN is not kept.
    usual_words = {w.upper() for w in [*STREET_TYPES, *STREET_TYPES.values(), *UNIT_TYPES,
                                        *UNIT_TYPES.values(), *CARDINAL_DIRECTIONS, *CITY_WORDS.values()]}
    for part in original.rsplit(",", 1)[0].split(","):
        if not re.search(r"[a-z]", part):
            continue
        small_words = {"OF", "THE", "AND", "ON", "AT", "IN", "TO", "BY", "FOR"}
        for word in set(re.findall(r"\b[A-Z]{2,4}\b(?!')", part)) - usual_words - small_words:
            text = re.sub(rf"\b{word.title()}\b", word, text)
    return text


def lowercase_ordinals(text: str) -> str:
    """Lowercase ordinal indicators: 1St -> 1st, 2Nd -> 2nd, 3Rd -> 3rd, 4Th -> 4th etc."""
    return re.sub(r"(\d+)(St|Nd|Rd|Th)\b", lambda m: m.group(1) + m.group(2).lower(), text)


def fix_highway_designators(text: str) -> str:
    """Uppercase highway designators (Us -> US, Sr -> SR, "Ga Hwy 33" -> "GA Hwy 33") and shorten Highway."""
    # USPS Publication 28, Appendix F spells out Route: "RTE 95" -> "ROUTE 95"
    text = re.sub(r"\b(?:Rte|Rt|RT) (?:# ?)?(?=\d)", "Route ", text)
    # Lettered roads: "Hwy Uu" -> "Hwy UU", "Route A" stays "Route A".
    text = re.sub(
        r"\b(Hwy|Route) ([A-Za-z]{1,2})\b",
        lambda m: f"{m.group(1)} {m.group(2).upper()}" if len(set(m.group(2).upper())) == 1 else m.group(0),
        text)
    designators = ["Us", "Ih", "Fm", "Sh", "Cr", "Rr", "Sr"]
    for d in designators:
        # Match designator followed by a hyphen, number, or known highway word
        text = re.sub(rf"\b{d}(?=-|\s+\d|\s+Hwy|\s+Highway|\s+Route)", d.upper(), text)

    text = re.sub(r"\bHighway (?=\d)", "Hwy ", text)
    # Lettered county roads: "Cr Ii" -> "CR II"
    text = re.sub(r"\bCr ([A-Za-z]{1,2})\b", lambda m: f"CR {m.group(1).upper()}", text, flags=re.IGNORECASE)
    text = re.sub(r"\bCr (?=[A-Z]\d)", "CR ", text)      # "CR G56"
    # State abbreviations, only in front of a numbered highway
    text = re.sub(r"\b(Fm)(?= (?:Rd|Road) \d)|\b(Hcr|Lcr)(?= \d)", lambda m: m.group(0).upper(), text)
    text = re.sub(r"\bFM Road (?=\d)", "FM Rd ", text)
    text = re.sub(r"(?<=, )(Ne|Nw|Se|Sw)(?= [A-Z])", lambda m: m.group(1).upper(), text)
    # "Nc 268" -> "NC 268", only for the address's own state and only where a road name
    # starts, so "Mi 29" (mile 29) and "Fl 2" (floor 2) are left alone.
    own_state = re.search(r", ([A-Z]{2})(?: [\d-]+)?$", text)
    if own_state:
        state = own_state.group(1)
        text = re.sub(
            rf"(^|\d |\b[NSEW] |\bOld |& |/){state.title()}(?=[- ]\d|-Hwy\b| Tpke\b)",
            lambda m: f"{m.group(1)}{state}", text)
    return re.sub(
        r"\b([A-Z][a-z])(?= (?:Hwy|Route) \d)",
        lambda m: m.group(1).upper() if m.group(1).upper() in VALID_STATES else m.group(1),
        text,
    )


def fix_name_casing(text: str) -> str:
    """Fix names that title-casing gets wrong: Mcdonough -> McDonough, Mlk -> MLK."""
    text = re.sub(r"\bMc([a-z])", lambda m: "Mc" + m.group(1).upper(), text)
    return re.sub(r"\b(Mlk|Jfk|Fdr|Vfw)\b", lambda m: m.group(1).upper(), text)


def fix_punctuation(text: str) -> str:
    """Fix apostrophe-s casing ('S -> 's), remove apostrophes at start/end of words, and remove space after # (# 101 -> #101)."""
    text = re.sub(r"'S\b", "'s", text)
    text = re.sub(r"(?<=\s)'|^'", "", text)
    text = re.sub(r"(?<!\bO)'(?=\s)|'$", "", text)        # keep "Land O' Lakes"
    text = re.sub(r"#\s+", "#", text)
    return text

def abbreviate_street_type(word: str) -> str:
    """Abbreviate a street type if recognised, otherwise return as-is."""
    street_type = word.rstrip(".").title()
    # "Avenue Extension" arrives as one street type, so shorten each word.
    if street_type.endswith((" Extension", " Ext")):
        return " ".join(STREET_TYPES.get(part, part) for part in street_type.split())
    return STREET_TYPES.get(street_type, word.title())


def abbreviate_direction(word: str) -> str:
    """Abbreviate a cardinal direction if recognised, otherwise return as-is."""
    if not word:
        return ""
    return CARDINAL_DIRECTIONS.get(word.rstrip(".").title(), word)


def normalize_zip(zipcode: str) -> str:
    """Keep only digits; return 5-digit or ZIP+4 format."""
    digits = re.sub(r"[^\d]", "", str(zipcode))
    if len(digits) == 9:
        return f"{digits[:5]}-{digits[5:]}"
    return digits[:5]


def join_split_zip_plus4(text: str) -> str:
    """Rejoin a ZIP+4 typed with spaces ("30127 4486", "77550 - 5206") so the +4 is not lost."""
    return re.sub(r"\b(\d{5})(?:\s+-?\s*|-\s+)(\d{4})$", r"\1-\2", text)


def build_street_line(tagged: dict, label_prefix: str = "") -> str:
    """
    Rebuild the street part of an address from its usaddress tags.

    Parts are added in the order they appeared in the original, because usaddress
    keeps that order. A fixed order would have to guess where "Old" or "Ext" goes.

    label_prefix is "Second" for the second street of an intersection.
    """
    parts = []
    labels = list(tagged)
    for position, (label, value) in enumerate(tagged.items()):
        if label == "IntersectionSeparator" and not label_prefix:
            break                                        # the first street ends here
        next_label = labels[position + 1] if position + 1 < len(labels) else ""
        if label_prefix:
            if not label.startswith(label_prefix):
                continue
            label = label[len(label_prefix):]

        if label in ("AddressNumberPrefix", "AddressNumber", "AddressNumberSuffix"):
            parts.append(value)                          # "22", "A", "1/2"
        elif label in ("StreetNamePreDirectional", "StreetNamePostDirectional"):
            # A direction right before the street type is the name itself: "South St",
            # "Park West Blvd". Shortening it could point to a different street ("S St").
            is_part_of_name = next_label == f"{label_prefix}StreetNamePostType"
            if is_part_of_name and value.title() in SPELLED_OUT_DIRECTIONS:
                parts.append(value.title())
            else:
                parts.append(abbreviate_direction(value))
        elif label in ("StreetNamePreType", "StreetNamePostType"):
            parts.append(abbreviate_street_type(value))
        elif label == "StreetNamePostModifier":
            parts.append(abbreviate_street_type(value))  # "Ext"
        elif label in ("StreetNamePreModifier", "StreetName"):
            name = value.title()                         # "Old", "Main"
            # "Main Street Extension" can be tagged as name "Main Street", type "Extension".
            first_part, _, last_word = name.rpartition(" ")
            if first_part and tagged.get(f"{label_prefix}StreetNamePostType", "").title() in ("Extension", "Ext"):
                name = f"{first_part} {STREET_TYPES.get(last_word, last_word)}"
            # "Kings Square", "Seneca Trail" can be tagged as the whole name with no street type.
            elif (first_part and label == "StreetName" and last_word in NAME_ENDING_TYPES
                  and not tagged.get(f"{label_prefix}StreetNamePostType")):
                name = f"{first_part} {STREET_TYPES[last_word]}"
            parts.append(name)
        elif label == "OccupancyIdentifier" and not tagged.get("OccupancyType"):
            # With no unit type, usaddress likely misread a road number as a unit,
            # so it belongs to the street.
            parts.append(value)
        elif label == "BuildingName" and is_misread_road_number(tagged):
            parts.append(value)
    return " ".join(part for part in parts if part)


def join_split_unit_number(tagged: dict) -> dict:
    """"BLDG #6" can be tagged as building "#" plus unit "6". Put the "6" back with the "#"."""
    if tagged.get("SubaddressIdentifier") == "#" and tagged.get("OccupancyIdentifier") and not tagged.get("OccupancyType"):
        tagged = dict(tagged)
        tagged["SubaddressIdentifier"] = "#" + tagged.pop("OccupancyIdentifier")
    return tagged


def move_road_out_of_unit(tagged: dict) -> dict:
    """
    Move a numbered road back into the street when usaddress read it as a building,
    unit or mail route: "7346 RR 261" and "117 HCR 2129" have no other street name.
    """
    if tagged.get("StreetName"):
        return tagged
    for type_label, id_label in (("USPSBoxType", "USPSBoxID"), ("SubaddressType", "SubaddressIdentifier"),
                                 ("OccupancyType", "OccupancyIdentifier")):
        if tagged.get(type_label, "").upper() in NUMBERED_ROAD_PREFIXES and tagged.get(id_label):
            renamed = {type_label: "StreetNamePreType", id_label: "StreetName"}
            return {renamed.get(label, label): value for label, value in tagged.items()}
    return tagged


def is_misread_road_number(tagged: dict) -> bool:
    """True when usaddress called a county road number a building: "Co Rd 7" -> building "7"."""
    street = f"{tagged.get('StreetName', '')} {tagged.get('StreetNamePostType', '')}"
    return (
        tagged.get("BuildingName", "").isdigit()
        and re.fullmatch(r"(Co|County) (Rd|Road)", street, flags=re.IGNORECASE) is not None
    )


def abbreviate_city(city: str) -> str:
    """
    Shorten Saint, Mount and Fort in a city name, wherever they appear ("East Saint Louis").
    Another word must follow, so "Rocky Mount" does not become "Rocky Mt".
    """
    return re.sub(
        rf"\b({'|'.join(CITY_WORDS)})(?= \w)",
        lambda match: CITY_WORDS[match.group(1)],
        city.title())


def build_city_state_zip(tagged: dict) -> str:
    """Format: {city}, {state} {zip}"""
    city  = abbreviate_city(tagged.get("PlaceName", ""))
    state = tagged.get("StateName", "").strip().upper()
    zipp  = normalize_zip(tagged.get("ZipCode", ""))

    csz = ", ".join(part for part in [city, state] if part)
    return f"{csz} {zipp}".strip() if zipp else csz


def assemble_from_tags(tagged: dict) -> str:
    """
    Turn a usaddress tag dict into a normalised single-line address string.
    Format: {street line}, {building}, {unit}, {PO box}, {city}, {state} {zip}
    """
    street_line = build_street_line(tagged)

    occ_type  = tagged.get("OccupancyType", "")
    unit_type = UNIT_TYPES.get(occ_type.title(), occ_type.title())
    # Without a unit type, the identifier was already added to the street line.
    unit_id   = tagged.get("OccupancyIdentifier", "") if occ_type else ""
    unit_part = f"{unit_type} {unit_id}".strip()

    bldg_type = tagged.get("SubaddressType", "").title()
    bldg_type = UNIT_TYPES.get(bldg_type, bldg_type)
    bldg_id   = tagged.get("SubaddressIdentifier", "")
    bldg_part = f"{bldg_type} {bldg_id}".strip()

    box_type = re.sub(r"\bPo\b", "PO", tagged.get("USPSBoxType", "").title())
    box_part = f"{box_type} {tagged.get('USPSBoxID', '')}".strip()

    components = [street_line, bldg_part, unit_part, box_part, build_city_state_zip(tagged)]
    return ", ".join(part for part in components if part)


def smart_title(text: str) -> str:
    """Title-case an address string but keep 2-letter uppercase tokens (state codes) uppercased."""
    words = text.split()
    result = []
    for word in words:
        # Keep 2-letter all-alpha tokens as uppercase (state abbreviations like TX, NY)
        if len(word) == 2 and word.isalpha():
            result.append(word.upper())
        else:
            result.append(word.title())
    return " ".join(result)


def convert_leading_number_word(text: str) -> str:
    """Convert spelled-out address numbers one-ten at the start of an address to digits."""
    number_words = {
        "One": "1", "Two": "2", "Three": "3", "Four": "4", "Five": "5",
        "Six": "6", "Seven": "7", "Eight": "8", "Nine": "9", "Ten": "10",
    }
    # Only match at the very start of the string, case-insensitive
    for word, digit in number_words.items():
        text = re.sub(rf"^{word}\b", digit, text, flags=re.IGNORECASE)
    return text


def assemble_intersection(tagged: dict) -> str:
    """Reassemble an intersection address from usaddress tags."""
    corner    = tagged.get("CornerOf", "").lower().capitalize()
    separator = tagged.get("IntersectionSeparator", "&")
    street1   = build_street_line(tagged)
    street2   = build_street_line(tagged, label_prefix="Second")

    intersection = f"{corner} {street1} {separator} {street2}".strip()
    components = [intersection, build_city_state_zip(tagged)]
    return ", ".join(part for part in components if part)


# ---------------------------------------------------------------------------
# Finding the city
# ---------------------------------------------------------------------------

def city_key(city: str) -> str:
    """Reduce a city name to what matters when comparing: "Mt. Airy" and "MOUNT AIRY" match."""
    city = re.sub(r"[.']", "", city.upper())
    for full, short in CITY_WORDS.items():
        city = re.sub(rf"\b{full.upper()}\b", short.upper(), city)
    # "N Tonawanda" is North Tonawanda. Census names have no "Township" or "Borough".
    city = re.sub(r"^(N|S|E|W)\b", lambda m: {"N": "NORTH", "S": "SOUTH", "E": "EAST", "W": "WEST"}[m.group(1)], city)
    for short, full in (("HTS", "HEIGHTS"), ("JCT", "JUNCTION"), ("SPGS", "SPRINGS")):
        city = re.sub(rf"\b{short}\b", full, city)
    city = re.sub(r"\s+(TWP|TOWNSHIP|BORO|BOROUGH|PLT|PLANTATION|VILLAGE)$", "", city)
    return re.sub(r"[^A-Z]", "", city)


def load_known_cities() -> set:
    """Read known_cities.csv as (state, city key) pairs. Returns an empty set if it is missing."""
    path = Path(__file__).with_name("known_cities.csv")
    if not path.exists():
        return set()
    with open(path, newline="", encoding="utf-8-sig") as file:
        return {(row["state"].strip().upper(), city_key(row["city"])) for row in csv.DictReader(file)}


KNOWN_CITIES = load_known_cities()


def is_known_city(city: str, state: str) -> bool:
    return not re.search(r"\d", city) and (state.upper(), city_key(city)) in KNOWN_CITIES


def split_ending(raw: str):
    """Split "... CITY ST ZIP" into (text before the state, state, zip), or None if it does not fit."""
    match = re.match(r"^(.*?)[\s,]+([A-Za-z]{2})[\s,]+(\d{5}(?:-\d{4})?)$", raw)
    if not match or match.group(2).upper() not in VALID_STATES:
        return None
    return match.groups()


def city_after_comma(front: str) -> str:
    """The text after the last comma, if it looks like a city. Otherwise an empty string."""
    before, comma, city = front.rstrip(" ,").rpartition(",")
    first_word = city.strip().split(" ")[0].title()
    if not comma or not before.strip() or re.search(r"\d", city) or first_word in UNIT_TYPES or first_word == "Bldg":
        return ""
    return city.strip()


def tag_with_city(raw: str, city: str):
    """
    Parse again with the city already decided. A simple stand-in city is used for
    parsing, so words like "Mt" or "S" cannot be pulled into the street.
    Returns None if usaddress still does not separate the two cleanly.
    """
    front, state, zipcode = split_ending(raw)
    street = front.rstrip(" ,")[: -len(city)].rstrip(" ,")
    try:
        tagged, addr_type = usaddress.tag(f"{street}, Springfield, {state} {zipcode}")
    except usaddress.RepeatedLabelError:
        return None
    if tagged.get("PlaceName") != "Springfield" or addr_type not in ("Street Address", "Intersection"):
        return None
    tagged["PlaceName"] = city
    return tagged, addr_type


def correct_city(raw: str, tagged: dict, addr_type: str):
    """
    Check the city usaddress chose, and fix it when there is good evidence.
    Returns (tagged, addr_type, problem), where problem is "" if the city looks right.
    """
    ending = split_ending(raw)
    parsed_city = tagged.get("PlaceName", "")
    if not ending or not parsed_city:
        return tagged, addr_type, ""
    front, state, _ = ending

    words = front.replace(",", " ").split()
    endings = [" ".join(words[-count:]) for count in range(min(4, len(words) - 1), 0, -1)]
    known_endings = [ending for ending in endings if is_known_city(ending, state)]   # longest first
    # In "350 MAIN ST FORT LEE" the St belongs to the street, so a city starting with St
    # only counts when the word before it already ends the street ("Sea Island Pkwy St Helena").
    unclear_saint = [ending for ending in known_endings if saint_could_be_street(ending, words)]

    # 1. A comma in the source shows where the city starts.
    comma_city = city_after_comma(front)
    if comma_city:
        parsed_parts = [city_key(part) for part in parsed_city.split(",")]
        if parsed_parts == [city_key(comma_city)]:
            return tagged, addr_type, ""
        if parsed_parts[-1] == city_key(comma_city):
            repeated = parsed_parts.count(parsed_parts[-1]) > 1
            return tagged, addr_type, "city repeated" if repeated else "extra text before the city"
        # "MUNICIPAL BLDG MILFORD" ends in a known city but is not one itself.
        has_building = re.search(r"\b(bldg|building|room|annex)\b", comma_city, re.IGNORECASE)
        if (known_endings or has_building) and not is_known_city(comma_city, state):
            return tagged, addr_type, "extra text before the city"
        corrected = tag_with_city(raw, comma_city)
        if corrected:
            return (*corrected, "")
        return tagged, addr_type, "city may be split in the wrong place"

    # 2. With no comma, compare the last words against the list of known cities.
    if not KNOWN_CITIES:
        return tagged, addr_type, ""
    known_endings = [ending for ending in known_endings if ending not in unclear_saint]
    if known_endings and city_key(known_endings[0]) == city_key(parsed_city):
        return tagged, addr_type, ""
    if unclear_saint and city_key(unclear_saint[0]) == city_key(parsed_city):
        return tagged, addr_type, ""
    longest = known_endings[0] if known_endings else ""
    # "132 CRARY AVE MT VERNON": Vernon is a real city too, but Mt cannot belong to a
    # street that already ended with "Ave", so Mt Vernon is the city.
    if longest and len(words) > len(longest.split()) + 1:
        word_before = words[-len(longest.split()) - 1].strip(".").title()
        street_ended = word_before in STREET_TYPES or word_before in STREET_TYPES.values() or word_before[:1].isdigit()
        if street_ended and longest.split()[0].title() in CITY_FIRST_WORDS and front.endswith(longest):
            corrected = tag_with_city(raw, longest)
            if corrected:
                return (*corrected, "")
    if longest and (is_known_city(parsed_city, state) or len(city_key(longest)) < len(city_key(parsed_city))):
        # "FM 156 SOUTH HASLET": South could belong to the road or the city.
        return tagged, addr_type, f"city unclear: {parsed_city.title()} or {longest.title()}"
    if not longest and unclear_saint:
        return tagged, addr_type, f"city unclear: {parsed_city.title()} or {unclear_saint[0].title()}"
    if not longest:
        return tagged, addr_type, describe_unknown_city(tagged, parsed_city)

    corrected = tag_with_city(raw, longest) if front.endswith(longest) else None
    if not corrected:
        return tagged, addr_type, "city may be split in the wrong place"
    # "BROADWAY WEST CAPE MAY" could be West Cape May, or Broadway West in Cape May.
    starts_with_direction = longest.split()[0].title() in CARDINAL_DIRECTIONS
    word_before = words[-len(longest.split()) - 1].strip(".").title()
    if starts_with_direction and len(known_endings) > 1:
        return (*corrected, f"city unclear: {longest.title()} or {known_endings[1].title()}")
    if word_before in CARDINAL_DIRECTIONS:
        return (*corrected, f"city unclear: {longest.title()} or {word_before} {longest.title()}")
    return (*corrected, "")


def saint_could_be_street(city: str, words: list) -> bool:
    """True if the "St" starting this city could instead be the "Street" ending the street name."""
    city_words = city.split()
    if city_words[0].strip(".").upper() != "ST":
        return False
    word_before = words[-len(city_words) - 1].strip(".").title()
    ends_street = word_before in STREET_TYPES or word_before in STREET_TYPES.values()
    return not (ends_street or word_before in CARDINAL_DIRECTIONS or word_before.isdigit())


def describe_unknown_city(tagged: dict, parsed_city: str) -> str:
    """Say what looks wrong about a city that had no comma before it and is not in the list."""
    if parsed_city.split()[0].title() in CARDINAL_DIRECTIONS:
        return "city unclear: the direction could belong to the street"
    street_words = build_street_line(tagged).split()
    if len(street_words) > 2 and street_words[-1].title() in CITY_FIRST_WORDS:
        return "city may be split in the wrong place"
    # Small towns are often missing from the list. That is fine when the street clearly ends
    # ("Main St", "FM 541 S", "CR 171"), but not for "18236 HWY 28 UNION CHURCH".
    last_word = street_words[-1] if street_words else ""
    street_clearly_ends = (
        last_word in STREET_TYPES.values()
        or last_word in CARDINAL_DIRECTIONS.values()
        or re.search(r"\d", last_word)
        or tagged.get("OccupancyIdentifier")
    )
    return "" if street_clearly_ends else f"city not in known_cities.csv: {parsed_city.title()}"


# ---------------------------------------------------------------------------
# Review checks
# ---------------------------------------------------------------------------

def comparable_words(text: str) -> Counter:
    """
    Count the words in an address with every abbreviation applied, so that
    "Street" and "St" count as the same word when comparing before and after.
    """
    text = remove_periods(re.sub(r"['’]", "", text.upper()))
    text = re.sub(r"\b(\d{5})-?(\d{4})$", r"\1 \2", text)   # ZIP+4 with or without the hyphen

    abbreviations = {**STREET_TYPES, **CARDINAL_DIRECTIONS, **UNIT_TYPES, **CITY_WORDS}
    single_words = {}
    for full, short in abbreviations.items():
        if " " in full:
            text = re.sub(rf"\b{full.upper()}\b", short.upper(), text)
        else:
            single_words[full.upper()] = short.upper()

    # A slash or decimal point inside a word is kept so "1/2" and "112.3" stay one word.
    words = re.findall(r"\w+(?:[/.]\w+)*", text)
    return Counter(single_words.get(word, word) for word in words)


def is_city_repeated(normalized: str) -> bool:
    parts = [part.upper() for part in normalized.split(", ")]
    return len(parts) > 3 and parts[-2] in parts[1:-2]


def zip_matches_state(zipcode: str, state: str) -> bool:
    prefix = int(zipcode[:3])
    for part in ZIP_PREFIXES[state].split():
        low, _, high = part.partition("-")
        if int(low) <= prefix <= int(high or low):
            return True
    return False


def find_missing_words(original: str, normalized: str) -> list[str]:
    """Words or numbers in the original that did not make it into the result."""
    missing = comparable_words(original) - comparable_words(normalized)
    return list(missing.elements())


def find_problems(original: str, normalized: str, tagged: dict) -> list[str]:
    """Return the reasons a parsed address needs review. An empty list means it looks fine."""
    problems = []

    missing = find_missing_words(original, normalized)
    if missing:
        problems.append("missing from result: " + " ".join(missing))

    city  = tagged.get("PlaceName", "").strip()
    state = tagged.get("StateName", "").strip().upper()
    if not city:
        problems.append("no city")
    if not state:
        problems.append("no state")
    elif state not in VALID_STATES:
        problems.append(f"state not recognized: {state}")
    elif city.upper().split()[-1:] == [state]:
        problems.append("state repeated in city")

    # Check the ZIP as typed, because normalize_zip would hide an extra digit.
    zip_as_typed = tagged.get("ZipCode", "").strip()
    if not zip_as_typed:
        problems.append("no ZIP")
    elif not re.fullmatch(r"\d{5}(-?\d{4})?", zip_as_typed):
        problems.append(f"invalid ZIP: {zip_as_typed}")
    elif zip_as_typed.startswith("00000"):
        problems.append("placeholder ZIP: 00000")
    elif state in ZIP_PREFIXES and not zip_matches_state(zip_as_typed, state):
        problems.append(f"ZIP {zip_as_typed} is not in {state}")

    # A few real towns are named Circle or Center, so known cities are skipped.
    is_street_word = city.title() in STREET_TYPES or city.title() in STREET_TYPES.values()
    if is_street_word and not is_known_city(city, state):
        problems.append("city is missing or is a street word")
    if re.search(r"\d{3}[-. )]+\d{3}-\d{4}", original):
        problems.append("contains a phone number")
    if re.match(r"(\d+) \1 ", original):
        problems.append("house number appears twice")
    if "IntersectionSeparator" not in tagged and not re.search(r"[A-Za-z]{2}|\b[A-Za-z]\b|\b[A-Z]\d", build_street_line(tagged)):
        problems.append("no street name")

    # "D 06 RISE CHURCH: 704 JOLIET ST": text before a colon is usually a place name or code.
    if ":" in original:
        problems.append("text before a colon may be a place name")
    # "2121 Calaveras Ave Ste" or "Apt BLDG B": a unit word with nothing after it.
    if re.search(r", (Ste|Apt|Rm|Unit|Bldg|Fl)(?=,| (?:Fl|Bldg|Ste|Apt)\b)", normalized):
        problems.append("unit has no number")
    # "70 Miller County 289" is a county road; usaddress splits it as a box.
    if tagged.get("USPSBoxType", "").title() == "County":
        problems.append("county road name may be split")

    # "200 South St Morristown" can parse as street "200 S", city "St Morristown".
    if re.fullmatch(r"\S+ (N|S|E|W|NE|NW|SE|SW)", build_street_line(tagged)):
        problems.append("street name may be in the city")

    # "8 Mile South Of ..." is directions. "8 Mile Rd" is a real street, so a direction is required.
    if re.match(r"[\d/ ]+ miles? (N|S|E|W|NE|NW|SE|SW|north|south|east|west)", original, re.IGNORECASE):
        problems.append("directions, not a street address")

    return problems


def tag_address(raw: str):
    """
    Run usaddress, turning a leading number word into a digit ("One Main St" -> "1 Main St").
    The word is kept if that leaves no street, as with the town of "Three Oaks, MI".
    """
    converted = convert_leading_number_word(raw)
    tagged, addr_type = usaddress.tag(converted)
    if converted != raw and not tagged.get("StreetName"):
        return (raw, *usaddress.tag(raw))
    return converted, tagged, addr_type


def clean_up_text(text: str, original: str, source: str = "") -> str:
    """
    Final road name, casing and punctuation fixes applied to every result.
    source is the address before periods were removed, used to keep initials ("A.D.").
    """
    text = abbreviate_county_road(text, original)
    # Floors outside the unit field, such as "(Floor 2)", still need shortening.
    text = re.sub(r"\bFloor (?=\d)", "Fl ", text)
    text = re.sub(r"\bBuilding (?=#?\d|[A-Z]\b)", "Bldg ", text)
    text = fix_name_casing(fix_punctuation(fix_highway_designators(lowercase_ordinals(text))))
    return restore_inner_capitals(text, source or original)


def is_road_name(text: str) -> bool:
    """True for a second road name such as "Hwy 62", "Route 20" or "North Lawrence Rd"."""
    numbered = r"(?:US |State |County |SR |CR |FM )?(?:Hwy|Highway|Route|Rte|Rt|Road|Rd|SR|CR)[ #-]*\d+[A-Za-z]?"
    named = r"(?:[A-Za-z]+ ){1,3}(?:Rd|Road|St|Street|Ave|Avenue|Dr|Drive|Ln|Lane|Blvd|Pike|Pkwy|Hwy|Highway|Tpke)"
    has_note_word = re.search(r"\b(off|enter|entrance|entr|end|of|rear|side|near|behind|across)\b", text, re.IGNORECASE)
    return not has_note_word and bool(re.fullmatch(numbered, text, re.IGNORECASE) or re.fullmatch(named, text, re.IGNORECASE))


def normalize_address(raw: str) -> tuple[str, str, str]:
    """
    Normalize a single address string.
    Returns (normalized_address, status, notes) where status is 'ok', 'review', or
    'empty', and notes explains why a row needs review.
    """
    raw = clean_whitespace(raw)
    source = raw
    raw = remove_periods(raw)
    raw = fix_spacing_before_parsing(raw)
    raw = join_split_zip_plus4(raw)
    raw = spell_out_road_names(raw)
    raw = put_floor_number_last(raw)
    raw = re.sub(r"\s+@\s+", " & ", raw)                  # "CR 220 @ FM 354"
    if not raw:
        return ("", "empty", "")

    try:
        raw, tagged, addr_type = tag_address(raw)
    except usaddress.RepeatedLabelError:
        tagged, addr_type = {}, "could not be parsed"

    # "17823 Marshall St (Hwy 62), Garfield": a second name for the road in brackets can
    # stop usaddress. Parse without it, then put it back right after the street.
    # Notes such as "(Enter on 21st St)" are not road names, so those rows are flagged.
    alias = re.search(r" (\([^()]*\))(?=,)", raw)
    if addr_type not in ("Street Address", "Intersection") and alias:
        result = normalize_address(raw.replace(alias.group(0), "", 1))
        if result[1] != "empty" and ", " in result[0]:
            street, rest = result[0].split(", ", 1)
            bracket_text = clean_up_text(f"({alias.group(1)[1:-1].title()})", raw, source)
            notes = [result[2]] if result[2] else []
            if not is_road_name(alias.group(1)[1:-1]):
                notes.append("text in brackets may be a note, not part of the address")
            return (f"{street} {bracket_text}, {rest}", "review" if notes else result[1], "; ".join(notes))
    if addr_type == "could not be parsed":
        return (clean_up_text(smart_title(raw), raw, source), "review", "could not be parsed")
    tagged = join_split_unit_number(tagged)

    city_problem = ""
    if addr_type in ("Street Address", "Intersection"):
        tagged, addr_type, city_problem = correct_city(raw, tagged, addr_type)
        tagged = move_road_out_of_unit(tagged)

    if addr_type == "Intersection":
        normalized = clean_up_text(assemble_intersection(tagged), raw, source)
    elif addr_type == "Street Address":
        normalized = clean_up_text(assemble_from_tags(tagged), raw, source)
    else:
        return (clean_up_text(smart_title(raw), raw, source), "review", f"not a street address ({addr_type})")

    problems = find_problems(raw, normalized, tagged)
    if city_problem:
        problems.append(city_problem)
    # "406 Douglas, Ashland, Ashland, MO": the first Ashland was read as a place name.
    elif is_city_repeated(normalized):
        problems.append("city repeated")
    return (normalized, "review" if problems else "ok", "; ".join(problems))


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def run(input_path: str, address_column: str, output_path: str) -> None:
    print(f"Reading '{input_path}' …")
    df = pd.read_csv(input_path, dtype=str).fillna("")

    if address_column not in df.columns:
        available = ", ".join(df.columns.tolist())
        raise ValueError(
            f"Column '{address_column}' not found. Available columns: {available}"
        )

    if not KNOWN_CITIES:
        print("Warning: known_cities.csv was not found next to this script, so cities "
              "without a comma in front of them will not be checked.")

    print(f"Normalizing {len(df):,} addresses in column '{address_column}' …")
    results = df[address_column].apply(normalize_address)

    df["Normalized_Address"] = results.apply(lambda x: x[0])
    df["Normalization_Status"] = results.apply(lambda x: x[1])
    df["Normalization_Notes"] = results.apply(lambda x: x[2])

    ok_count     = (df["Normalization_Status"] == "ok").sum()
    review_count = (df["Normalization_Status"] == "review").sum()
    empty_count  = (df["Normalization_Status"] == "empty").sum()

    df.to_csv(output_path, index=False)
    print(f"\nDone! Results saved to '{output_path}'")
    print(f"  ✅  Normalized OK : {ok_count:,}")
    print(f"  ⚠️   Needs review  : {review_count:,}  (reasons are in the Normalization_Notes column)")
    print(f"  ⬜  Empty          : {empty_count:,}")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Normalize US addresses in a CSV file.")
    parser.add_argument("--input",   required=True,  help="Path to input CSV")
    parser.add_argument("--column",  required=True,  help="Name of the address column")
    parser.add_argument("--output",  required=True,  help="Path for the output CSV")
    args = parser.parse_args()

    run(args.input, args.column, args.output)
