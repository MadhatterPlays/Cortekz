# P&ID Lists: one-page note

## How it works
1. **Geometry finds the symbols.** The app looks for circles, squares and diamonds in the PDF's own vector paths, or in the pixels of a scan. A row's position therefore does not depend on a model's guess.
2. **Three separate readings.** Local OCR, Claude on numbered crops, and Claude on overlapping tiles each read the tags. The tile pass also lists valves, lines, equipment, nozzles and off-page arrows.
3. **They vote.** Agreement gives *Agree*; conflict gives *Check* or *Doubtful*. Only disputed tags are read again, alone and larger, without showing Claude the earlier answers.
4. **Rules do the rest.** ISA-5.1 letters become words by lookup. The outline says where the function lives: circle = field, circle in square = control system, diamond in square = safety logic. Drawing checks are fixed rules, so each can be explained.
5. **An engineer decides.** Every row can be accepted, corrected or rejected beside the drawing. The export keeps what was read before each edit.

## What had to be learned, and where
- **Tag letters and bubble outlines:** the ISA-5.1 convention, and the symbol legend in PIP PIC001 (its public sample sheets).
- **Relief valves:** isolation valves should be locked open (LO). A locked-closed one (LC) is acceptable only on a spare.
- **Repeated interlock diamonds** are references to one interlock, not duplicate devices.
- **This drawing's own habits**, by reading it closely: a signal line drawn through a field bubble looks like the control-room bar.

## Measured so far, on the supplied sheet
Compared with an answer key read by eye from image crops.

| | Result |
|---|---|
| Instrument bubbles located | 65 of 65 |
| Field / control system / safety logic / interlock | 65 of 65 |
| Tags read by local OCR alone | 50 of 65 |
| Tags, valves, lines and nozzles with Claude | **not measured yet** |

The answer key covers one sheet and was made by one reader. On an unrelated public raster sheet, all 11 round bubbles were located, with no false ones.

## Output I would not trust without checking
- **From/to, service and "connected to".** One model pass, no second reader.
- **Untagged small valves.** Type and size come from the tile pass, and the position can be approximate.
- **Anything marked Doubtful,** and the absence of a row: the *Possibly missed* checks help but cannot prove a list is complete.
- **Tags on poor scans.** Tested on clean images only.
- **Checks** say where to look. They are not a safety review.

## Next
Follow lines as a connected graph so that from/to has a second source; link signals and lines across sheets; measure on real, marked-up scans.
