# P&ID Lists

Upload a P&ID. Get an instrument list, valve list, line list, equipment list and nozzle list, with every row linked to its place on the drawing. Review it in the browser, then export to Excel.

## Run

```bash
./run.sh
```

Then open http://localhost:8000. The only requirement is [uv](https://docs.astral.sh/uv/) (`brew install uv`); it installs Python and the packages on first run.

For the Claude passes, copy `.env.example` to `.env` and fill in `ANTHROPIC_BASE_URL` and `ANTHROPIC_API_KEY`. Without a key the app still finds instrument bubbles and reads them with local OCR, but makes no other list. `.env` and `data/` are git-ignored.

## Use

1. Upload a PDF, PNG or JPG. Each PDF page becomes its own sheet.
2. The app finds symbols and text on your computer for free, then shows an estimated cost before calling Claude.
3. Review: `J`/`K` move, `A` accept, `R` reject, `E` edit, `N` add a missing item by drawing a box, `U` undo, `?` all shortcuts.
4. **Checks** lists possible drawing mistakes and possible misses. **Ask** answers questions and links to the rows it used.
5. **Export to Excel** gives one sheet per list, with a picture of each instrument, review status and what the app read before you edited it.

## How it works

| Step | File | What happens |
|---|---|---|
| Render | `pid/render.py` | Any region of the page at any sharpness |
| Find symbols | `pid/detect.py` | Circles, squares and diamonds from the PDF's vector paths; from pixels if it is a scan |
| Read text | `pid/text.py` | PDF text layer if there is one, otherwise local OCR in two directions |
| Claude passes | `pid/extract.py` | Numbered crops, overlapping tiles, close-ups of valves and labels, re-reads of disagreements, two whole-sheet passes for line ends |
| Merge | `pid/extract.py` | OCR, crop and tile readings vote on each tag |
| Tag meaning | `pid/isa.py` | ISA-5.1 letters to words, by rule |
| Checks | `pid/checks.py` | Rules over the reviewed rows; no AI |
| Questions | `pid/answer.py` | Answers from the rows only; cited ids are checked |
| Cost | `pid/llm.py` | Disk cache, cost ledger, spending limits, retries |
| Export, storage, API, page | `pid/export.py`, `pid/store.py`, `pid/app.py`, `pid/static/` | |

**Confidence** is agreement between separate readings, not the model's opinion of itself: *Agree*, *Check* or *Doubtful*.

**Spending limits:** a run estimated above $1 needs a click to confirm; each run has a ceiling; calls stop near $20 in total. Calls already in flight can go slightly past a ceiling. Reading the supplied A1 sheet from scratch cost $0.63; the estimate shown beforehand is deliberately higher. Costs are computed from token counts and list prices, so the gateway's own figure may differ. Change the limits and the model in `.env`.

## Test

```bash
uv run pytest
```

No key or network needed. To score a run on the supplied sheet against the answer key in `eval/`:

```bash
uv run python eval/score.py PROJECT_ID
```

The project id is the last part of the address in the browser. The app never reads the answer key.

## Limits

- One user, on one computer: the server listens on localhost only and has no login.
- Sheets are read one at a time; signals and lines are not followed from sheet to sheet.
- Line ends are read twice and flagged when the readings differ; both can still be wrong. Service text is read once. See `docs/NOTE.md` (or `docs/NOTE.pdf`) for what was measured.
