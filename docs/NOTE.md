# P&ID Lists: one-page note

## How it works
1. **Geometry finds the symbols.** The app looks for circles, squares and diamonds in the PDF's own vector paths, or in the pixels of a scan. A row's position therefore does not depend on a model's guess.
2. **Separate readings.** Local OCR, Claude on numbered crops, and Claude on overlapping tiles each read the tags. Tiles also list valves, lines, equipment, nozzles and off-page arrows; valve types and line numbers are then read again from close-ups.
3. **They vote.** Bubble text from OCR is withheld from Claude, so agreement means something. Agreement gives *Agree*; conflict gives *Check* or *Doubtful*. Only disputed tags are read again, alone and larger, without showing Claude the earlier answers.
4. **Rules do the rest.** ISA-5.1 letters become words by lookup. The outline says where the function lives: circle = field, circle in square = control system, diamond in square = safety logic. Drawing checks are fixed rules, so each can be explained.
5. **An engineer decides.** Every row can be accepted, corrected or rejected beside the drawing. The export keeps what was read before each edit.

## What had to be learned, and where
- **Tag letters and bubble outlines:** the ISA-5.1 convention, and the symbol legend in PIP PIC001 (its public sample sheets).
- **Relief valves:** isolation valves should be locked open (LO). A locked-closed one (LC) is acceptable only on a spare.
- **Repeated interlock diamonds** are references to one interlock, not duplicate devices.
- **This drawing's own habits**, by reading it closely: a signal line drawn through a field bubble looks like the control-room bar.

## Measured on the supplied sheet
A fresh read with an empty cache, against an answer key read by eye: 87 seconds, $0.63.

| | Correct |
|---|---|
| Instrument bubbles located / outline meaning | 65 of 65 / 65 of 65 |
| Instrument tags | 64 of 65 (local OCR alone: 50) |
| Valves: found, with type | 80 of 80 |
| Line numbers | 16 of 17 |
| Nozzles | 23 of 23 |
| Line start and end points | 33 of 34 (30 to 33 across reads) |

The wrong tag and wrong line number are partly covered by other linework on the drawing; both were marked *Doubtful*. **These numbers are optimistic:** prompts and rules were improved while looking at this sheet, and one reader made the key.

**Unseen sheet** (a public synthetic scan, no key, rows checked by eye): all 11 round bubbles, 37 valve tags and 8 line numbers read correctly. At least one valve was missed, though *Possibly missed* pointed to it. Square gauge symbols were read incompletely.

## Output I would not trust without checking
- **Line start and end.** Two readings must agree or the row is flagged, but in one full read a wrong end was not flagged.
- **Service and "connected to".** One reading, no second opinion. An interlock's valve is only inferred from being drawn beside it.
- **Specials** (reducers, blinds, spec breaks). The list changes between reads and was not scored.
- **Valve types in an unfamiliar symbol style.** Several were wrong or "other" on the unseen sheet.
- **A complete list.** *Possibly missed* helps but cannot prove nothing is missing.
- **Poor scans.** Tested on clean images only.
- **Checks** say where to look. They are not a safety review.

## Next
Follow lines as a connected graph, so that line ends come from geometry too; link signals and lines across sheets; measure on real, marked-up scans.
