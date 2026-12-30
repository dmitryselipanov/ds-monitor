# DS//Monitor

## Tracks with Data (importing tracks from another cue)

Cubase's **Import Tracks from Project** dialog lists all ~1,500 template tracks and
doesn't show which ones hold anything. Menu bar → **Tracks with Data…** → pick the
cue you're importing *from* (its `.cpr`, or its `.xml` export). A panel floats above
Cubase with only that cue's tracks that play (unmuted MIDI or audio), under section
headings (Woodwinds, Strings, …) in track-list order, with how many notes or audio
regions each has. Tracks whose parts are all muted are listed separately at the end.
**Copy** puts the list on the clipboard. Nothing is loaded in Cubase.

**Select in Cubase.** Tick tracks in the panel and press the button while the Import Tracks from Project
track list is open. DS Monitor types each name into the dialog's search box and ticks that
row. Moving the mouse pauses it (not Esc: that cancels Cubase's dialog): the panel's button
turns into Stop, and once the mouse rests for a moment it goes on, redoing the track it was on. If Cubase loses the
front while it works (a notification, a click on a panel), it's brought back and the work
goes on, up to five times a run (`front.py`; also for Sort into Folders and Fix Outputs). It never presses
Return or OK. A name on several rows: the row that fits the panel's track (its place
among same-named tracks in the export, its audio/MIDI icon, or its synth/sampling folder);
when nothing settles it, every row of that name is ticked, to sort out afterwards. Names it
can't find stay unticked and turn orange in the panel (hover for why). Cubase draws this dialog itself, so it is read from the
screen: DS Monitor's Python needs Screen Recording as well as Accessibility, and a restart
after granting it. `diagnose_import_ocr.py` saves pictures of what it can read.

Ticking: click a row to tick or untick it; drag to do the same to every row passed (a drag
that starts on a ticked row unticks); shift-click for a range; click a heading for its
section. Keys: ↑ ↓ move, space ticks, shift with arrows or page keys extends, Page Up/Down,
Home/End or ⌘↑ ⌘↓ jump, ⌘A ticks all, ⇧⌘A none.

**Find a track.** Type in the search box (⌘F puts the cursor there) and the list shows only
tracks whose name has every word typed, in any order: `vln sus` finds PRIM Vln Sus. ↓ or Return
goes to the first one, space ticks it; Esc or the box's × shows all again. Tracks ticked before stay ticked
while hidden, and Select in Cubase includes them (the line under the cue name says how many);
clicks on a heading and ⌘A only reach the tracks shown.

It also opens by itself: when Cubase's Import Tracks from Project shows its track list
(the "Import Options" window), DS Monitor reads which `.cpr` Cubase has open (the cue
picked) and shows its panel, without taking the focus; it closes with the dialog. Turn
this off with the menu's **Tracks with Data on Import Tracks**. It needs DS Monitor's
Python allowed in System Settings › Privacy & Security › Accessibility (to see Cubase's
window titles); it only looks while Cubase is in front.

The list comes from the cue's XML export (select all tracks → File › Export ›
Selected Tracks, next to the `.cpr` with its name); full, slim and older exports are
all read, without changing them. Cubase never exports disabled tracks, so everything
listed was enabled at that export. If the project was saved after the export, the
window says so in orange: export again for an up-to-date list. Command line:
`python3 tracks_with_data.py "/path/to/cue.cpr"`.

## Show Last Export

⌃⌥⇧E, menu bar → **Show Last Export**, or MetaGrid (`/export`): Finder opens the folder of the
newest audio exported from Cubase, with the file selected, so after a stem export it is that cue's
`Mix/Prep` folder in Dropbox. It looks only where exports go (`last_export.py`): each running
project's `Mix/Prep`, `Rec Prep` and `Orchestration/Prep` in Dropbox, and the `Mixdown`, `Stems`
and `Bounces` folders in PROJECTS. A project's `Audio` folder is never searched, so recordings and
audio regions can't be taken for an export; neither can the mixer's files in `Mix/Deliveries`.

**A finished stem export.** Once an export in a cue's `Mix/Prep` folder has finished
(every file closed and unchanged for 2 seconds, the `00_2MIX` there; looked at each second), a small notice comes
up at the top right with the cue's name and an **Open in QC** button. Nothing opens by itself, and
the notice doesn't take the keyboard from Cubase. It stays until a button is pressed; a newer export
takes its place. One notice per export, also for a cue exported again; renaming files brings none
(`export_notice.py`, `ExportWatch` in `cue_colors.py`).

**Check Last Export in QC** in the menu, or MetaGrid (`/qc`), opens the newest `Mix/Prep` export
in DS QC (2.0.6 or later) at any time: the `00_2MIX` as the reference, the newest version of
everything else as stems. It has no keyboard shortcut (Dmitry wants buttons for it); Settings ›
Keyboard Shortcuts… can give it one. Mixes in `Mixdown` folders don't count here: they have no stems
to check. DS QC's own **Open Last Export** button asks for the same, and shows the cue's name from
`/last-stems`.

## Find a Sound (which cues play it)

⌃⌥⇧F, menu bar → **Find a Sound…**, or MetaGrid (`/sound`): a small window opens over Cubase with
the cursor in its search box. Type part of a track's name, an instrument or a cue (`propheeet`,
`vln sus`, `1m13 pad`; every word must match) and it lists each matching track with the cues it
plays in and for how long, the open film first, then the others. ↑ ↓ choose a cue; Return or a
double click opens it on the Sounds page of DS Scoring. Esc, the shortcut again or a click outside
closes it and you're back in Cubase. The last search stays, selected, so typing replaces it.

**The selected track.** Select a track in Cubase and press the shortcut: the window opens with that
track already searched for (without its copy number or "(D)" when no cue has the full name).
If the selection hasn't changed since last time, the last search is still there. The name comes from
`cubase_track_bridge.js`, a Cubase MIDI Remote script, over the IAC bus **DS Bridge**, and stays on
this Mac. To install it, copy it to `~/Documents/Steinberg/Cubase/MIDI Remote/Driver
Scripts/Local/DSScoring/TrackBridge/DSScoring_TrackBridge.js`, then reload the scripts in Cubase's
MIDI Remote Manager (or restart Cubase). The log says `[bridge] Cubase sends the selected track`
the first time a name arrives. Without it the window works as before.

The data is DS Scoring's (Sounds › In cues), read through the Worker's `/monitor-sounds` with
`DS_MONITOR_SECRET` each time the window opens. A copy in `~/Library/Caches/ds-monitor/sounds.json`
makes it searchable at once, and offline. Only cues whose full track XML has been imported can be
found; the line at the bottom says how many that is. Code: `sound_find.py`, `sound_window.py`.

## Track presets: tag and file from one prompt

Save a track preset in Cubase as usual (right-click › Save Track Preset), straight into the
folder Cubase opens (`Instrument/`): type a name, Return. A few seconds later DS Monitor asks:

- **Save under:** Project or Developer, and which folder (your `PROJECTS` and `DEVELOPERS`
  folders; type a name for a new one). If you saved a cue in the last 4 hours, it's that film,
  else the developer a plugin points to (SINE Player → OT; presets of that plugin already in one
  developer folder), else you pick. Kontakt and other shared players never guess.
- **Tags**, written into the preset exactly where MediaBay keeps them, so MediaBay shows them as
  if typed there: Project and Cue (the cue's project name, filled in), Category, Sub Category,
  Style, Sub Style, Character, Comment, Rating, plus Author. The lists offer the values your
  presets already use (Synth Pad, Synth Comp, Soundtrack|Science Fiction …); type a new one freely.

**Save** (Return) writes the tags and moves the preset into the folder. **Skip** (Esc) writes only
Author and leaves it where Cubase saved it.

Saved straight into a film or developer folder: same prompt, tags only (the folder decides).
For a film folder, Skip still writes Author, Project, and the Cue when it's the film you're
working on. The project name for a folder is what its presets already say (HG → Holiguards);
folders with none yet use `preset_projects` in `~/.ds-monitor-config.json`, then the built-in
names (OM → Огненный мальчик, Led → Лёд, Kollektor → Collector, Bratstvo → Братство,
KOLA → Superdeep), then the folder name.

Without asking:
- **Saved over an existing preset** (same name, track changed): the tags it had and lost are
  put back. Tags changed in MediaBay are left as they are.
- **Moved or renamed in Finder:** the index follows.
- **Presets found at start-up** (the first run, or saved while DS Monitor was off) are indexed only.

Only the tag block at the end of the file is ever rewritten (via a temporary file, then swapped
in); the track and its plugins' saved state are copied byte for byte. The index of all presets
(type, track name, instrument, insert effects, tags) is `~/Library/Caches/ds-monitor/track-presets.json`.

**In DS Scoring:** the index goes to the app's **Sounds** page (search every tag, cue, plugin and
insert effect; filter by project, category, instrument, author, effect, rating). `preset_sync.py`
sends it through the Worker's `/monitor-presets` with `DS_MONITOR_SECRET`: everything on start-up,
then only what changed.

Command line: `python3 trackpreset.py show FILE` prints a preset's tags, instrument and effects;
`python3 trackpreset.py tag FILE Comment="Dark pad" Rating=4` writes tags (`Field=` removes one).
Folder setting: `"track_presets"` in `~/.ds-monitor-config.json` (default
`~/Library/Application Support/Steinberg/Track Presets`). Code: `trackpreset.py` (file format,
library rules), `preset_watch.py` (watching, prompt answers), `preset_window.py` (the prompt).

## Routing and Sort: one panel, two tabs (2026-12-10)

Check Routing, Fix Outputs and Sort into Folders share one floating panel
(`organise_window.py`) with a **Routing | Sort** switch in its title bar; each tab's label
carries its count (`Routing 5`, `Routing ✓`, `Sort 9`). Both tabs work alike: tick list
(click, drag, shift-click, a heading, ↑ ↓ space, ⌘A), the run button on the left becomes Stop
while paused, status line above, Rescan / Check Again and Done on the right. It opens on
Routing when there are routing issues, else on Sort. A check of another cue clears the
other tab. After **Fix Outputs** changes something, the panel moves to Sort and its Rescan
becomes **Save & Rescan**: Cubase's own File › Save over the DS Commands remote (CC 6, no
keystroke), then the saved file is read again and the routing checked again. If Cubase
doesn't save (the remote predates CC 6), it says so: save by hand, then Rescan.

## Quiet routing check on every save (2026-12-25)

Cubase sometimes drops a track's output to Stereo Out by itself. After every save of a cue
(Cmd+S; backups and Auto Saves don't count) DS Monitor checks its routing, from the `.cpr` alone,
and keeps the result. **Nothing is shown while writing**: no window, notification, icon change or
Recent line. When you turn to delivery, menu bar › **Routing by Cue** lists the film's cues
("2m17 …: 1 to fix, 2 to check"). Choosing the cue open in Cubase opens the usual Routing tab with
**Fix Outputs**; another cue shows its list only, since fixing works on the open project. A cue
saved since its last check is checked again first.

**When you open a cue** with something routed wrong, its list comes up by itself, in front of Cubase
but without taking the keyboard. A cue with nothing certain to fix shows nothing. **Don't Warn
Again** in that window keeps the listed ones from coming up on opening (Check Routing still lists
them; kept in `~/.ds-monitor-routing-ok.json`). It reads the project as last saved.
The file is looked for by name in the watched folders, not through Spotlight, which doesn't index
`~/Documents` on this Mac (`find_project.py`). A cue that couldn't be checked is in the log: "not
checked on opening".

**Wrong stem** (2026-12-29, `stem_check.py`). 2m20 had two string tracks going to synth percussion
delays, 3m39 the whole string group to Stereo Out. What a track is comes from the template (a track
of that name), else the words in its name, else the film's other cues, else its folder; when its
output is another family's, it's listed, and Fix Outputs suggests a section of its own family. An
acoustic instrument in the synth pads, arps, leads or FX is only asked about ("Check these"), and
only certain slips that put a track in the wrong stem or out of the mix bring up the window on opening
(straight to 00_2MIX is only listed: such tracks are exported on their own).
Group channels are compared with the template's own outputs and are fixed by hand.

**Sends** (2026-12-30, `track_sends.py`). 2m27's VP Cello Solo went to the right group, but two of its
sends went to the woodwinds' delay and reverb. An active send into another family's section is now
listed and brings up the window on opening; one into another section of the same family (07g → 07h) is
only listed under "Check these". Sends that are off, Sketch tracks, and sends into 00_2MIX, 10_ORCH RVB,
15b_ABLETON or an effect without a number are left alone. Sends are fixed by hand: Fix Outputs only
changes outputs.

**Picking a group** (2026-12-29): click a row's group (or **Group for ticked rows…**) and type a few
letters from anywhere in its name ("pads low", "vln hall"); ↑ ↓ and Return, or a click, choose. The
likely groups come first, then every group and FX channel of the project (`group_picker.py`).

**Check these.** Doubles `(D)`, raw takes (`Audio 01`, names with a date) and hidden tracks are
listed last and not ticked, in Check Routing too: they may be leftovers. Nothing is left out. A
track's mute button can't be read from the `.cpr` yet, so a muted track is listed like any other.

It only reads the project: once per save, 10 seconds after the last write, in a process of its own
that macOS runs as background work (`taskpolicy -b`). The log has what each check cost
(`grep "\[quiet\]" ~/Library/Logs/ds-monitor.log`: seconds, processor time, memory). Results are in
`~/Library/Caches/ds-monitor/quiet-routing/`. Off: Settings › **Check Routing Quietly on Save**
(`"quiet_routing": false`). Code: `routing_check.py`, which Check Routing uses as well.

## Sort into Folders (after importing tracks)

**In use | Everything** (2026-12-23), on both tabs: they open on the tracks in use, enabled and
holding MIDI or audio; **Everything** adds the rest, marked "empty" or "disabled" in Sort. Each
side shows its count; the tab labels count tracks in use. Rescan keeps the side you're on. All of
it is read from the saved `.cpr`, no XML export needed (`folder_plan.py`): a track's event list
starts with how many parts and regions it has (`_events`; muted ones and other track versions
count), and the attribute `noit` (stored backwards) is 1 on a disabled track, 0 or absent
otherwise. Checked on 33 Days cues against their exports and a screenshot (1m09: MIDI 01, Ziggy
Saw and Kontakt 8 03 greyed out). For Routing, where only some copies of a name are in use, only
their outputs count (`used_records`). When several loose tracks share a name and only some of
them move (three PRIM Oboe, one used), the right one is picked by its place in the list; if they
aren't all on screen, none is touched.

Loose tracks are looked for everywhere outside the folders, also above the last one: 1m09 keeps
Input/Output at the very bottom, and Sort used to see nothing above it.

Imported tracks land below the template's folders. When you're done working on them
(deleting, renaming, re-routing), **save**, then menu bar → **Sort into Folders…**. DS
Monitor reads the saved `.cpr` of the project Cubase has open and opens a panel with the
loose tracks under the folders they'd go to, all ticked, and the ones staying put (Stereo
Out, no group) at the end. Untick what should stay (click, drag, shift-click, a folder
heading for all of its tracks, ↑ ↓ space, ⌘A / ⇧⌘A), then **Sort**. Tracks that didn't
move turn orange (hover for why). **Rescan** rebuilds the list from the saved file
(**Save & Rescan** after Fix Outputs). `sort_window.py`, the Sort tab of the Routing and Sort panel.

Where a track goes comes from its output (`folder_plan.py`): every group channel of the
template sits inside its folder, so `12m_SYNTH PADS HIGH DRY` means SYNTHETICS & DESIGN ›
SYNTH PAD & LEAD, `06a_PIANO DRY` means HARP & PIANO › PIANO. A family bus
(`13_BAND ALL`) goes to that family's folder (BAND). A cue that keeps the channels of many
families in one folder (2m16, 2m17: GROUPS/FX/STEMS › Group › FX Channels) uses the template's
section folders instead. If the template has a track of the
same name in exactly one subfolder of that folder, it goes there. Tracks to Stereo Out, to
nothing, or to a family with no folder (`14_ETHNIC ALL`) stay. Tracks already inside a
folder are listed too when their output belongs to another top folder (family) and the
template doesn't keep a track of that name in that folder: a new audio track made in PERC ›
ORCHESTRAL › CINEPERC and sent to 06a_PIANO DRY goes to HARP & PIANO › PIANO ("06a_PIANO DRY ·
from CINEPERC"). Template tracks where the template keeps them are never moved, and a track in
a library folder of its own family (PERC › ETHNIC PERC › DMG 2 sending to PERC › ORCHESTRAL's
groups) stays. Only the template's folder layout is used, not its routing. Sort opens that
folder, hides its other tracks for the moment and drags the track across (2026-12-11: worked
on 4m42, Piano Plucky and Piano Gongs from CINEPERC to PIANO).
`python3 folder_plan.py --why` (the open project) shows the plan. Command line:
`python3 folder_plan.py "/path/to/cue.cpr"` prints the plan.

How it moves them (`folder_sort.py`), for each folder (and, for tracks already inside a
folder, each folder they come from):
- **On screen together.** It folds every folder, opens the target folder's parents (and the
  folder the tracks come from), and hides for the moment everything else directly in those
  open folders: other loose tracks, the target's own instruments, all but its first group/FX
  channel, and the tracks and channels of every folder opened above (4m42: opening CINEPERC
  opens ORCHESTRAL, whose ~45 channels pushed HARP & PIANO off screen). So the target's row,
  its first channel and the tracks to move fit however many are waiting (4m41: 68); if they
  still don't, it moves them in halves, quarters …
- **Hidden in the saved file.** Showing a folder by name in Cubase also brings back what was
  hidden inside it. A project saved with the hide-disabled preset on has its channels and
  disabled tracks marked hidden, so these are hidden again by name too. Only names that were
  shown in the saved file are shown again afterwards.
- **Always above the channels.** It clicks the tracks (⌘-click for more) and drops them on the
  upper part of the first channel's row, so they land after the folder's instruments and
  before its groups and FX. If that row isn't on screen, the tracks are left where they are,
  orange, with the reason: never at the folder's end, below the channels. Then it reads the
  list again to check.
- **Mouse and Stop.** Moving the mouse pauses it (a drag in progress is let go where it
  began, so nothing moves; the batch is redone once the mouse rests; Stop on the panel ends
  it), and it stops if the project closes. It never types into Cubase. Find Track/Channel was
  considered and left out: it doesn't hide anything, doesn't reliably scroll to the track,
  and needs a key command.

**The ending, always the same** (also after Stop or an error): what was hidden for a turn is
shown again; every folder folded; open again: the folders holding tracks in use (enabled, with
MIDI or audio, read from the saved project), plus every folder tracks went to, with their
parents. Disabled tracks
and group and FX channels are hidden (the filter comes from Dmitry's presets in
`fixtures/ple`). Then the folders that stay closed
are shown again (Cubase's disabled filter also takes a folder whose tracks are all disabled,
4m42: WW); open folders are never shown by name, since that would bring back what is hidden inside.
Presets know folders by name only: a closed folder that shares its name with an open one (1m09:
ENSEMBLE in WW, BRASS and STRINGS) isn't shown again, so if all its tracks are disabled it stays
hidden; if it has enabled tracks it opens with its namesake. After a sort the panel drops the
moved tracks until the project is saved again.
These four steps (Fold All, Open, Show = hide inactive, Select = show those folders) come from
one preset write: Cubase reads a preset when its command arrives, and a file rewritten while
commands were still queued gave the wrong view on 1,846 tracks. The result is read on screen
(folders tracks went to must be open, no group/FX channel or disabled track shown) and the same commands are
re-sent, slower, up to three times; if it's still wrong the result says so. Dmitry's view
macros show everything again.

Folding and opening go through Cubase commands, not keystrokes (`cubase_commands.py`,
idea from Studio Connect): a Generic Remote of its own maps CC 1–4 on MIDI channel 16 of
the IAC bus **DS Commands** to four Project Logical Editor presets, `DS Sort - Fold All /
Open / Show / Select`. DS Monitor rewrites those presets before running them. Cubase runs a
preset from its binary part only, so `ple_binary.py` writes that (checked against presets
Cubase wrote). It leaves Key Commands, macros, MetaGrid and the other remotes alone.

One-time setup (done 2026-12-01):
1. Audio MIDI Setup › IAC Driver: a bus named `DS Commands`.
2. Cubase › Studio Setup › MIDI Port Setup: untick *In 'All MIDI Inputs'* for
   `IAC Driver DS Commands` (otherwise the CCs reach record-armed tracks).
3. `python3 cubase_commands.py --install` writes the presets and
   `DS Monitor Commands (Generic Remote).xml`; Studio Setup › + › Generic Remote › Import
   that file, MIDI Input `DS Commands`, Output Not Connected.
4. Restart Cubase (it lists preset files at startup; their contents can change later).
5. (2026-12-10, for fixing outputs) `python3 cubase_commands.py` writes the remote file again
   with CC 5 = the Cubase command on ⌥E (read from `Key Commands.xml`, which is only read:
   *Edit Channel Settings*); Studio Setup › the DS Monitor Generic Remote › **Import** it again.
   Routing fixes then open Channel Settings without a keystroke; until then they send ⌥E.
6. (2026-12-10, for Save & Rescan) the same command also puts CC 6 = the command on ⌘S
   (*File › Save*) in the remote file: **Import** it once more.

## Fix Outputs (from Check Routing)

Check Routing's result window suggests, for each track it flags, the output it should have
(`routing_fix.py`): into a SUM / RVB / FX → that section's DRY; Stereo Out or nothing → the
group of the template's track of that name; straight into a family bus → the template's
group if it's in that family, else a menu of that family's sections to pick from. Tracks
with a suggestion are ticked; picking from a menu ticks that row. Same-named tracks going to
different groups say "fix by hand" (selecting by name would pick all of them). Sends are
never touched.

**Fix N Outputs** changes them in Cubase one after another (`routing_apply.py`), through each
track's Channel Settings: select the track by name and open its Channel Settings with
Cubase's own Edit Channel Settings command (CC 5 of the DS Commands remote; ⌥E only if that
isn't set up), check the window names the track and its output still shows what Check
Routing saw, click the output field, click the routing list's search box, type the group,
Return once it's the only entry left, read the field back, close the window with the same
command. A track already on its target counts as done; one that doesn't go through is tried
once more, then turns orange with the reason, and the run goes on. Moving the mouse pauses it
(the panel's button turns into Stop; once the mouse rests it redoes that track); no open
project stops it. Then save in Cubase and **Check Again**.
Cubase's Undo takes a change back. One track from Terminal:
`python3 routing_apply.py "Track" "12m_SYNTH PADS HIGH DRY" --now "Stereo Out"`.

## Cue stages from your work

**First save → Writing.** Saving a cue's project in Cubase (`1m09 Behind The Glass.cpr`, or any
`.cpr` inside a `1m09` folder) moves that cue from **Spotting** to **Writing** in DS Scoring.

**Review mix → Composed.** When a review mix is published (a mixdown named exactly like the cue,
`1m09 Behind The Glass V1.1.wav`, see Mixdown publishing below), the cue moves from **Spotting** or
**Writing** to **Composed**. A revision puts the cue back to Writing in DS Scoring, so the next
review mix makes it Composed again. Production versions ("1m02 City Pulse - NO SAX") and mixes held
back by the BWF check don't count.

Both come with a Mac notification ("1m09 Behind The Glass → Composed"). Stages only move forward:
a cue already further along, or set by hand, is never changed. In a series, keep cues under
`EP01`-style folders: cue numbers repeat across episodes, and a number shared by several cues with
no episode folder is left alone (the log says so). Cubase backups (`-01.cpr`) and Auto Saves don't
count. It goes through the Worker's `/monitor-cue-event` with `DS_MONITOR_SECRET`, the same secret
the mixdown publisher uses, so nothing new needs setting up.

**Stems exported → Mixing.** DS Scoring does this one itself: once a cue's Dropbox `Mix/Prep`
folder holds its `00_2MIX.wav` and no file has arrived for 2 minutes, the cue moves to **Mixing**
(checked every 5 minutes). After you set a cue back, only a newly exported `00_2MIX` moves it again.

## Folder colors by stage

Each cue's folder in `PROJECTS` carries a Finder tag with its DS Scoring stage, in the same color:

| Stage | Finder |
|---|---|
| Spotting | no color |
| Writing | gray |
| Composed | blue |
| Orchestrated | red |
| Recorded | purple |
| Mixing | orange |
| Delivered | green |

DS Monitor asks DS Scoring every 10 seconds whether a cue changed (`/monitor-stages?version=1`, with
`DS_MONITOR_SECRET`), fetches the stages when one did, and changes only the folders that differ, so colors catch up after the Mac was off. The director's status is
never shown. Your own tags stay; only these stage tags are added or replaced, and one removed
by hand comes back within half an hour. Cues in Spotting and omitted ones have no stage tag. Completed and cancelled
projects are left alone. A project's folder is found by its Cubase folder name or title in DS
Scoring, spelled the same. Turn it off with `"cue_folder_colors": false` in
`~/.ds-monitor-config.json`.

### Main folders

The folders that hold the cue folders always have their stage's color, even when empty:

| Folder | Color |
|---|---|
| `Film Score` or `Scoring` in the project's `PROJECTS` folder, `Scoring` in Dropbox | blue (Composed) |
| `Orchestration` and its `Prep`, `Deliveries` and `Copyist` | red (Orchestrated) |
| `Rec Prep` | purple (Recorded) |
| `Mix` and its `Prep` and `Deliveries` | orange (Mixing) |
| `Delivery` | green (Delivered) |

The color replaces a plain Finder color (Red, Blue…) on these folders; other tags stay. Folders that
match no stage (`Documents`, `Pitch`, `Pre-Production`, `Video Exports`…) are left alone. The two off
switches below apply here too.

### Dropbox cue folders

In a project's Dropbox folder a color means the files are there. An empty cue folder keeps the look
it has; once files are in and nothing has changed for 30 seconds, it gets its color:

| Folder | Color when filled |
|---|---|
| `Scoring` | the cue's current stage, same as its folder in `PROJECTS` |
| `Orchestration/Prep`, `Orchestration/Deliveries` | red (Orchestrated) |
| `Rec Prep` | purple (Recorded) |
| `Mix/Prep`, `Mix/Deliveries` | orange (Mixing) |
| `Delivery` | green (Delivered) |

- `Mix/Prep` also needs the `00_2MIX` file, and the cue must have reached Mixing in DS Scoring.
  A cue you send back loses the color until the new files are in.
- Hidden and empty files, `Prev Versions`, `peaks` and files named after another cue don't count.
- The color replaces the one DS Blueprint gives a new folder. Your other tags stay.
- Online-only files are never opened, so nothing is downloaded.
- Dropbox syncs Finder tags, so people you share a folder with may see these.

When an export in `Mix/Prep` is finished on this Mac (30 quiet seconds, no program has a
file open for writing, and every WAV's header gives its real size), DS Monitor also tells DS Scoring
(`/monitor-mix-prep`). DS Scoring moves the cue to Mixing as soon as Dropbox holds every one of
those files at the same size, usually about a minute after the export. Its own 5-minute check stays as a
backup, for exports from another computer or while DS Monitor is off.

Turn off only this part with `"dropbox_folder_colors": false` (exports then wait for the 5-minute check).

## Video previews to Dropbox

In Cubase's **Export Video** dialog, set **File Path** to a folder named
`Video Exports` directly inside the film's local project folder, for example
`Documents/PROJECTS/33 Days/Video Exports`. Keep the cue number, title, and
optional version in the MP4 filename (`1m09 Behind The Glass V1.1.mp4`).

DS Monitor waits until the MP4 stops changing, Cubase closes it, and its audio
stream can be read. It then moves the completed file to the matching cue folder
in local Dropbox. Dropbox performs the upload. If the cue folder does not exist,
Monitor creates it; projects with `EP01`-style episode folders keep that layout.
The temporary render and its WAV stay outside Dropbox, and the completed MP4 is
removed from `Video Exports` by the move. On this Mac, the project and Dropbox
folders share a volume, so the move is atomic.

Each new completed export replaces a video with the same filename and removes
previous MP4/MOV/M4V versions with the same cue number in that cue folder.
The new video is moved successfully before older versions are removed. Audio
files and unrelated files are retained. Version numbers do not determine which
video wins: the most recently published export becomes the current preview.

The MP4 stays local in the Dropbox folder while Dropbox uploads it. Once Dropbox
shows it as synced, use Finder's **Make online-only** on that MP4 if you want to
free the local space. DS Monitor does not evict files from Dropbox automatically.

If the project, filename, or destination is ambiguous, Monitor leaves the MP4 in
`Video Exports` and records the reason in `~/Library/Logs/ds-monitor.log`. The same is true
when publishing fails. A matching WAV in the cue's Cubase
`Mixdown` folder is skipped while the video render is active; ordinary audio
bounces are published as below.

## Mixdown publishing

Only review-ready mixes reach Dropbox. A WAV exported to a Cubase `Mixdown`
folder is copied into the project's local Dropbox cue folder (and synced by the
Dropbox app) only when its name, minus version and timecode, is exactly
`{cue} {title}` of a cue in DS Scoring:

- `1m02 City Pulse V1.1 01.01.57.22.wav` → `Scoring/1m02 City Pulse/`
- first export of a cue with no folder yet → the folder is created
  (`Scoring/EPxx/` in projects laid out by episode)
- cue folder still named after an old title → goes into that folder; the log
  suggests renaming it
- `1m02 City Pulse - NO SAX.wav` → stays local (production version)

Cue titles come from the Worker's `/monitor-cues`, which needs
`DS_MONITOR_SECRET` in the LaunchAgent plist (the Worker's `MONITOR_SECRET`).
Without it, or when the Worker can't be reached, the name must instead match an
existing cue folder under `Scoring/` exactly, and nothing is created.

A skipped WAV is rechecked every minute for 14 days (list kept in
`~/Library/Caches/ds-monitor/mixdown-waiting.json`), so it publishes as soon as
its cue is added to DS Scoring, without exporting again. WAVs already in the
cue folder move to `Prev Versions/` first. There is no size limit. Monitor
waits until the export is really finished — unchanged, header sizes written,
and no longer open in Cubase — and copies again if the file changes later. The
log says why any WAV was not published. The original stays in `Mixdown`.

### BWF timestamp check

Before a review mix is published, `bwf_check.py` compares its Broadcast Wave
stamp (bext TimeReference) with the timecode at the end of the filename, at the
project's frame rate (exact 24000/1001 maths for 23.976). Export from bar 1 with
**Insert Broadcast Wave Chunk** on and **Use this Timecode** off; at 48 kHz /
23.976 one frame is 2,002 samples, so `03.14.54.19` must read 561,911,350.
Results go to the log as `[bwf] PASS/WARN/FAIL` with the reason: no BWF chunk,
stamped 00:00:00:00, not on a frame boundary (+N samples), or off by N samples /
seconds / frames. A name without a timecode is a WARN. Production versions
aren't checked.

It also flags a mix that is effectively silent (peak below −90 dBFS, from the
bext true-peak field when Cubase fills it, otherwise by scanning the samples).

A FAIL or a silent mix shows as a Mac notification and a Telegram message from
the DS Scoring bot (through the Worker's `/monitor-notify`, with
`DS_MONITOR_SECRET`; the bot token stays in the Worker). `"bwf_check"` in
`~/.ds-monitor-config.json` sets what a FAIL does, read for every export:

- `"warn"` (default): publish anyway, log and alert
- `"block"`: don't publish; the WAV goes on the waiting list with the reason
  and a corrected re-export publishes normally
- `"off"`: no check

A silent mix or a missing timecode never blocks.

Once an export has failed (or was silent), the next export of the same cue that
passes and publishes sends one confirmation ("✅ 3m37 Help Us: BWF stamp OK now
(03:14:54:19), published"), even as a new version. Other passing exports stay
quiet. Open alerts are kept in `~/Library/Caches/ds-monitor/mixdown-bwf-alerts.json`
for 14 days.

The frame rate is automatic: Cubase writes the project's rate into each
export's iXML chunk (keep **Insert iXML Chunk** on), so the check uses the
rate of the project the file came from. Exports without iXML fall back to the
project's frame rate in DS Scoring (via `/monitor-cues`), then 23.976 with a
log line. If the iXML and DS Scoring disagree, the mix still publishes and the
alert says so ("Cubase project is 25 fps but DS Scoring says 24"), since one of
them is set wrong. Drop-frame timecode is a WARN (only non-drop is checked).
Check files by hand: `python3 bwf_check.py "/path/to/Mixdown"` (`--fps 25`
sets the fallback for files without iXML).

## Conform to New Cut (a new picture cut, without exporting again)

Menu › **Conform to New Cut…** opens a page (`conform.py`, on this Mac only) that finds each cue in
a new cut and makes copies of its stems with the new start time. Needs numpy (`python3 -m pip
install numpy`) and ffmpeg.

1. **Files.** The old cuts the music was written to, the new cut, each with its no-music WAV, the
   cue list (from DS Scoring, or a CSV with Cue, Title, In, Out) and the stems folder (`Mix/Prep`).
2. **Timecode.** Three frames of every film are shown and you type their burnt-in timecode. All
   three must give one start, and agree with a timecode in the file if it has one.
   For the new cut you also type where the finished film starts, because an export's burnt-in
   numbers can start at another hour. The two may differ only by whole hours.
3. **Cues.** Every frame of a cue is compared with the new cut, at the best offset found anywhere in
   it and at the frames either side. The sound is searched through the whole film separately. Both
   must give the same frame. The span checked runs to the out time or the end of the stems,
   whichever is later.
4. **Approve.** Old and new first and last frames side by side. You type how many WAVs you exported.
5. **Copies** go in a new folder with `Report.txt` and `Files.csv`. After you've checked some in
   Cubase, a button gives DS Scoring the new times (only where its old times are still the same).

**Held** cues say why and can't be approved: length changed inside the cue, sound and picture
disagree, same scene twice, cues out of order, a missing `00_2MIX`, mixed versions, different
lengths, a file without a stamp, a stamp that isn't the filename's timecode. **Your decision**: the
start is certain but shots were changed inside, or there was too little sound to compare; approve by
typing the new timecode.

A missing stem can't be seen from the folder alone, which is why the page asks for the number.

**What changes in a file** (`conform_files.py`): a copy starts as Cubase's file byte for byte. Only
bext `TimeReference`, iXML `BWF_TIME_REFERENCE_HIGH/LOW`, iXML `MediaStartTime` and the timecode in
the filename are overwritten. File size, chunk order and chunk sizes stay the same; if the new
seconds have more or fewer digits, the tabs in front of that line take the difference. Expected:
48 kHz / 24-bit WAV with bext and iXML (Insert Broadcast Wave Chunk and Insert iXML Chunk on).
RF64, drop-frame, or an old time anywhere else in the headers is refused.

Then every copy is reopened: compared byte by byte with the original, audio hash, `bwf_check.py`,
the iXML parsed as XML, and read by ffmpeg and macOS (`afinfo`). A cue's folder appears only if all
its files pass. Not tested in Pro Tools.

Matching is in `conform_match.py`. Tests: `test_conform*.py` (made-up films, wrong inputs included).

### After a save: do the cue's times agree?

A cue moved by hand has its new start in four places: the project's start time, the timecode in the
Cue marker's name, the frame the new video shows at bar 1, and DS Scoring's New cut list. Two minutes
after the last save of a cue on that list, `conform_check.py` compares them in the saved `.cpr`, and
**a notification comes only when they differ**, once per difference. It only reads; nothing opens.

- Nothing is said about a cue still on the old cut, one whose start and marker both haven't been
  moved yet, or one whose start is still a whole hour (used to find the place in the film).
- The video's own hour isn't in its file, so its cut is compared within the hour. A cut made by hand
  sits up to a frame off, so one frame there isn't reported; start, marker and list are exact.
- When only the list differs, the text says so: a time set by eye stands.
- What can't be read for certain (two different timecodes in marker names, for example) is left out.

**After a stem export** in Mix/Prep has finished (the same moment as the export notice), the start
stamped in every WAV is compared with the file names, the project as last saved and the list. This is
the last look before the stems are used, so it also speaks up when the notice after the save was
missed, and it compares stamps and names for cues that aren't on a list. Only headers are read, and
never of an online-only file. A single WAV that differs from the others is named.

It needs the Worker to send `new_in` and `old_in` with `/monitor-conform`; until then only
stamps and names are compared. By hand: `python3 conform_check.py cue.cpr 02:00:19:04 [old in]`, or
with a cue's Mix/Prep folder instead of the project. Tests: `test_conform_check.py`.

## Cubase XML exports: slimmed automatically

Export each cue version as a **full** track XML: select all tracks, then
File → Export → Selected Tracks, named like the `.cpr` (`2m29 The Gift V2.xml`).
These run to ~250 MB, almost all plugin state and controller data.

When one appears in a watched folder, DS Monitor (`xml_slim.py`) reads it piece by
piece and writes a slim file of ~100 KB **under the same name**, then deletes the
original. The slim file keeps:

- every marker, copied unchanged and tagged with its marker track (`ds_track="Cue"`)
- the project tempo map and time signatures (audio files' own tempo maps are
  renamed `xMTempoEvent` so the importer ignores them)
- every MIDI/instrument track: name, parts and notes, with mute flags
  (`<ds_tracks>` JSON). Audio tracks keep only their regions (no audio data), so
  DS Scoring can show an instrument as used without counting playing time;
  disabled tracks are never in Cubase's export.

It also reads the project's `.cpr` (same name next to the XML, else the newest `.cpr`
in that folder) with `cpr_routing.py` and adds each track's **output group**
(`12l_SYNTH PADS LOW DRY`) so DS Scoring can name instruments by section, including
tracks added by hand without a track preset. Read-only; the `.cpr` format is
undocumented, so if it can't be read the slim file just has no groups.
Check one project: `python3 cpr_routing.py "/path/project.cpr"`.

Each track and marker also says whether its positions are in ticks (musical time) or in
seconds (linear time, the clock icon in Cubase): `"u"` on tracks, `ds_u` on markers, `t` or
`s`. DS Scoring needs it to work out a cue's length and playing times.

**Routing check.** Every export is checked for routing slips among the tracks that play:
two tracks with the same name going to different groups, outputs into a SUM/RVB/reverb
channel instead of a section group, and music tracks with no group. They show as a Mac
notification, in the log, and in DS Scoring's import dialog.

To check *before* exporting, save in Cubase (Cmd+S) and choose **Check Routing** in the
DS Monitor menu. It checks the project open in Cubase (the last saved one only when none is
open), and reads it again if a save lands meanwhile; Rescan follows the open project too, and Fix
Outputs refuses to run in another cue. It compares the saved project with the template (default
`~/Library/Preferences/Cubase 15/Project Templates/Orchestral_v16 Colors.cpr`, or
`"routing_template"` in `~/.ds-monitor-config.json`) and reports slips only in tracks added
or re-routed since the template, including tracks now going straight to Stereo Out. It opens on
the tracks in use (enabled, holding MIDI or audio), read from the saved project itself;
**Everything** adds slips on empty and disabled ones. The result
shows in the menu under Check Routing (OK, or each issue on its own line) and in the log with
how long each step took; a Mac notification too when macOS allows them. The template's routing is cached in
`~/Library/Caches/ds-monitor/template-routing.json` until the template file changes.

The original is deleted only after all of these hold: the file is a complete Cubase
export (every tag closed), no process has it open, it didn't change during
conversion, and the slim file reads back with the same markers, tracks, parts and
notes. Otherwise it is left untouched and checked again every 15 s (up to 20
times); the log says why. Other XML files (not Cubase exports) are pushed as before,
unchanged. The slim file is what goes to DS Scoring's `pending_imports`.

Orchestration assistant for Cubase. Watches `~/Documents/projects` for CPR saves, extracts active MIDI tracks, and runs them through Claude for orchestration feedback.

## Takes auto-import

Recorded takes from a session land in the cue's Cubase project, ready to import as one Track
Archive (vault: `10 Projects/DS Scoring/Takes Auto-Import - Spec`).

1. A Musiversal "Session Files Are Ready" email arrives; DS Scoring's Worker finds the cue (or
   theme) and the bot says *Flute takes ready: 1m02 City Pulse … download the zip into Dropbox ›
   Takes Inbox*.
2. Download the zip (Musiversal needs your login). That's all: DS Monitor also watches
   `~/Downloads` for Musiversal zips (or the folder Safari makes when it unzips one), touching only
   ones that match a waiting delivery. You can still drop it into
   `~/Library/CloudStorage/Dropbox-Personal/Takes Inbox/` instead. If macOS blocks DS Monitor from
   Downloads, the bot says so: allow python3 under System Settings › Privacy & Security › Files and
   Folders. `"takes_downloads": false` in the config turns this off.
3. Within about a minute of Dropbox finishing, `take_importer.py` matches the zip's name
   (`<date>-<session no>-<song>-<player>-<instrument>.zip`) to the delivery and files it in
   `<cue project>/Audio/Takes/<Instrument> - <Player> <date>/`:
   - `_original/`: the files exactly as delivered (zips inside zips are unpacked);
   - working copies `1m02 Flute Yuri Villar T01.wav` … numbered as the player numbered them (Take 17 →
     T17), a comp if the player sent one (any name with "comp"), and Musiversal's `_1` files as a
     second take set (two sets: `1m02 Flute 1 …` / `1m02 Flute 2 …`);
   - each working copy stamped with the cue's bar-1 timecode (from the Cue marker of the cue's
     latest XML export, else the review mixdown's name);
   - `<cue> <Instrument> <Player> takes.xml`: one track per take set ("Flute – Yuri Villar", or
     "Flute 1 / Flute 2 – …"), comp on the first lane, every take on its own lane at bar 1; the comp
     plays, else the latest take; output to the family's melody/player DRY group of the template;
   - `delivery.json`: names, sizes, SHA-256 of the originals, how each take was placed.
4. The bot says *Flute takes in …* with the archive's path. In Cubase: File › Import › Track
   Archive → tick the track · **Import Position: Absolute Position** · untick **Copy to Active
   Project Folder**.

**Takes from anywhere (not Musiversal):** send the bot `/rec 1m02 Cello Anna Petrova` first, then drop
the zip **or folder** into the Takes Inbox, named anything. It goes to the waiting `/rec` (with
several waiting, to the one whose cue number is in the name; otherwise the bot asks). A Musiversal
zip never goes to a `/rec`.

Placement needs no audio analysis: a take as long as one of the cue's guides (`Guides/`, or
`Scores/` for older cues; −1.0 s … +2.0 s) was bounced from the session start, so it starts at
bar 1. Takes that match no guide are still put at bar 1, marked "position unknown", and the
message says so. The zip moves to `Takes Inbox/_done` (or `_failed`, with the reason on
Telegram); nothing is ever overwritten or deleted. Archives under `Audio/Takes` are ignored by
the XML watcher.

Output buses follow the orchestral template: woodwinds → `01a_WW MELODY DRY`, brass → `02a_BRS MELODY
DRY`, solo strings → `07g_STR CHAMBER MELODY DRY`, harp `05a_HARP DRY`, piano `06a_PIANO DRY`, choir
`08a_CHOIR MELODY DRY`, lead/backing vocals `13f_VOX LEAD DRY` / `13g_VOX BGV DRY`, guitars, bass guitar,
kit and keys their 13 groups; anything else keeps Cubase's default output.

Settings (optional) in `~/.ds-monitor-config.json`: `takes_inbox`, `takes_length_tolerance`
(`[-1.0, 2.0]`), `takes_buses` (`{"oboe": "01b_WW HIGH LONGS DRY"}`: exact instrument → bus, wins over
the template rule), `takes_preproduction_folder` (where theme projects live).

## Setup

```bash
cd ds-monitor
pip install -r requirements.txt
export ANTHROPIC_API_KEY=sk-ant-...
python monitor.py
```

## How it works

1. Save any `.cpr` file in `~/Documents/projects`
2. DS//Monitor detects the save (2 second debounce)
3. Parses the CPR — extracts only tracks with MIDI content
4. Converts MIDI to readable passage description via music21
5. Sends to Claude with orchestration knowledge system prompt
6. Results appear in floating browser window

## Files

- `monitor.py` — main watcher + server + analysis pipeline
- `orchestration_knowledge.md` — system prompt (edit to refine AI behaviour)
- `cubasetools/` — CPR binary parser (from github.com/schwifty00/CubaseTools)
- `folder_plan.py`, `track_list.py`, `folder_sort.py`, `sort_window.py` — Sort into Folders
- `routing_check.py` — the routing check of a saved cue, and the quiet one after each save
- `organise_window.py` — the Routing and Sort panel (`routing_window.py`, `sort_window.py` fill its tabs)
- `cubase_commands.py`, `ple_binary.py` — Cubase commands over MIDI (Generic Remote + PLE presets)
- `activity.py`, `palette_window.py`, `shortcuts.py`, `settings_window.py`, `trigger.py` — menu activity, palette, shortcuts, MetaGrid trigger
- `conform.py`, `conform_page.html`, `conform_match.py`, `conform_files.py` — Conform to New Cut
- `conform_check.py` — after a save, whether a moved cue's start, marker, video and list agree
- `requirements.txt` — Python dependencies

## Configuration

Edit `monitor.py`:
- `WATCH_DIR` — change if your projects folder is elsewhere
- `PORT` — change if 47291 is in use

## Menu, palette, shortcuts and MetaGrid

The menu bar menu opens with the project Cubase has open, how long ago it was saved and its
routing state (after Check Routing), then the actions, the last five things DS Monitor did
(sorts, ticked tracks, published mixdowns and videos, imported takes, cue stages, slimmed
XML; `activity.py`), and **Settings** (Keyboard Shortcuts…, the automatic Tracks with Data
panel, AI analysis, Open Log).

**Palette.** A small panel that floats above Cubase with the same project line, buttons for
Sort, Tracks with Data and Check Routing, and the last activity. Menu › Show Palette, its
shortcut, or MetaGrid (`palette_window.py`).

**Keyboard shortcuts.** Global, so they work while Cubase is in front, and DS Monitor takes
them before Cubase sees them. Defaults, chosen clear of Dmitry's Cubase key commands and
Keyboard Maestro hot keys (2026-12-01): ⌃⌥⇧S Sort into Folders, ⌃⌥⇧T Tracks with Data,
⌃⌥⇧F Find a Sound (2026-12-22), ⌃⌥⇧E Show Last Export (2026-12-29),
⌃⌥⇧K Check Routing, ⌃⌥⇧P palette; Check Last Export in QC has none, nor Fix Outputs (MetaGrid runs it through Keyboard
Maestro; one can be set). Settings › Keyboard Shortcuts… changes them (Change, then
press the keys; Off; Use defaults). A shortcut that Cubase (`Key Commands.xml`) or Keyboard
Maestro already uses is named in orange. Stored as `"shortcuts"` in
`~/.ds-monitor-config.json` (`shortcuts.py`, `settings_window.py`).

**MetaGrid, Keyboard Maestro, Terminal.** DS Monitor listens on 127.0.0.1:47291, on this
Mac only, for `POST /sort`, `/rescan`, `/data`, `/sound`, `/routing`, `/fix`, `/export`, `/qc` and `/palette` (`trigger.py`).
MetaGrid can't run AppleScript or shell commands, so a MetaGrid button triggers a Keyboard
Maestro macro (no hot key) whose Execute Shell Script action is

    curl -s -m 5 -X POST http://127.0.0.1:47291/sort

`/sort` opens the Sort into Folders panel, and sorts if the panel is already open, so one
button pressed twice does both. `/fix` does the same for routing: it runs Check Routing (the
window shows what would change), and with that window open and rows ticked, presses its
Fix Outputs. `Keyboard Maestro/DS Monitor - Fix Outputs.kmmacros` is that macro, ready
to import (double-click; no trigger, MetaGrid runs it). To save first, put a ⌘S keystroke to Cubase and a short
pause before it. `DS Monitor - Show Last Export.kmmacros` there is the one for `/export`, `DS Monitor - Check Last Export in QC.kmmacros` for `/qc`. Requests from web pages (with an Origin header) are refused.
