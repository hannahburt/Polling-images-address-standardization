# Address Normalization Script

A Python script that standardizes US polling place addresses in bulk. It's built for CSV files exported from Google Sheets, and its output is ready to re-import.

This is polling location data, so a wrong change could send voters to the wrong place. When the script can't be sure, it leaves the text alone and marks the row `review` instead of guessing, and the `Normalization_Notes` column says why.

*Last updated: December 18, 2026*

---

## Requirements

- Python 3.9 or higher
- The following libraries:

```bash
pip3 install pandas usaddress
```

- **`known_cities.csv` in the same folder as the script.** This file lists real place names by state, with two columns: `state` and `city`. The script uses it to find the city when there's no comma before it, as in `115 DAVIS EL PASO TX 79907`. Without it, the script still runs, but it prints a warning and skips that check.

### About `known_cities.csv`

- It has 48,953 names: the 2024 US Census Gazetteer places and county subdivisions (cities, towns, villages and townships), plus about 1,650 postal town names found in past polling files (for example Hopewell Jct and Pacific Palisades).
- **Adding a city:** if a real city is flagged `city not in known_cities.csv`, add a row for it, such as `TX,Horizon`. Capitals, periods and spelled-out words don't matter: `Mt Vernon`, `Mount Vernon` and `MT. VERNON` all match, and so do `N Tonawanda` and `North Tonawanda`.

---

## Usage

```bash
python3 normalize_addresses.py --input addresses.csv --column "polling_place_address_raw" --output normalized.csv
```

### Arguments

| Argument | Description |
|---|---|
| `--input` | Path to your input CSV file |
| `--column` | Name of the column containing addresses |
| `--output` | Path for the output CSV file |

---

## How to Use with Google Sheets

1. In Google Sheets, go to **File → Download → Comma Separated Values (.csv)**
2. Put the script, `known_cities.csv` and your CSV in the same folder (for example Downloads)
3. Open Terminal and go to that folder:
   ```bash
   cd ~/Downloads
   ```
4. Run the script:
   ```bash
   python3 normalize_addresses.py --input addresses.csv --column "polling_place_address_raw" --output normalized.csv
   ```
5. Re-import the output into Google Sheets with **File → Import → Upload**
6. Filter `Normalization_Status` to `review` and check those rows. `Normalization_Notes` says what to look at.

---

## What the Script Does

### 1. Cleans the text
- Trims spaces and collapses double spaces
- Turns web codes back into characters (`&amp;` → `&`, `&#39;` → `'`) and removes double quotes
- Removes periods (`N.W.` → `NW`, `E.Clark` → `E Clark`). Decimals such as `Mile Marker 112.3` and road names such as `P.5 Road` keep theirs.
- Turns a spelled-out house number from one to ten into a digit (`One Main St` → `1 Main St`). A town name such as Three Oaks is left alone.
- Joins a ZIP+4 that was split by a space
- Separates a state typed against its ZIP: `Bakersfield, CA93306` → `Bakersfield, CA 93306`. Only a real state code at the very end is split, so `XX12180` is still flagged.

### 2. Prepares the text for the parser
- Joins or separates text the parser misreads: `U S Hwy` → `US Hwy`, `P O Box` → `PO Box`, `US-14 / 34` → `US-14/34`, `NH-Rt 175` → `NH Route 175`, and `Main St-Weirton` → `Main St - Weirton`
- Spells out unclear road abbreviations so they parse correctly: `St Rt 95` → `State Route 95`, `St Rd`, `St Hwy`, `Co Rd`, `Co Rte` and `Co Hwy` (in Colorado, `CO Hwy` is left alone because it's a state highway). `St` counts as State only after the house number or a direction, so `Main St Hwy 12` stays Street.
- Moves a floor number after the word: `2nd Floor` → `Floor 2`
- Treats `@` between streets as `&`

### 3. Parses the address and checks the city
- Splits the address into house number, street, unit, city, state and ZIP with the `usaddress` library
- **When there's a comma before the city**, the comma decides where the city starts (`1101 5th Avenue, S Sioux City` → city `S Sioux City`)
- **When there's no comma**, the last words are compared with `known_cities.csv`:
  - `115 DAVIS EL PASO TX` → `115 Davis, El Paso`
  - `132 CRARY AVE MT VERNON NY` → `132 Crary Ave, Mt Vernon`, because Mt can't belong to a street that already ended with Ave
  - If the words could go either way, the row is flagged instead (see Review Reasons)
- A road misread as a unit or mail route is moved back into the street (`7346 RR 261`, `117 HCR 2129`)
- A second road name in brackets is kept after the street (`17823 Marshall St (Hwy 62)`)

### 4. Rebuilds one line
Format: `{street}, {building}, {unit}, {PO box}, {city}, {state} {ZIP}`. Street words keep the order they had in the source.

### 5. Applies the house style

**Street types and directions**
- Street types are abbreviated, including common misspellings: `Street → St`, `Avenue/Av → Ave`, `Boulevard/Blv/Bvd → Blvd`, `Parkway/Pky/Pwky → Pkwy`, `Turnpike/Tpk/Trnpk → Tpke`, `Terrace/Terr → Ter`, `Loop/Lp → Loop`, `Center → Ctr`, `Crescent → Cres`, `Square → Sq`, `Trail → Trl`, `Extension → Ext`, `Expressway → Expy`, `Plaza → Plz`, `Cove → Cv`, `Streets → Sts`, `Str → St`
- Directions are abbreviated (`North → N`, `Southeast → SE`). A direction that is the street's own name stays spelled out: `South St`, not `S St`.

**Roads and highways**
- `County Road`, `Co Rd` and `County Rd` → `CR` (`CR 519`, `CR B2`)
- `Route`, `Rte`, `Rt` and `Rt #98` → `Route` (spelled out, following USPS Publication 28, Appendix F)
- A state name stays in front of a route: `NH Route 118`
- `State Route` is spelled out. A bare `SR` in the source is left alone, because it can mean State Road or State Route.
- `Highway` → `Hwy` before a number. `Township Road` → `Twp Rd`.
- Road capitals: `US`, `IH`, `FM`, `SH`, `SR`, `CR`, `RR`, `HCR` and `LCR`. A state code before a road number uses the address's own state, so `Nc 268` → `NC 268`, while a floor (`Fl 2`) or mile marker (`Mi 29`) is left alone. Lettered highways: `Hwy Uu` → `Hwy UU`.

**Units**
- `Suite → Ste`, `Room → Rm`, `Building → Bldg`
- Floors are written `Fl` plus the number: `2nd Floor`, `Second Floor` and `Floor 2` all become `Fl 2`
- `Bldg #6` stays together, and `# 101` → `#101`

**City names**
- `Saint`, `Mount` and `Fort` → `St`, `Mt`, `Ft` (`Mount Airy` → `Mt Airy`). Street names and cities that end in one of these words, such as Rocky Mount, keep the full word.

**Capitals**
- Street names and cities are title-cased, and the state is in capitals
- Capitals are kept where the source used them on purpose:
  - names such as `McDonough`, `MacVicar`, `DeKalb`, `MLK`, `JFK`
  - initials: `A.D. Lewis Ave` → `AD Lewis Ave`
  - short capital words in a source otherwise written in mixed case: `USAA Blvd`, `SF-Presidio`, `WC 10`
- Ordinals are lowercase (`1st`, `23rd`), and so is the `s` after an apostrophe (`McDonald's`). `Land O' Lakes` keeps its apostrophe.

### 6. Flags rows for review
See the next section.

### 7. Writes the output CSV
Your original columns stay as they are, and three new columns are added (see Output).

---

## Review Reasons

A row is marked `review` when any of these apply. Several reasons can appear together, separated by semicolons.

| Note | What it means | Example |
|---|---|---|
| `could not be parsed` | usaddress couldn't split the address | `12 Ranch to Market Road 620` |
| `not a street address (...)` | No house number, a PO Box only, or two streets with no number | `US Route 4, Enfield, NH` |
| `missing from result: ...` | A word or number from the source isn't in the result | `RIVER VALLEY MIDDLE SCHOOL: 2220 VETERANS PKWY` |
| `city unclear: A or B` | The city could start in more than one place | `1200 FM 156 SOUTH HASLET` (South Haslet or Haslet) |
| `city may be split in the wrong place` | The street ends in a word that usually starts a city name | `4180 HWY 41 MT HOME TX` |
| `city not in known_cities.csv: ...` | No comma, the city isn't in the list, and nothing marks where the street ends | `18236 HWY 28 UNION CHURCH MS` |
| `city repeated` | The city appears twice | `603 State St, Manton, Manton, MI` |
| `extra text before the city` | Text between the street and the city, such as a room or building name | `450 San Rafael Ave (Lower Level), Belvedere` |
| `city is missing or is a street word` | The "city" is a street word and isn't a known town | `2200 ROOSEVELT ST TX 78521` |
| `street name may be in the city` | The street is only a number and a direction | `4TH, WEST HAZLETON, PA 18202` |
| `state repeated in city` | The state was typed into the city | `San Antonio TX, TX` |
| `no city` / `no state` / `no ZIP` | That part is missing | |
| `state not recognized` | The state isn't a two-letter code | `Troy, New York 12180` |
| `invalid ZIP` | The ZIP isn't 5 or 9 digits | `NH 0360` |
| `placeholder ZIP: 00000` | The ZIP is all zeros | `HOPEWELL TX 00000` |
| `ZIP ... is not in ...` | The ZIP belongs to a different state | `Orange Park, FL 30273` |
| `contains a phone number` | A phone number is in the address | `7025 MADISON AVE, 219-448-8623` |
| `house number appears twice` | The house number was typed twice | `3901 3901 SHOAL CREEK BLVD` |
| `no street name` | There's a house number but no street | `37 TAYLORSVILLE MS 39168` |
| `text before a colon may be a place name` | A place name or precinct code comes before the address | `D 06 RISE CHURCH: 704 JOLIET ST` |
| `unit has no number` | A unit word has nothing after it | `2121 Calaveras Ave Ste` |
| `county road name may be split` | A county road was read as a box number | `70 Miller County 289` |
| `text in brackets may be a note, not part of the address` | The brackets hold directions, not a road name | `23 Harding Pl (Enter on 21st St)` |
| `directions, not a street address` | The address gives directions | `8 Miles South of ...` |

---

## Output

The output CSV contains all your original columns plus three new ones:

| Column | Description |
|---|---|
| `Normalized_Address` | The cleaned and standardized address |
| `Normalization_Status` | `ok` (parsed successfully), `review` (needs a manual check) or `empty` (no address found) |
| `Normalization_Notes` | Why a `review` row was flagged. Blank for `ok` rows. |

---

## Examples

Every example below was run through the script on December 18, 2026.

| Input | Output | Status |
|---|---|---|
| `123 NORTH MAIN STREET, AUSTIN, TX 78701` | `123 N Main St, Austin, TX 78701` | ok |
| `456 2ND AVENUE APT # 4B, AUSTIN, TX 78701` | `456 2nd Ave, Apt #4B, Austin, TX 78701` | ok |
| `One University Way, Boston MA 02115` | `1 University Way, Boston, MA 02115` | ok |
| `6322 US HWY 87 E, SAN ANTONIO TX 78222` | `6322 US Hwy 87 E, San Antonio, TX 78222` | ok |
| `404 COUNTY ROAD 519, AUSTIN TX 78701` | `404 CR 519, Austin, TX 78701` | ok |
| `50 STATE ROUTE 305, BATTLE MOUNTAIN NV 89820` | `50 State Route 305, Battle Mountain, NV 89820` | ok |
| `12 ST RT 95, MT GILEAD, OH 43338` | `12 State Route 95, Mt Gilead, OH 43338` | ok |
| `12 SR 95, MT GILEAD, OH 43338` | `12 SR 95, Mt Gilead, OH 43338` | ok |
| `118 NH RTE 118, CANAAN, NH 03741` | `118 NH Route 118, Canaan, NH 03741` | ok |
| `1524 NC 268, ELKIN, NC 28621` | `1524 NC 268, Elkin, NC 28621` | ok |
| `7600 FM RD 1189 DENNIS TX 76439` | `7600 FM Rd 1189, Dennis, TX 76439` | ok |
| `25 TWP RD 1082, WATERLOO, OH 45688` | `25 Twp Rd 1082, Waterloo, OH 45688` | ok |
| `123 MAIN ST BUILDING 4, AUSTIN TX 78701` | `123 Main St, Bldg 4, Austin, TX 78701` | ok |
| `100 Main St, 2nd Floor, Troy, NY 12180` | `100 Main St, Fl 2, Troy, NY 12180` | ok |
| `161 MARINE DR BLDG #6, BUFFALO, NY 14202` | `161 Marine Dr, Bldg #6, Buffalo, NY 14202` | ok |
| `100 MAIN ST, MOUNT AIRY, NC 27030` | `100 Main St, Mt Airy, NC 27030` | ok |
| `115 DAVIS EL PASO TX 79907` | `115 Davis, El Paso, TX 79907` | ok |
| `132 CRARY AVE MT VERNON NY 10550` | `132 Crary Ave, Mt Vernon, NY 10550` | ok |
| `196 NORTH ST RT 2, NEW MARTINSVILLE, WV 26155` | `196 N State Route 2, New Martinsville, WV 26155` | ok |
| `12270 U S Hwy 63, Rison, AR 71665` | `12270 US Hwy 63, Rison, AR 71665` | ok |
| `2049 Pat Thomas Pky., Quincy, FL 32351` | `2049 Pat Thomas Pkwy, Quincy, FL 32351` | ok |
| `1 Kings Square West, Warren, AR 71671` | `1 Kings Sq W, Warren, AR 71671` | ok |
| `1012 N HWY UU, Columbia, MO 65201` | `1012 N Hwy UU, Columbia, MO 65201` | ok |
| `5111 USAA Blvd., San Antonio, TX 78240` | `5111 USAA Blvd, San Antonio, TX 78240` | ok |
| `3033 SW MacVicar, Topeka, KS 66611` | `3033 SW MacVicar, Topeka, KS 66611` | ok |
| `3032 Collier Pkwy, Land O' Lakes, FL 34639` | `3032 Collier Pkwy, Land O' Lakes, FL 34639` | ok |
| `2009 " 7TH AVE", CHARLESTON, WV 25312` | `2009 7th Ave, Charleston, WV 25312` | ok |
| `17823 Marshall St (Hwy 62), Garfield, AR 72732` | `17823 Marshall St (Hwy 62), Garfield, AR 72732` | ok |
| `Corner of Euclid & Hwy 95, Goldfield, NV 89013` | `Corner of Euclid & Hwy 95, Goldfield, NV 89013` | ok |
| `100 MCDONALD'S DR, AUSTIN TX 78750` | `100 McDonald's Dr, Austin, TX 78750` | ok |
| `1200 FM 156 SOUTH HASLET TX 76052` | `1200 FM 156, South Haslet, TX 76052` | review: city unclear |
| `603 STATE ST, MANTON, MANTON MI 49663` | `603 State St, Manton, Manton, MI 49663` | review: city repeated |
| `993 FM 2820 HOPEWELL TX 00000` | `993 FM 2820, Hopewell, TX 00000` | review: placeholder ZIP |
| `3901 3901 SHOAL CREEK BLVD AUSTIN TX 78756` | `3901 Shoal Creek Blvd, 3901, Austin, TX 78756` | review: house number appears twice |
| `D 06 RISE CHURCH: 704 JOLIET ST, DYER, IN 46311` | `D 06 Rise Church: 704 Joliet St, Dyer, IN 46311` | review: text before a colon |
| `1277 Park Dr. Bakersfield, CA93306` | `1277 Park Dr, Bakersfield, CA 93306` | ok |
| `2121 Calaveras Ave Ste, Davis, CA 95616` | `2121 Calaveras Ave, Ste, Davis, CA 95616` | review: unit has no number |
| `THREE OAKS MI 49128` | `Three Oaks MI 49128` | review: not a street address |

---

## Limitations

- Designed for **US addresses only**
- Spelled-out house numbers **eleven and above** aren't converted to digits
- Doesn't check whether an address exists. For that, use a geocoding service such as Google Maps or Smarty.
- **City splits without a comma** depend on `known_cities.csv`. Missing small towns are flagged rather than guessed, and the rows that are still wrong come from a direction between the street and the city, as in `HELDERBERG TRAIL EAST BERNE`. In a test of 10,040 addresses with their commas removed, 6 rows were marked `ok` with the wrong city.
- **Still flagged though valid:** a few addresses usaddress can't read are still flagged, such as `5 Tudor City Place`, `55 MC 3055` and `3502 N White River Pkwy West Dr`
- **Not checked by this script:** files that were normalized before December 17, 2026 may still contain city split errors (for example `Pkwy Mt, Pleasant`). About 60 were found in past files.

---

## Change Log

### December 18, 2026
- **City list:** `known_cities.csv` was rebuilt from the 2024 US Census Gazetteer (places and county subdivisions), plus postal town names from past polling files. The earlier list missed large cities such as San Francisco, Buffalo and Chicago.
- **City matching:** `N`/`S`/`E`/`W` now match North/South/East/West, and `Twp`, `Hts` and `Jct` match their full forms.
- **City splits:** a city starting with Mt, Port, El, Ft and similar words is now taken whole when the street clearly ended before it (`132 Crary Ave Mt Vernon`).
- **New cleanups:** a state stuck to its ZIP (`CA93306` → `CA 93306`), web codes, double quotes, `U S Hwy`, `P O Box`, `US-14 / 34`, `NH-Rt 175`, `Rt #98`, `Bldg #6`, `North St Rt 2` → `N State Route 2`
- **New street types:** `Tpk`, `Trnpk`, `Pwky`, `Pkw`, `Str` and `Crescent`. Square, Trail and similar words are now shortened when usaddress leaves them inside the street name.
- **Capitals:** kept for initials, lettered highways and short capital words in mixed-case sources
- **Brackets:** a second road name in brackets no longer stops parsing
- **New flags:** text before a colon, a unit with no number, a county road split in two, bracket notes, and a city stuck to the street with a dash (now shown as a repeated city)

### December 17, 2026
- **New column:** `Normalization_Notes` explains every `review` row.
- **Lost words:** rows are flagged when a word or number from the source would be lost.
- **City splits:** the city is now taken from the comma when there is one, or checked against `known_cities.csv` when there isn't.
- **New flags:** repeated city, placeholder ZIP, ZIP not in the state, phone number, house number typed twice, no street name, and unclear direction or city
- **Roads:** County Road → `CR`. Route and State Route are now spelled out instead of `Rte`/`SR` (following USPS Publication 28), and a bare `SR` is left alone. State road capitals (`NC 268`) and Texas roads (`FM Rd`, `HCR`, `LCR`) are fixed.
- **Units and cities:** floors are written `Fl 2`, Building → `Bldg`, and Saint, Mount and Fort in city names → St, Mt, Ft.
- **Other formatting:** more street types (Pky, Blv, Bvd, Lp, Ctr, Streets, Av, Terr, Expressway, Turnpike, Plaza, Cove), capitals kept inside names (MacVicar, DeKalb), and the apostrophe in `Land O' Lakes`
- **Parsing fixes:** decimals and `P.5 Road` keep their periods, `@` between streets is kept, and a town name such as Three Oaks is no longer turned into a number.
- **Backup:** the version from before these changes is saved as `normalize_addresses_backup_2026-12-17.py`.
