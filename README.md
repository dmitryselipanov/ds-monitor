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

## Sort into Folders (after importing tracks)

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
(`13_BAND ALL`) goes to that family's folder (BAND). If the template has a track of the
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
shown again; every folder folded; open again: the folders holding tracks with data (the cue's
XML export, as in Tracks with Data), or, when the cue has no export yet, the folders that were
open when Sort started, plus every folder tracks went to, with their parents. Disabled tracks
and group and FX channels are hidden (exactly Dmitry's Hide_Unhide disabled tracks preset,
rebuilt byte for byte; his presets are in `fixtures/ple`). Then the folders that stay closed
are shown again (Cubase's disabled filter also takes a folder whose tracks are all disabled,
4m42: WW); open folders are never shown by name, since that would bring their channels back.
These four steps (Fold All, Open, Show = hide inactive, Select = show those folders) come from
one preset write: Cubase reads a preset when its command arrives, and a file rewritten while
commands were still queued gave the wrong view on 1,846 tracks. The result is read on screen
(folders tracks went to must be open, no group/FX channel shown) and the same commands are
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

**Routing check.** Every export is checked for routing slips among the tracks that play:
two tracks with the same name going to different groups, outputs into a SUM/RVB/reverb
channel instead of a section group, and music tracks with no group. They show as a Mac
notification, in the log, and in DS Scoring's import dialog.

To check *before* exporting, save in Cubase (Cmd+S) and choose **Check Routing** in the
DS Monitor menu. It compares the saved project with the template (default
`~/Library/Preferences/Cubase 15/Project Templates/Orchestral_v16 Colors.cpr`, or
`"routing_template"` in `~/.ds-monitor-config.json`) and reports slips only in tracks added
or re-routed since the template, including tracks now going straight to Stereo Out. Disabled
tracks are skipped: the `.cpr` has no readable "disabled" flag, so it checks only the tracks that
were in the cue's newest XML export next to the project (Cubase never exports disabled tracks).
Tracks enabled since that export are checked at the next export. The result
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

## iPad control surface (2026-12-20, first version, untested on the Mac)

A Home Screen page on the iPad that follows what's in front on the Mac (app, and window title, e.g.
a plug-in window) and shows the page made for it. For Eclectic it talks straight to Eclectic's own
API (no MIDI): the selected track with its fader, pan, mute/solo, articulations and inserts, kept
live from Eclectic's event feed. For other apps buttons run keys, menu commands, Keyboard Maestro
macros, Apple Shortcuts, AppleScript or DS Monitor actions. MetaGrid stays for Cubase.

- **Switch on:** Settings › iPad Surface (copies the link). On the iPad open it in Safari, then
  Share › Add to Home Screen. Settings › Copy iPad Link copies it again. The link carries a key
  (kept in `~/Library/Application Support/ds-monitor/surface/key`); without it nothing runs.
  Mac and iPad must be on the same network; port 47292.
- **Controls:** button, toggle, multi (segmented), fader, knob, XY pad, gesture pad (tap, swipe
  up/down/left/right, hold), section headings, and live Eclectic blocks (track, articulations,
  inserts, transport). Toggles, faders and knobs can show live state (`bind`, e.g. the track's
  mute or volume).
- **Edit on the iPad:** Edit (top right) changes the page in front: add, change, move, duplicate
  or delete controls, set what each sends; for Eclectic commands "Find in Eclectic…" searches its
  command palette for the exact name. Save writes the page to
  `~/Library/Application Support/ds-monitor/surface/pages/` (the old one kept as `.json.bak`);
  built-in pages in `surface/pages/` are never changed. Pages are plain JSON (format in
  `surface/pages.py`) and reload by themselves when a file changes.
- **Page choice:** a page whose window title pattern matches wins over the app's plain page,
  which wins over a `*` page. Pages can also ask for Eclectic's context: `"editor"` (timeline,
  midi, score, modular) and `"selection"` (notes, audio). Selected notes beat the editor, which
  beats the title. Tap the page name to pin a page or pick a "manual" one.
- **Filled in from Eclectic (2026-12-20, batch 1):**
  - **Articulations** of the selected track, grouped from each articulation's notation axes into
    Legato · Long · Short · Trem & Trill · FX (colour-coded), the active one lit. With notes
    selected a tap sets those notes' articulation, otherwise the track's playback articulation.
  - **Notes page** (`eclectic-notes.json`) comes up by itself while notes are selected: velocity
    pp–ff, step/octave moves (in key), doubling a 3rd/6th/octave, thin every 2nd/3rd/4th, and
    the articulations. **MIDI editor page** (`eclectic-midi.json`) while the MIDI editor has focus.
  - **Controllers:** one fader per CC lane the track has, plus Modulation and Expression; moving
    one sends the CC through Eclectic's `send_midi` (into the armed/selected track, recorded while
    recording).
  - **Plug-ins:** the instrument and inserts as chips. Learn, then move controls in the plug-in's
    window: each touched parameter becomes a knob (up to 48 per plug-in, kept in
    `~/Library/Application Support/ds-monitor/surface/learned.json`). Names renames or removes
    them. The page shows a plug-in's knobs when its window comes to the front, or when the track
    is selected. Eclectic has no call that lists a plug-in's parameters, hence learning.
- **From MetaGrid:**
  `python3 -m surface.import_metagrid ~/path/Backup.mbackup --list`, then
  `python3 -m surface.import_metagrid ~/path/Backup.mbackup --profile Finder --profile "Keyboard Maestro"`.
  Keys, text, pauses, Keyboard Maestro, Shortcuts, menu commands, window tiling and AppleScript
  convert, laid out as in MetaGrid; MIDI-only controls are left out and counted in the report.
- **Look:** DS Scoring's design (same colours, fonts, radii). Pages fill the screen: the row
  height adapts to the iPad and orientation. Faders and knobs move relative to the finger (no
  jump), double-tap resets, the volume fader has a mixer taper with dB marks.
- **Batch 2 controls (2026-12-20):**
  - **Menu:** up to 10 choices behind one tile. Opens on tap, or on hold (a tap then runs the
    first choice). Finder's page has Sort by.
  - **Snapshots:** slots A–H. Tap an empty slot to keep the page's faders, knobs, XY pads,
    toggles, multis and Eclectic CC lanes; tap a kept slot to bring them back; hold for save
    over / clear. Kept between runs in `~/Library/Application Support/ds-monitor/surface/snapshots.json`.
  - **Gesture pad:** tap, double-tap, hold and swipes with one finger; taps and swipes with two
    and three fingers. Finder's pad: two-finger left/right = back/forward, two-finger up =
    enclosing folder, double-tap opens, hold = Quick Look. iPadOS may take some three-finger
    swipes for itself (undo/redo) — check on the iPad.
  - **CC targets:** a fader, knob or XY axis can send MIDI CCs straight into Eclectic's selected
    track (`"cc": 1` or `"cc": [1, 11]`, up to 16 moving together) instead of a value action;
    they record like keyboard input and follow the lanes when moved elsewhere. XY pads also
    have an axis lock (Free / X only / Y only) and `"spring": true` to return when let go.
  - **Eclectic · Expression** page (pick it from the page list): an XY pad for dynamics
    (CC1+CC11) and vibrato (CC21), the CC faders, and four snapshots. CC numbers differ between
    libraries: change them in Edit.
- **Template pages (batch 3, 2026-12-20):** the **Eclectic · Template** page (pick it from the
  page list) is filled in from the open project, nothing to set up:
  - **Groups:** one chip per top-level folder, with its tracks as buttons (sub-folders as
    headings, tags under each name) and **Recent** (the last 10 tracks selected). **Select**
    picks a track; **Mix** turns the group into faders with M/S.
  - **Picking a track:** Eclectic has no "select track" call, so the page types the name into the
    track list's search (which selects the first match), then clears it (**Show all**) or leaves
    it filtered (**Show only it**). A name that another track matches first is refused with a
    message: rename one of them.
  - **Scenes:** shows the tracks with a tag (`#strings`); All tracks clears it. Its first track
    gets selected (Eclectic's search does that).
  - **Instrument presets** (asks first: it replaces the instrument and can't be undone) and
    **Add insert** (opens the new effect's window). The effects you add most come first, counted
    in `~/Library/Application Support/ds-monitor/surface/usage.json`. Find filters both lists.
  - No AI suggestions: recent tracks and most-used effects cover it without sending anything out.
  - To check with the real Eclectic: whether search picks the exact name first, and whether
    clearing the search keeps the selection.
- **Send to DS Scoring (2026-12-21):** a button on the Template page sends the open Eclectic
  project to DS Scoring with no XML export. DS Monitor builds the same slim file it makes from a
  Cubase export and pushes it to `pending_imports` (`surface/scoring_export.py`):
  - cues come from the range markers, from the marker track named Cue/Cues when there are several
  - the tempo map is read every quarter note (`musical_time_to_seconds`)
  - every track's notes (muted ones skipped) and audio regions give the instruments and playing time
  - each track also carries its top folder (`f`), for DS Scoring to use later
  DS Scoring's importer reads it unchanged: the Import badge appears as after a Cubase export. The
  project is matched from the .kproj's folder, like Cubase exports. Also as trigger action
  `eclectic_to_scoring`. Not checked with the real Eclectic yet: that the sample rate of audio
  regions is the device's, and that marker tracks report a type with "Marker" in it.
- **From DS Scoring into Eclectic (2026-12-21):** page **Eclectic · Cue** (`surface/scoring_link.py`),
  through the Worker's `/monitor-cue-sheet` and `/monitor-cue-notes` (DS_MONITOR_SECRET):
  - **Cue markers** button: one range marker per cue on the Cue/Cues marker track (made if
    missing), named like the Cubase cycle marker: "{cue} {title} V1.1 HH.MM.SS.FF", from the
    current version's In to Out (or In + duration). DS Scoring's In is bar 1, the file start (its
    importer reads it from that name), so 4 bars of count-in follow and the music starts at bar 5.
    The version is the one already in the marker's title (bump it there), else DS Scoring's.
    Export with File name = the **Range Name** tag names each file `1m01 Opening V1.1 01.00.00.00`.
    Set Project Timecode (the TC at bar 1) so the WAVs' BWF stamps match. A marker already there
    for the cue is moved/renamed; nothing else is touched or deleted. Omitted cues and cues
    without an In TC are skipped. A `.kproj` named after a cue takes only that cue. Send to DS
    Scoring sends markers as they are, like a Cubase export. Seconds ↔ bars always go through
    Eclectic's own tempo map
  - Eclectic has no timecode offset in its API, so where the project starts is: what was set on
    the iPad (tap "Starts …"); else, in a cue project (.kproj or its folder named after one cue),
    the cue's In TC at **bar 1** (bar changeable on the iPad; for a later bar the bars before it
    follow the time signature read at bar 1), worked out on every run so a re-spotted cue stays
    put; else from cue markers already there; else the hour of the first cue. In a cue project
    the Notes panel always shows that cue. 23.976 runs 0.1% slow (frames ÷ 23.976). Series: the
    episode comes from an EPxx folder, or is picked on the iPad
  - Open director notes (Delivery view) go on a "Director" marker track at their time in the
    cue. Resolved later → the marker is taken away, unless it was renamed
  - **Export cue** button: exports one cue with Eclectic's own Export settings (folder, formats,
    stems, tails as last set in its Export window), the range = the cue marker, the file named after
    the marker ("1m01 Opening V1.1 01.00.00.00"; `/` and `:` become `-`). Which cue: a cue
    project's own; else the one whose music is under the playhead (a count-in over the previous
    cue's end still exports the previous cue); else the only cue marker. Progress and the result
    show on the iPad; one export at a time. Existing files are overwritten (Eclectic's API does)
  - **Set timecode** button: opens Eclectic's Set Project Timecode at Playhead (else plain Set
    Project Timecode) so you type the burn-in of the frame you're on; Eclectic works out bar 1.
    The API can open the window but not type into it, or read the timecode back
  - **Notes** panel: the notes and tasks on the cue under the playhead (director, orchestration,
    mix, notes), read again every 30 s or on refresh. Read-only
  - Settings: `~/Library/Application Support/ds-monitor/surface/scoring-link.json`
- **Without the Mac app:** `python3 -m surface.server --mock --no-focus` runs the page with a
  stand-in Eclectic (`surface/mock_eclectic.py`) on any computer.
- **Not yet checked with the real Eclectic:** whether Eclectic's own app name is "Eclectic" (the
  built-in page matches that), whether fader moves are written as automation while recording,
  how Safari keeps the page awake (iPad Auto-Lock may need to be off while working), whether the
  parameter number in Eclectic's change event is the one `set_plugin_parameter` takes, whether an
  insert's handle matches the plug-in handle in events, the plug-in window title format, and
  which MIDI channel `send_midi` CCs need.
- Tests: `test_surface_pages.py`, `test_surface_actions.py`, `test_surface_server.py` (stand-in
  Eclectic end to end), `test_surface_import.py`, `test_surface_context.py` (articulation groups,
  context pages, learn, CC), `test_surface_batch2.py` (menu, snapshots, CC targets, gestures),
  `test_surface_batch3.py` (template groups, scenes, group mixer, presets, inserts),
  `test_surface_scoring.py` (Send to DS Scoring), `test_surface_link.py` (cue markers, director notes, notes panel).

## Eclectic test bench (2026-12-21, untested on the Mac)

Answers the Eclectic evaluation's open questions by measuring, not by listening. Separate from
the DS Monitor app: nothing runs unless you start it, from the ds-monitor folder, with Eclectic open.

```
python3 -m eclectic_test stems              # in a NEW, EMPTY project
python3 -m eclectic_test cpr "/path/to/a/project.cpr"
```

**stems** builds a small project shaped like the Cubase template, from test signals it writes
itself. As in Cubase, the track list is by library (folders SSS, SCS, JXL BRASS, SF PERC,
DMG 2 that don't submix) and the buses are by role, split by register and long/short:
track → role DRY aux → SUM; HALL/ROOM sends → role RVB → SUM; SUM → family ALL → `00_2MIX`
(roles 07b STR HIGH LONGS, 07d STR SHORTS, 02e BRS SHORTS, 03a BASS DRUMS driven +12 dB;
one SSS folder feeds two roles). Then it exports in
four set-ups and null-tests the files:

| Set-up | Question |
|---|---|
| clean | Do section DRY + RVB stems add up to the mix? Unity gain, fader, sample-accurate start |
| Glue Compressor on the 03a DRY aux | Is a kick stem shaped by the drum bus compressor? Does a bus stem include the bus's inserts? |
| Limiter on `00_2MIX` | Do section stems still add up? Is the mix shifted (latency compensation)? |
| Limiter on the master | True stems off vs on |

Also: print sends, whether the export follows solo (the shared-reverb loop), determinism,
reverb tails, 24-bit/48 kHz exact length, BWF time stamp, and whether the API reads back
sends, outputs and audio regions. `--realtime` adds one realtime export.

**cpr** copies a Cubase project, opens the copy in Eclectic and compares every track's output
group with what `cpr_routing` reads from the file: are tracks (most template tracks are
disabled) and their routing carried over?

Each run writes `~/Documents/Eclectic Test Bench/<date time>/report.md` (+ `report.json`, the
sources and every exported file). The test tracks / the opened copy stay in Eclectic: close
without saving. Uses only Eclectic's built-in Reverb, Glue Compressor and Limiter, so a
missing plug-in can't skew it. Tests: `test_eclectic_bench.py` (runs the bench against a
stand-in that renders, `eclectic_test/fake.py`; it says nothing about Eclectic itself).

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
- `organise_window.py` — the Routing and Sort panel (`routing_window.py`, `sort_window.py` fill its tabs)
- `cubase_commands.py`, `ple_binary.py` — Cubase commands over MIDI (Generic Remote + PLE presets)
- `activity.py`, `palette_window.py`, `shortcuts.py`, `settings_window.py`, `trigger.py` — menu activity, palette, shortcuts, MetaGrid trigger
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
⌃⌥⇧K Check Routing, ⌃⌥⇧P palette; Fix Outputs has none (MetaGrid runs it through Keyboard
Maestro; one can be set). Settings › Keyboard Shortcuts… changes them (Change, then
press the keys; Off; Use defaults). A shortcut that Cubase (`Key Commands.xml`) or Keyboard
Maestro already uses is named in orange. Stored as `"shortcuts"` in
`~/.ds-monitor-config.json` (`shortcuts.py`, `settings_window.py`).

**MetaGrid, Keyboard Maestro, Terminal.** DS Monitor listens on 127.0.0.1:47291, on this
Mac only, for `POST /sort`, `/rescan`, `/data`, `/routing`, `/fix` and `/palette` (`trigger.py`).
MetaGrid can't run AppleScript or shell commands, so a MetaGrid button triggers a Keyboard
Maestro macro (no hot key) whose Execute Shell Script action is

    curl -s -m 5 -X POST http://127.0.0.1:47291/sort

`/sort` opens the Sort into Folders panel, and sorts if the panel is already open, so one
button pressed twice does both. `/fix` does the same for routing: it runs Check Routing (the
window shows what would change), and with that window open and rows ticked, presses its
Fix Outputs. `Keyboard Maestro/DS Monitor - Fix Outputs.kmmacros` is that macro, ready
to import (double-click; no trigger, MetaGrid runs it). To save first, put a ⌘S keystroke to Cubase and a short
pause before it. Requests from web pages (with an Origin header) are refused.
