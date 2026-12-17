# Stremet Price Tool

A Streamlit app that prices sheet-metal parts from supplier price lists.

- **Peruslaskuri** (manual tab): enter rectangular parts. Parts are nested with
  a fast bounding-box packer.
- **Edistynyt** (the DXF tab): a menu of three screens, as in Offeri:
  **BOM & Tiedostot**, **Nestaus** and **Hinnoittelu**: the files and the part cards (with each card's
  work), then the nesting, then the prices: the batch totals, one breakdown
  table switched by batch size, and the downloads. Only the open screen is drawn (the menu
  reruns the page on a click), but each one runs every card, headless where
  it isn't drawn (`view/ui.py`), so every screen prices every part and the
  other screens' inputs are kept. Upload one DXF or DWG per part. The real shapes are
  nested with the [Sparrow](https://github.com/JeroenGar/sparrow) solver. Dropped
  files become part cards and the drop area empties; a card's **Poista**
  button removes the part, and **Tyhjennä kaikki** in the bar at the top (asks
  to confirm) empties the whole quote. A file whose name is already on a card is not
  added again: a warning names it and its card for 15 seconds (to replace a changed
  drawing, remove the old card first). Nor is any file (DXF, DWG, PDF or STEP)
  with the same name and the same bytes as one already kept, from whatever folder
  (an RFQ often has a file twice, in two folders or loose and in the ZIP), so the
  same part doesn't get two cards and a card lists each linked file once. When a card has its material and thickness and
  others are still empty, a question between it and the first empty card
  below asks whether the empty cards get the same (*Kyllä* / *Ei*). It is
  shown once and goes away once answered; files dropped later are asked
  about once, between the last old card and the first new one.

The **Eräkoot** switch at the top sets how quantities are given. **Off** (the
default): every card (and every product on the manual tab) has its own
**Määrä (kpl)**; each part is priced and nested at that quantity, and the quote
has one total. An assembly is then priced as one piece, its parts at their
kpl / kokoonpano. **On**: type batch sizes like "1 5 10" next to the switch;
every item is priced at each, and the parts are nested at the largest (the
cards show no Määrä of their own).

Both tabs compare every priced sheet size and pick the cheapest, including a
plan that cuts the parts from several sizes. Parts of the same material and
thickness share sheets. The app looks for the plan that uses
the fewest sheets ([Fewest sheets](#fewest-sheets-the-cutting-stock-plan)) and
for a plan production can repeat: one sheet program cut many times (see
[Programs](#programs-repeatable-sheet-layouts)).

## Work (Työvaiheet)

Every part card has a folded **Työvaiheet** section (on the DXF tab, on the
BOM & Tiedostot screen). On the manual tab the prices end with
**Kappalehinnat**: the price per piece, material plus work, as
`c + F / kpl` (what each piece costs, plus the batch's fixed costs shared over
the quantity). Work has no margin; its rates are selling prices.

- **Cutting**: *Laser* or *Levari*. Laser = cutting length (m/kpl) × seconds per
  metre × €/s. The cutting length is read from the DXF (outline, holes and open
  cuts; a rectangle's outline on the manual tab), the seconds and €/s from the
  laser table in `core/work.py` (Platino 6 kW / Genius 6 kW, by material family
  and thickness: steel, RST/HST, aluminium, copper/brass; between two rows the
  time is interpolated). Levari = hits × €/hit. Cutting is at least the sheet
  minimum (7 €) per sheet the group uses; what is missing is shared in
  proportion to the parts' cutting.
- **Bends** and **threads**: count × € each (0.20 by default). The DXF gives
  both: bend lines on a bend layer (e.g. `IV_BEND_DOWN`) and threads drawn with
  the ISO ¾-circle mark. When the card has a STEP model, the bends are the
  model's (a flat DXF often has no bend lines), and the card's preview draws
  the model's bend lines on the DXF (green up, orange down), lined up with it
  even when the DXF is turned or mirrored.
- **Ostetut osat** (the part's fasteners: press nuts, screws, bolts,
  rivets…): a table in Työvaiheet, one row per fastener the drawing calls out
  (notes like "M5-PURISTEMUTTERIT X4KPL" in the DXF, or PEM/KALEI callouts
  in its PDF), with **Mistä** naming the file. Each row is kpl / osa ×
  (€/kpl + Asennus), by default 0.80 + 0.20 € in RST/HST and 0.05 + 0.20 €
  otherwise; rows can be edited and added by hand. They are the part's own,
  so they stay with it in an assembly, and show as `└ … (ostettu)` rows under
  it in Eräkohtaiset hinnat. (Pikalaskuri keeps a count × two prices.)
- **Welding**: metres ÷ m/h × €/h, all three on the card (1.5 m/h and
  60 €/h to start). **Subcontracting** €/kpl. **Levari**: hits × € / isku
  (0.008 € to start), also on the card.
- **Setup** per batch by the number of work phases: 40 / 60 / 80 €.

An input starts with its automatic value; typing replaces it, clearing the
input goes back to it. Every work rate is on the card; only **Leikkaus
vähintään (€/levy)**, the cutting minimum per sheet (7 € to start), is with
the nesting settings, since it is shared by every part cut from the sheet.

## Quote (Tarjous) and batch sizes

The folded **Tarjous** section above the tabs holds the quote's header:
quote number, customer, contact, seller, date, validity, payment terms,
delivery and notes. It also holds the **Eräkoot** (batch sizes, default
`1 5 10`). Under each tab's results, **Eräkohtaiset hinnat** prices every
part at every batch size and shows the quote's total at each one.

- The table's **Määrä** shows the pieces at each batch size (`1 · 5 · 10`).
  An assembly's `└` rows are what each part, bought part and the assembly
  work adds to one assembly (kpl / kokoonpano × €/kpl), so they add up to the
  assembly's €/kpl; their Määrä is kpl / kokoonpano × the batch size.
- **Näytä laskennan erittely** under the table picks one batch size and
  shows each part's pieces in the batch, sheets, material and every work cost
  €/kpl (the batch costs € and shared per piece), and each assembly's steps:
  its parts, bought parts, assembly work, welding, other, €/kpl and total.
- Parts are nested once, at the quantities on their cards. For another batch
  size `q`, a group needs `ceil(sheets × kg(q) / kg)` whole sheets (at least
  one), each costing as much as in the nesting. The material is shared by piece
  weight, as in the summary. At the nested quantity this is the exact nested
  price; at other quantities it is an estimate that keeps the nesting's scrap
  rate.
- Work is `work_cost` at `q`, so the batch costs are shared over `q`. The
  sheet minimum is applied over that batch size's sheets.
- **Esikatsele tarjous asiakkaan näkymänä** shows the quote as the customer
  sees it. The app makes no quote files (PDF or Excel).
- On the DXF tab, **Lataa puhtaat DXF:t tuotantoon** zips one clean DXF per
  part. Each file is R2010 in mm and has only the outline, holes and open cuts,
  on layer `CUT`. Bend lines and other markings can be added on `MARKING`.
  File names come from a template such as `{part}_{material}_{thickness}mm`.

## One card per part (DXF tab)

Drop every file you have for a part at once: the flat DXF, the drawing as DWG
or DXF, the STEP model and the PDF. They become **one card** (`core/items.py`):

- **Grouping.** Files of one part number go together, ignoring revisions
  (`-revA`, `_A`) and numbered pieces (`_1`, `_2`): `3aua0000098622_1.dxf`,
  `_2.dxf`, `3AUA0000098622.stp` and `.pdf` are one part. A drawing saved
  under its drawing number (`DRW-023179_A.dwg`) joins the part its title block
  names (`ITM-072558.A`), when it looks like a drawing (a paper-size frame, or
  other views around the part) and names exactly one card's part number. The
  drawing's PDF counts as its title block when the DWG's doesn't come through.
- **Choosing the shape.** Each DXF/DWG is scored: a clean flat pattern beats
  a drawing sheet (frame, views and title block, many texts, no unit). With a
  STEP model, a DXF the size of the unfolded blank is confirmed by it; when no
  DXF agrees, the blank unfolded from the model is used. The card lists its
  files, marks the one priced (✓) with the reason, and **Muoto tiedostosta**
  picks another.
- **The rest of the card.** PDFs show their first page under
  **Piirustukset**; a PDF named otherwise links by the part number in its
  text. The material search reads the texts of all the card's files.
  **Poista** removes the card and its files. A loose card listed in a BOM
  PDF (`1 ITM-064555.A Plate … 2 pcs`) is nested for the BOM's quantity
  instead of the largest batch size; two BOMs that list it add up. In laser mode a card also prices punching (Levari)
  for comparison, and says which method would be cheaper.

## STEP models: BOM and unfolding

A STEP file dropped on the DXF tab is read with Open CASCADE (`cadquery-ocp`).
**STEP-mallit** shows its BOM: the assembly tree with the quantity per parent
and in the whole model. Each body is checked for sheet metal:

- A sheet part has two parallel skins at one thickness, made of flat flanges
  and cylindrical bends. One skin is laid flat face by face, with every bend
  at its neutral radius `inner radius + K × thickness` (the **K-kerroin**,
  default 0.44). The flat outline, holes and bend lines become the card's
  FlatShape straight from the unfolded body (`core.readers.shape_from_flat`):
  no DXF is written and read back, so nothing is guessed again from lines.
  Its quantity is the model's total, its bends (with angle, radius and
  direction) price the bending, and its thickness (`t = 2 mm`) is the
  model's, measured.
- **What counts as a bend.** Each cylinder of the skin is a bend, as in
  FreeCAD's SheetMetal unfolder: tabs notched apart and the bridges either
  side of a slot each count. One cylinder exported as several faces (same
  axis and radius) is one bend, its angles added up; a sliver left where a
  notch cuts into a bend is not a bend. A cylinder that ends in a face curved
  both ways (sphere, torus) belongs to a pressed form, such as a louvre: it
  is not a bend, and the card says how many forms the model has.
- The unfolded part is on the card of its part number with the part's DXF,
  if there is one; the card's shape is chosen as described in
  [One card per part](#one-card-per-part-dxf-tab).
- Other bodies (bought or machined parts, or anything too thick for its size)
  are listed as *ei levyosa* with the reason, and are not priced. Tiny loose
  bodies in a part (under 1 % of its main body, e.g. what a form tool leaves
  behind) are left out, so such a part is still one part, not an assembly.
- **Näytä 3D** shows a body you can turn (plotly), in the BOM and on a card
  made from a model.

The unfolding handles straight bends (cylinders along a straight bend line).
Cones, rolled parts and hems are not supported: such a part is marked as not
sheet, and a DXF of it is needed. Without `cadquery-ocp`, STEP files are only
attached to the cards by part number.

**Read in a worker process.** Open CASCADE is native code, so a damaged or
huge model could hang it or crash the process it runs in, which would stop
the page for everyone on the server. A dropped model is therefore read and
unfolded in a new Python process (`core/step_worker.py`, run as `python -m
core.step_worker`), and so is each 3D view. A job past its time limit is
killed, and a crashed one ends only its own process: the model then shows
*STEP-mallin lukeminen keskeytettiin…* or *…epäonnistui* and its parts get no
cards. The 3D bodies stay in the worker; only the BOM, the flats and the
preview mesh come back.

| Variable | Default | What it sets |
|---|---|---|
| `STEP_READ_TIMEOUT_S` | 300 | seconds to read and unfold one model |
| `STEP_MESH_TIMEOUT_S` | 120 | seconds to make one body's 3D view |

## A ZIP of item folders

A dropped **ZIP** is unpacked (`core/archive.py`), ZIPs inside it too, and its
files are taken as if dropped one by one, folder by folder. Files the app
doesn't use (Creo `.prt`, `.drw`, `.frm`, notes…) are skipped and named under
the drop area. Grouping works by part number as usual, and the folder helps
where that can't: a drawing that names no part joins the one other item in
its folder, and so does a PDF. A folder with several items keeps them
apart, and files at the top of the ZIP are matched by name and text only.
Each card shows its folder. Only the files the app uses are read, one at a
time, with a progress bar.

In a drop of more than 5 files, a STEP model over 5 MB (often a punched panel
with thousands of faces, up to a minute to read) is not read on load. Its card
has a **Lue 3D-malli** button, and the drop area one for all of them; once
read, the model brings its bends, thickness and size check to the card.

With more than 20 cards, the cards are shown **20 at a time** (*Näytettävät
osat*). Every card is still priced: the ones not shown run the same card code
without drawing (`view/ui.py`), with their inputs kept. The attached-files list
shows only files without a part, 30 at a time.

To keep memory low (a hosted app's memory is shared by everyone using it), a
DXF's lines are dropped once its part is built, a file of a ZIP or folder is
kept as a way to read it again rather than its bytes, and a STEP model's 3D
bodies are let go after unfolding (read again for **Näytä 3D** or a new K
factor). The 580-07 RFQ (1,020 files) takes about 0.9 GB.

## Assemblies (Kokoonpanot)

Parts sold together are one **assembly** (`core/assemblies.py`,
`view/assemblies.py`), shown as one line on the quote.

- **From a STEP assembly.** A dropped STEP file of several parts becomes an
  assembly automatically. Its sheet parts are the cards they are on, with the
  model's quantities as kpl / kokoonpano. Its other bodies (pins, screws,
  machined parts) become **bought parts** with a € price to fill in and an
  **Asennus (€/kpl)** for putting one in (0.20 € by default for fasteners and
  pins, e.g. pressing a PEM nut). Removing
  the STEP file removes its assembly.
- **From an assembly drawing.** A DXF that is only a drawing sheet, with no
  blank to cut (the biggest closed shape a line under 3 mm wide among other
  views), gets a note on its card and is not priced. When its drawings call
  out part numbers (a number alone on its line, as an item's leader label;
  numbers among words such as `ASSEMBLY KIT: …` are the title block's), it
  becomes an assembly of the cards with those numbers, 1 kpl each, with the
  drawing shown in it instead of as a card in Osat. The ones neither dropped
  yet nor added as bought parts are listed as awaited.
- **One per part number.** A STEP model and an assembly drawing with the
  same part number are one assembly. A part's kpl / kokoonpano comes from the
  STEP model first, then the drawing's BOM lines (`2 ITM-064555 Levy 3 pcs`),
  then 1 for a part only called out.
- **Subassemblies.** A part number an assembly drawing calls out that is
  another assembly's makes that one its subassembly, × its BOM kpl. It is
  priced inside its parent (at `q × how many go into one`), shows as a
  `└ 🧩` row with its own rows under it, and is not a quote line itself. A
  part sits in one place: a card in a subassembly is not also in its parent.
- **Removing.** An assembly's **Poista** removes it with its parts' cards
  (one also in another assembly stays), its drawing and its STEP file.
- **Apart from the loose parts.** **Osat** lists only the parts in no
  assembly. Each assembly below it shows its own cards, paged the same way.
  Their **Määrä** starts as kpl / kokoonpano × the largest batch size (a
  loose card's as its BOM quantity or the largest batch size), filled in: the quantity they
  are nested at. A typed Määrä is nested instead; clearing it goes back.
- **No cost twice.** A card in an assembly has no welding: the assembly
  welds its parts together. The card keeps the part's own work, its own
  Ostetut osat (its fasteners) and its setup (laser, bending); the
  assembly's bought parts are only its own (a STEP model's other bodies, an
  assembly drawing's notes, rows typed in), and its setup is for assembling.
  Fasteners never make an assembly.
- **Pricing.** A batch size counts assemblies. Each part is priced at
  `batch × kpl / kokoonpano` pieces, so its setup and sheets are shared over
  all of them. One assembly costs its parts' €/kpl × kpl/kokoonpano, plus the
  bought parts, plus the assembly work. The work is `(setup min / batch +
  fitting min) / 60 × €/h`, welding at the assembly's own m/h and €/h, and
  anything else per assembly. The assembly lists its parts with their kpl /
  kokoonpano (the cards don't mention it), and a part in an assembly is not
  quoted separately.

## Materials

A card without a material is filled in automatically, with no AI, from its
own files: the material grade from the linked PDF's title block **Material**
field (other lines on the drawing don't count then), or else from any line of
the PDFs and the DXF texts that names one; the thickness from "PL 3", "t = 2",
"2,0MM" and the like, and from the card's STEP model. It knows structural
steels (S235, S355MC…), cold-rolled (DC01…), hot-dip galvanised (DX51D+Z275,
HDG, kuumasinkitty; the coating picks the price-list row), stainless and
acid-proof (1.4301, AISI 316…), aluminium (EN AW-5754…), copper and brass.
A bare grade number (304, 316, 1050, 5754…) is also a common dimension, so it
counts only in the Material field or next to its metal ("RST 316", "Alu
5754"): a "304 mm" dimension names no material.
Grades are matched to the price list's materials, and thicknesses must be in
the price list (±0.05 mm).

The card says what its material was read from. A card whose files disagree
(two grades, or 3 mm and 2 mm) is left empty and says why, so you choose the
material yourself. A card is searched again only when its files change, so a
material you clear stays clear.

## Run locally

```bash
pip install -r requirements.txt
streamlit run app.py
```

`requirements.txt` pins every package to an exact version that was tested
together, so a server set up today installs the same as one set up next year.
To update a package: change its version there, run the tests, then deploy.

The DXF tab needs the Sparrow executable (see below).

Uploads are allowed up to 500 MB per file (an RFQ ZIP can be over 300 MB;
`server.maxUploadSize` in `.streamlit/config.toml`).

Price lists are uploaded as PDFs in the sidebar (Tata Steel and Tibnor are
detected automatically). They are saved as `price_data_<supplier>.json` next to
the app, so re-upload only when a new monthly list arrives. Copper has no list
price; set its €/kg in the sidebar.

## Fixing a drawing by hand

When a drawing can't be read on its own, the card says what to do instead of
only refusing it (`core/fixes.py`, `view/fixes.py`):

- **Choosing the part.** A drawing sheet with several views, none of which
  stands out as the flat pattern (no bend note or bend lines): the card shows
  the sheet with its views coloured and numbered. One click anywhere on a
  view makes it the part (its button under the picture does the same): the
  outer edge round its lines is the outline (also when other lines run into
  the outline, so that it closes into no single ring), the closed shapes
  inside are holes, the other lines are drawn but not cut. "Poista valinta"
  takes the choice back. Needs `shapely`.
- **Lines that are not cut.** Lines inside the part that close into no outline
  stop the pricing (a hole with a gap?). They are numbered on a picture of the
  part; mark the ones that are only drawing marks (a centre line, an edge
  drawn twice) and they are drawn but not cut or priced.
- **An outline that crosses itself.** Edges drawn over each other, or a
  flange drawn folded onto the plate, make an outline the laser can't follow.
  The card rings each crossing on a picture and shows the outer edge round
  what the outline encloses; "Käytä osan ulkoreunaa" prices that instead
  (needs `shapely`), and it can be taken back.
- A file that can't be opened at all says so in plain words and asks for a
  DXF; the converter's or the DXF library's own reason goes to the log.

## DWG drawings

The DXF tab also takes DWG files. Python can't read DWG, so each one is first
converted to DXF (`core/dwg.py`), by the first converter found:

1. **ODA File Converter** (free, most reliable): install it from the Open
   Design Alliance site. On Windows the app finds it in
   `C:\Program Files\ODA\ODAFileConverter <version>\` (the newest version
   if there are several); anywhere else, set the `ODA_BIN` environment variable
   to `ODAFileConverter.exe`. It is not shipped in `bin/`: it is ODA's own
   program under their licence, installed on the server.
2. **LibreDWG** `dwg2dxf` (open source): the `LIBREDWG_BIN` environment
   variable, `bin/dwg2dxf` (`bin/dwg2dxf.exe` on Windows), or `dwg2dxf` on the
   `PATH`.

Without either, or when a conversion fails, the part's card says why and asks
for the drawing as DXF.

The converted DXF's OBJECTS section (groups, layouts, plot settings and other
settings the app never reads) is removed before the DXF is read. LibreDWG can
write it so that ezdxf refuses the whole file ("Invalid handle 0"), and the
app then had to fall back to LibreDWG's minimal DXF, which loses the
dimensions, dashed bend lines and blocks. That fallback is still there for a
file that fails in another way.

`bin/dwg2dxf` (Linux) is built from the LibreDWG source by the GitHub Actions
workflow `.github/workflows/build-dwg2dxf.yml`, which also checks that a plate
survives a round trip through DWG. Run it again (Actions → Build dwg2dxf) to
rebuild, or change `LIBREDWG_VERSION` in it to update.

## Sparrow executable

The DXF tab runs the [Sparrow](https://github.com/JeroenGar/sparrow) solver.
`core/sparrow.py` looks for it in this order:

1. the `SPARROW_BIN` environment variable
2. `bin/sparrow` (Linux / macOS) or `bin/sparrow.exe` (Windows)
3. `sparrow` / `sparrow.exe` on the `PATH`

The repo ships both builds in `bin/`. For another platform, build or download
Sparrow and set `SPARROW_BIN` or replace the file in `bin/`.

Each Sparrow run takes the search time (*Sijoittelun hakuaika*), however many
cores it has: more threads only make the layout a little tighter in that time.
So a group is nested faster by running several runs at once: its sheet sizes
are nested in parallel, the number set by the cores the app may use,
halved because one run keeps about two cores
busy. That is 1 on a 2-core host (one size at a time, as before) and 2 on 4
cores. Groups are still nested one after another. Every Sparrow process of the
app takes one of these slots, so two people nesting at once share the cores.
Two environment variables override it:

| Variable | Default | What it sets |
|---|---|---|
| `SPARROW_PARALLEL` | cores ÷ 2 (3 on the Windows server, set by `deploy/setup-server.ps1`) | Sparrow runs at once, for the whole app |
| `SPARROW_THREADS` | Sparrow's own (3) | `--workers` of every run |

**Nesting in the background.** *Laske levykäyttö* doesn't hold the page:
the groups are queued and Sparrow nests them one after another in a worker
thread of the session (`view/sparrow_progress.py`). The page answers every
click at once meanwhile: another screen, a card, a setting. **Keskeytä laskenta**
shows beside the calculate button on **2 · Nestaus** only; the group being
nested has its progress bar in its place there (the others queued say so), and each group's result appears as soon as it is done
(the page is drawn again). Pressing the button again while it runs queues only
the groups not already queued. **Keskeytä laskenta** kills the Sparrow
processes at once and drops the groups still queued; the finished ones are
kept, and the page says it was stopped until the next run.

The DXF tab remembers every successful run for the session: the same question
(parts, strip, cut gap, search time) is answered without running Sparrow
again. Sizes with the same short side often ask the same first question (all
the parts on the same strip); when they are nested at once, the second waits
for the first run's answer instead of running it too.

A result is stored by what decides the nesting — the parts, their quantities
and angles, and the sheet sizes — not by what only prices it. So without
pressing *Laske levykäyttö*:

- **margin, copper €/kg, a part's thickness or material** (when every sheet
  size's price changes by one factor): the result is re-priced at once — the
  same plans stay cheapest;
- **a new price list** (sizes' €/tn changing unevenly, so another plan may be
  cheapest): planned again from the remembered runs, with no new Sparrow runs
  (a few seconds; only a planned sheet that loses pieces may be nested again).

A new part, quantity, angle, gap, search time or sheet size still needs the
button. The manual tab applies its margin the same way, instantly.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

The tests take a few seconds. They cover pricing and copper, sheet costing and
utilisation, the fewest-sheets plan, the DXF reader rules (on drawings generated in the test), the
Sparrow fixed-sheet search (with a small fake solver), the program plans of both
packers, the supplier store, and a smoke test of the whole page. `tests/test_sparrow.py::test_real_sparrow_binary`
also runs the real Sparrow executable and is skipped when it is not installed.

## Run on a Windows server

`deploy/setup-server.ps1` installs the app as a Windows service (NSSM) from
the app folder copied to the server; the server needs no Git or GitHub
access. First install these by hand, in PowerShell as administrator:

```powershell
winget install Python.Python.3.12
winget install Microsoft.VCRedist.2015+.x64
winget install NSSM.NSSM                 # or download it from https://nssm.cc
```

and, for DWG files, ODA File Converter from the Open Design Alliance site
(default install folder). Sparrow and LibreDWG come with the code in `bin/`.

Copy the app folder to the server, e.g. to `C:\stremet\price-calculation`
(a ZIP of the repo is fine; leave out `.venv`, the script makes its own). Then
open a **new** PowerShell window as administrator (so the new programs are on
the `PATH`) and run:

```powershell
powershell -ExecutionPolicy Bypass -File C:\stremet\price-calculation\deploy\setup-server.ps1
```

It checks the programs above, unblocks the copied files (Windows marks files
from a ZIP), makes `.venv` and installs `requirements.txt` (the server needs
internet access to pypi.org for this), checks that Sparrow runs, installs and
starts the `StremetPrice` service (starts with Windows, restarts after a
crash, logs in `logs\app.log`) and waits until the app answers.

The script does not change the firewall. Allow inbound TCP 8501 on the server
yourself (Windows Defender Firewall, or ask IT); then people open
`http://<server>:8501`.

To update, copy the new version's files over the app folder and run the
same script again: it updates the packages and restarts the service.

**Sparrow runs at once.** The script sets the service to run **3** Sparrow
nestings at once by default (for the server's 4 cores; see *Sparrow
executable*). To change it, pass `-SparrowParallel` and run the script again,
e.g. 2 for a 2- or 3-core server, or 0 to let the app use half the cores:

```powershell
powershell -ExecutionPolicy Bypass -File C:\stremet\price-calculation\deploy\setup-server.ps1 -SparrowParallel 2
```

Other options: `-InstallDir` (default: the folder the script is in, above
`deploy\`), `-Port` (default 8501) and `-ServiceName` (default
`StremetPrice`). Stop or start the app with
`nssm stop StremetPrice` / `nssm start StremetPrice`.

## Deploy (Streamlit Community Cloud)

1. Push the repo to GitHub. The Linux Sparrow binary in `bin/sparrow` is
   committed, so the DXF tab works there too.
2. On [streamlit.io/cloud](https://streamlit.io/cloud), connect the repo. It
   installs `requirements.txt` automatically.

## Project structure

```
app.py                  page setup: sidebar, the Tarjous header, then the two tabs

core/                   pure logic, no Streamlit
  pricing.py            price lookup, materials, thickness, densities, weight_kg, copper
  sheet_cost.py         price every sheet size (SheetOption), grouping, per-piece cost
  work.py               work: laser table, cutting / bends / threads / welding / setup, sheet minimum
  batches.py            prices per batch size from one nesting
  quote.py              quote lines and totals, clean DXFs and their ZIP
  assemblies.py         assemblies: parts × kpl/kokoonpano, subassemblies, bought parts, work
  linking.py            part numbers from file names; files → parts by name or text
  archive.py            dropped ZIPs: files folder by folder, nested ZIPs, Finnish names
  model.py              the data model: InputFile, FlatShape, Fact, ReadResult, PartSource…
  readers.py            one reader per file type: DXF, DWG, STEP, PDF → shapes and facts
  items.py              one card per part (Item, PartSource): grouping its files, choosing the shape
  materials.py          material/thickness hints, the Material field, proposals
  step.py               STEP: BOM with quantities, sheet unfolding, a flat's card file, 3D mesh
  step_worker.py        STEP models read in a separate process with a time limit
  programs.py           repeatable programs: the kit search both packers share
  cutting_stock.py      the fewest-sheets plan: candidate sheets + integer program
  rect_nesting.py       bounding-box packer (manual tab)
  sparrow.py            Sparrow: DXF part → solver run → fixed sheets → programs → cost
  dxf.py                the DXF reader: the part that is shown, nested and priced
  dwg.py                DWG → DXF with ODA File Converter or LibreDWG, then the DXF reader
  geometry.py           polygon helpers (area, bbox, rotate, point-in-polygon)
  suppliers/            supplier list, detection, saved price lists, PDF parsers
    cells.py            cell cleaning and thickness-range helpers for the parsers
    tatasteel.py        Tata Steel price list
    tibnor.py           Tibnor price list

view/                   Streamlit UI
  sidebar.py            price-list upload, supplier status, copper price
  calculator_tab.py     manual tab and its product cards
  dxf_tab.py            DXF tab: the order of the page and the part cards
  files.py              the session's InputFiles and their ReadResults
  dxf_files.py          the DXF tab's dropped files, grouped into cards (ingest, sync, remove)
  dxf_nesting.py        the DXF tab's run row, the Sparrow runs, cached results and prices
  common.py             inputs, the per-group loop, totals, pieces summary
  sheet_usage.py        the sheet-size table, metrics and price breakdown
  work.py               Työvaiheet on the cards (with every work rate), work per product
  bought.py             Ostetut osat: the one bought-parts table of cards and assemblies
  quote.py              the Tarjous header, prices per batch size and the downloads
  attachments.py        PDF/STEP files on the DXF tab, links, previews
  material_agent.py     materials filled in from each card's files
  bom.py                STEP-mallit: BOM, cards from unfolded parts, K factor, 3D view
  assemblies.py         Kokoonpanot: from STEP assemblies and assembly drawings, parts, bought parts, work
  drawing.py            every SVG: sheet layouts and the DXF part preview
  sparrow_progress.py   progress bar while Sparrow runs

bin/                    the Sparrow executables (see "Sparrow executable")
deploy/setup-server.ps1 installs or updates the app on a Windows server (see "Run on a Windows server")
tests/                  pytest suite (see "Tests" above)
```

## How a price is calculated

For each group of parts that share a material and thickness,
`core/sheet_cost.py` does the following:

1. Nest the parts on every sheet size that has a price, using the rectangle
   packer or Sparrow. Every sheet lies long side horizontal. The edge gaps
   (*reunavarat*: top, bottom, left, right; the clamp strip, *kynsiraina*, is
   given as the bottom one) are not usable, and the cut gap (*rankaväli*)
   keeps parts apart.
2. For each size, price up to three plans (see below): sheet by sheet, the
   fewest sheets over the whole order, and the fewest programs. Each is one
   row in the sheet-size table; a plan another one beats in both sheets and
   programs is left out. A size the
   parts don't fit says which part is too big, e.g. *ITM-072558 (3059 mm) ei
   mahdu*.
3. Charge the sheets: sheets × one sheet's price × (1 + margin). A sheet's
   price is the price list's price per tonne × the sheet's weight.
   The last sheet is charged only in part: the packers fill it from one end,
   and the share of its length the parts reach is rounded up to the next
   25 % (**Viimeinen levy** in the table). The rest is a remnant that goes
   back to stock, hatched behind a dashed cut line on the layout. **Viimeisestä
   levystä veloitetaan (%)** under the layout overrides it for the group (never
   below what the parts need); clearing it goes back to the quarter. Only one
   sheet per plan is partial: the last layout cut once whose parts reach least
   far. A plan cut from several sizes is charged in whole sheets.
   The cheapest row is chosen; at the same price, the one with fewer programs.
4. Spread that cost over the parts by their real weight, which is the
   per-part summary at the bottom.

**Käyttöaste** (utilisation) is the real part area divided by the area of the
sheets paid for (the last one's charged share only). The real part area excludes the gap and, for DXF parts, has
the holes removed.

## Fewest sheets: the cutting-stock plan

The packers fill one sheet at a time and never look ahead, so they can miss a
plan that needs fewer sheets. Example, 10 each of seven square plates (524–1194
mm) on 1250 × 2500: filled sheet by sheet they take 20 sheets. Planned as a
whole they take 18: violet + 2 light blue (each over a pink) ×5, red + green +
yellow (over a dark blue) ×10, and the 5 violets left two to a sheet.

`core/cutting_stock.py` finds such plans with the classic cutting-stock method:

1. **Candidate sheets** (how many of each part one sheet holds): the sheets the
   packers already made, each part on its own sheet, sheets the LP's part
   prices make worth adding (column generation), and sheets of two parts that
   suit each other (k of one, m of another, the rest filled largest first).
   Leftover demand gets its own round, as it needs other partners.
2. **An integer program** (`scipy.optimize.milp`) picks how many times to cut
   each candidate: first the lowest price (solved to the optimum), then at
   that price the fewest programs, with exact quantities: a candidate may be
   cut a whole number of times plus one copy with pieces left off, which
   counts as a program of its own. No extra pieces are made. A sheet
   that loses pieces this way is nested again with just the pieces it keeps
   (one Sparrow run, or the box packer in the manual tab), so it keeps no
   holes where the extra pieces were.

**Good programs are kept.** A candidate sheet at least 80 % full (real part
area over the sheet bought, as *käyttöaste* shows it) whose repeats use up its
parts exactly — e.g. two light blue plates per 1 × 2 m sheet ×5 for an order of
10 — is kept as its own program, and the rest is planned without those parts.
Production would rather cut one good program more often than have a part split
over programs or sheet sizes to save a little steel. It is kept only while the
plan costs at most 5 % more than the cheapest; otherwise the cheapest plan is
used. (`GOOD_FILL` and `KEEP_MAX_EXTRA` in `core/cutting_stock.py`.)

**Several sheet sizes.** Each size's candidate sheets are kept, also for a
size too small for some parts, and one more integer program picks over all of
them at each sheet's price (weight × €/tn with the margin): the big parts on a
big sheet, the rest on a smaller one where that costs less. It is shown as one
more row (e.g. *1.0 × 2.0 m (3) + 1.25 × 2.5 m (7) + 1.5 × 3.0 m (5)*) when it
uses two sizes or more; the layouts are drawn per size, to one scale, and the
price breakdown lists each size. In the example above with 1000 × 2000,
1250 × 2500 and 1500 × 3000 at one price per tonne, the best single size
costs 894 € and the mixed plan 834 €.

**Parts that hook together.** The box check can't see shapes that interlock:
square plates with 38.9 mm corner notches laid as a checkerboard (big, small,
big, small over small, big, small, big) hold 4 + 4 on a 1250 × 2500 sheet,
where their boxes need 2557 mm. So on each sheet size the app looks for *near
misses*: for each part and each pair of parts, in the order's ratio, the most
the boxes fit on a sheet and then one more, with how much longer the sheet
would have to be for those boxes. The two smallest misses that have the area
are nested by Sparrow on the real shapes (one run each, `_NEAR_BUDGET` in
`core/sparrow.py`); those that fit join the candidates. A pair whose boxes
miss by a lot (two 704 mm plates can't share the 1250 mm height whatever
their notches) is not tried.

Candidate sheets are checked with the box packer (instant). For DXF parts each
real shape is placed in its box, which is always a valid layout; Sparrow's own
sheets are candidates too, so where the shapes interlock its tighter sheets
are used. Apart from the near-miss runs above it adds no Sparrow runs; it is
capped at 4000 box checks per sheet size (`max_checks`), a few seconds on a
large order. The manual tab
keeps its result until a part or setting changes.

## Programs: repeatable sheet layouts

A *program* is one sheet layout. The designer makes it once and production
cuts it as many times as needed. Identical sheets are always shown as one
layout with a count (*Ohjelma 1 · Levy 1–4 · ×4*), and the table's
**Ohjelmia** column counts the layouts.

The packers fill one sheet at a time, which uses the fewest sheets but can
leave uneven quantities spread over several layouts. `core/programs.py` looks
for the plan a designer would make instead, a *kit*: one layout holding
`q // R` of every part, cut R times, plus at most a small program for the
remainder `q % R`. Quantities stay exact; no extra pieces are made.

- R that divides every quantity gives a single program (100 A + 50 B → 10 A +
  5 B, ×10). These are tried first, up to one sheet more than the fewest.
- Otherwise the two R just below the fewest sheet count are tried, each with
  the remainder packed as usual.
- The kit plan is shown next to the fewest-sheets plan unless one is at least
  as good in both sheets and programs; then only that one is shown.

With Sparrow each kit check is a solver run, so at most four are made per sheet
size (`_KIT_BUDGET` in `core/sparrow.py`). The rectangle packer is instant and
has no limit.

## Data model

The app is built on `core/model.py`; data flows one way:

1. **InputFile** (`view/files.py` keeps them, in drop order): every dropped
   file and every file in a ZIP, with its kind, folder, size and status
   (`read`, `failed`, `waiting` for a big STEP model of a large drop). Its
   bytes are not copied: a file of a ZIP is read from it again when needed.
2. **Readers** (`core/readers.py`), one per kind, each returning a
   `ReadResult` of FlatShapes and Facts, kept per file in `view/files.py`:
   - DXF: read when dropped.
   - DWG: converted (`DwgConversion`), then read exactly like a DXF.
   - STEP: through `view/bom.py`, with the K factor, in a worker process
     (`core/step_worker.py`); each sheet body becomes
     a FlatShape, checked and laid along its length like a DXF part. The
     model is kept only as its file's ReadResult.
   - PDF: read when dropped, under the drop's progress bar (text, Material
     field, fasteners, BOM rows, called-out part numbers).

   A ReadResult is never changed after it is read.
3. **Facts** are what the rest of the app reads: a card's material and
   thickness (DXF/DWG texts, its PDFs' Material field and text, the STEP
   model's measured sheet), its fasteners (its Ostetut osat), an assembly
   drawing's called-out parts and BOM kpl, the BOM quantities of loose
   parts. Whether a file is a drawing sheet is worked out from its shape.
4. **Part** (one card per part number, `view/dxf_files.py` keeps them): its
   files as `PartSource`s, each with what was fixed on it by hand
   (`ShapeFix`: the view chosen on a drawing sheet, lines marked as not cut,
   the outer edge used; `core/fixes.py` builds the fixed shape from the
   file's shape as read), the one priced (its FlatShape is what the card
   shows, Sparrow nests and the price measures), its quantity and work, its
   own bought parts, and its material and thickness as `Value`s: what the files say (with where from, or why they disagree) and
   what was chosen by hand, which wins. **Assembly** (one per part number,
   with subassemblies, its `BoughtPart`s and `AssemblyWork`). All of these
   are in `core/model.py`; `core/items.py` and `core/assemblies.py` only
   group, score and price them.
5. Nesting and price, computed. A nesting is kept under a key made of what
   it depends on: each part's shape (`FlatShape.fingerprint`), quantity and
   angles, and the priced sheet sizes. `WorkRates` holds the rates shared
   by the cards and the defaults each card starts from.

## How a DXF file is read

`core/dxf.py` reads each file once. The card preview, the Sparrow nesting and
the price all use the same result.

- **Units** come from the `$INSUNITS` header. If that is missing, a
  `Un="mm"` text label is used. If that is missing too, a drawing that is
  exactly an ISO A0–A4 sheet is taken to be in mm. Otherwise the unit is
  guessed (mm, or inch if `$MEASUREMENT` says imperial). The guess is
  confirmed by the part's other files: the STEP model's unfolded blank is the
  same size (within 3 %), or its PDF drawing writes the width or height as a
  dimension (e.g. `(516.4)`). Otherwise the card shows the size the guess
  gives, and the part is priced only after the user ticks that it is right.
- **Layers**: layers named like drawing furniture or reference geometry (frame,
  border, title, info, text, dim, bend, centre, …) are left out.
- **The part** is the largest closed outline. Outlines directly inside it are
  its holes, and anything outside it (detail views, sketches, stray lines) is
  dropped.
- **Drawing sheets**: the frame is never the part. A frame is the largest
  outline when it is a rectangle with lines joined to it from inside (its
  title block). The frame, the title block and whatever is drawn in its boxes
  are set aside, and the lines left are grouped into views (lines within
  2 mm are one view). The part is the first view one of these picks out:
  the only view; the view with a bend note in it ("UP 90° R 2"); the view
  with dashed bend lines from edge to edge; a profile's blank (see below);
  the only view whose outline stands alone with holes in it (a projected
  view's outline goes on into its other edges). When none does, the card
  says the drawing has several views and asks for the part's DXF. The view
  then goes through the same checks as any part: holes, bends, threads,
  scale and cut length.
- **Laid along its length**: the part is turned so its smallest bounding
  rectangle lies straight, long side horizontal, as a designer lays it before
  nesting. A curved strip drawn diagonally (2120 × 2061 mm as drawn) is then
  2936 × 437 mm, and a part drawn standing lies down. The card size, the
  price, the nesting angle and the nesting all use the turned part; a part
  already lying straight (within 0.5°) stays as drawn.
- **Drawn but not cut**: bend and centre lines, dashed lines, countersinks and
  threads drawn as circles inside a hole, and the ISO thread symbol (a thin
  ¾-circle around a hole).
- **Slits**: a single straight line inside the part (louvres, lanced slits)
  is cut as a line and counted in the cut length.
- **Skipped**: a kind of drawing object the reader can't use yet (an embedded
  OLE object, a 3D solid, …) is left out, and the console says so, e.g.
  `M3440659-00.dwg: skipped what can't be read on layer '0': OLE2FRAME ×1`.
  It never stops the part from being priced.
- **Not priced**, with the reason shown on the card: the file can't be read,
  there is no closed outline, an open line that isn't straight sits inside
  the part (a gap in a hole's outline), or an outline crosses itself.

**Nesting angle and rolling direction.** *Sallittu nestauskulma* (0/180 and
90/270, both ticked by default) has its own row above the search time and the
run button. With several parts a switch picks *Sama kaikille* (one
choice for every part, the default) or *Osakohtainen* (each card has its own). The rolling direction
(*valssaussuunta*) runs along the sheet's long side. Angles are counted from
the part as its card shows it, laid along its length: 0/180 keeps that length
along the rolling direction, 90/270 across it. With both ticked the part may
take any quarter turn; with one, only that angle or half a turn round. The
layout then notes the rolling direction.

A frame drawn on the *same* layer as the part can't be told apart from a
ring-shaped part, so keep frames on their own layer.

## Where to change things

| What you want to change | Where |
|---|---|
| Which Tibnor sheet sizes are priced | `TIBNOR_SIZES` in `core/suppliers/tibnor.py` (re-upload the Tibnor PDF after a change) |
| Support a new supplier PDF | a parser in `core/suppliers/` + an entry in `SUPPLIERS` (`core/suppliers/__init__.py`) |
| Densities, copper sizes or price range | `core/pricing.py` |
| How a sheet size is priced | `core/sheet_cost.py` |
| How repeatable programs are searched | `core/programs.py` |
| How the fewest-sheets plan is searched | `core/cutting_stock.py` |
| Which DXF layers are left out, or which drawing marks are recognised | `core/dxf.py` |
| Sparrow settings or the fixed-sheet search | `core/sparrow.py` |
| Inputs shared by both tabs | `view/common.py` |
| Colours and layout drawings | `view/drawing.py` |
| Material grades that are recognised | `_GRADES` in `core/materials.py` |
| How STEP bodies are unfolded, or the default K factor | `core/step.py` |
| How an assembly is priced | `core/assemblies.py` |

## Look (Stremet style)

The app uses Stremet's company look, taken from stremet.fi: the logo blue
`#285c9f` for buttons, tabs and headings, the lighter blue `#1890d7` for links,
the Libre Franklin font, the Stremet logo (blue text, "Levystä tuotteeksi") in the
quote bar, "Stremet" alone at the top of the sidebar, and the "S" icon. The colours and font
are set in `.streamlit/config.toml` (`[theme]`); the logo, the browser-tab icon
and a few extra touches are in `view/brand.py`, with the image files in `assets/`.
To change the logos, replace `assets/stremet-logo.svg` (quote bar),
`assets/stremet-wordmark.svg` (sidebar) or `assets/stremet-icon.png` (tab icon).
