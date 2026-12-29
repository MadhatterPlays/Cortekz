# P&ID Lists: one-page note

Turns a P&ID into instrument, valve, line, equipment and nozzle lists that an engineer checks against the drawing. Built with Claude Code.

## How it works
1. **Geometry finds the symbols**, from the PDF's vector paths or a scan's pixels, so an instrument's position is not a model's guess.
2. **Separate readings.** Local OCR, Claude on numbered crops and Claude on overlapping tiles each read the tags. Valve types and line numbers are read again from close-ups.
3. **They vote.** Agreement gives *Agree*; conflict gives *Check* or *Doubtful*. Disputed tags are read again without showing Claude the earlier answers.
4. **Fixed rules** turn tag letters into words and check the drawing, so every finding can be explained.
5. **An engineer decides:** accept, correct or reject each row beside the drawing, then export to Excel.

## What had to be learned, and where
- **Tag letters and outlines** (ISA-5.1): circle = field, circle in square = control system, diamond in square = safety logic. From Claude Code and the symbols on public PIP PIC001 sample sheets.
- **Control and safety are separate:** LT-30111 controls the oil level; LT-30112 is a second transmitter for the trips. From tracing the loops on the supplied drawing.
- **Relief valves:** isolation valves are normally locked open (LO); locked closed (LC) suits only a spare. From Claude Code, not checked against a standard. PSV-30103B's is LC here, so the app asks.
- **Drawing habits:** repeated interlock diamonds are one interlock, not duplicates; signal lines can hide letters. From close-ups of the drawing.

## Measured on the supplied sheet
One read with an empty cache: 87 seconds, $0.63.

| | Correct |
|---|---|
| Instrument bubbles found | 65 of 65 |
| Instrument tags | 64 of 65 (OCR alone: 50) |
| Valves, with type | 80 of 80 |
| Line numbers | 16 of 17 |
| Nozzles | 23 of 23 |
| Line start and end points | 33 of 34 (30 to 33 across reads) |

**These numbers are optimistic.** The app was improved on this same sheet, and Claude Code made the answer key from close-up crops; no engineer has checked it. The wrong tag and line number are partly hidden on the drawing, and both were marked *Doubtful*. On an unseen public sheet, the 11 round bubbles, 37 valve tags and 8 line numbers listed were right, but at least one valve was missed.

## Output I would not trust without checking
- **Line start and end.** Differing readings are flagged, but one wrong end once got through.
- **Service and "connected to".** Read once. An interlock's valve is inferred only from being drawn beside it.
- **Valve types in an unfamiliar symbol style**, and **specials** such as reducers, which vary between reads.
- **That a list is complete**, and anything from a **poor scan**, which was not tested.
- **Checks** say where to look. They are not a safety review.

## Next
Follow lines as a connected graph, link sheets together, and measure on real, marked-up scans.
