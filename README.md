# iyz — Fortnite Festival Autoplayer

> Open source under **AGPL-3.0**

iyz plays Fortnite Festival songs for you on Expert. It downloads the chart for the song you choose, and once you tap a key on your very first note it hits every note on time, holds the long ones and fires overdrive at the best moments.

---

## Quick start

1. Install **Python 3.10 or newer** on Windows.
2. Double-click **`install.bat`** once. It installs the Python packages iyz needs.
3. In Fortnite, use **windowed fullscreen** and preferably the **Low** rendering preset (the note images iyz looks for were taken that way).
4. Double-click **`run.bat`**.

## Playing a song

1. In the iyz window, start typing the song's name. **Tab** completes it, **Up/Down** move through the list, **Enter** picks.
2. Choose the part (Drums, Lead, Bass, Vocals, Pro Lead or Pro Bass). Play the same part in Fortnite, on **Expert**.
3. Turn **caps lock on**. iyz only plays while caps lock is on.
4. Start the song. Watch for your first note, and **tap `]` the instant it reaches the line**.
5. From that press on, iyz plays every note from the chart.

`]` always means "this is my first note", so only use it at the very start of your part. If you badly mistime it, restart the song in Fortnite and tap `]` again on the first note.

Between songs, press `[`, click the iyz window and type the next song's name.

## Controls

These work while Fortnite is the active window.

| Key | Does |
|:--|:--|
| Caps Lock | Autoplay on or off. While it's off the overlay can be dragged |
| `]` | **First note.** Tap as your first note hits the line |
| `[` | **Choose another song** (click the iyz window afterwards to type) |
| `-` | Every note 5 ms sooner. **Saved** for all songs |
| `+` | Every note 5 ms later. **Saved** for all songs. This is the `=`/`+` key, no Shift needed (numpad `+` works too) |
| `;` | **Catch up:** this song 100 ms sooner. Not saved |
| `'` | **Ease off:** this song 100 ms later. Not saved |
| `P` | Quit |

## Dialling in Perfects

Every note is timed from your `]` tap plus one saved setting, so if one note is early or late, they all are by the same amount. A Perfect only allows roughly 25 ms either side, so aim for the middle:

1. During a song, tap `-` until single notes start showing **Good**. Note the timing iyz prints, for example `Notes now land 20 ms early`.
2. Tap `+` until they show Good on the late side. Note that one too.
3. Settle halfway between the two. iyz writes it to `settings.json` by itself.

**Double notes showing Good while single notes are Perfect?** You're near the edge of the Perfect window, and double notes go over it first. Try a few ms sooner, and check the single notes stay Perfect.

**Don't use `-` and `+` to rescue a song that has suddenly fallen behind.** They're saved, so a big correction would carry over into every song after. That's what `;` and `'` are for.

## When a song slips partway through

If iyz plays perfectly and then everything from one point on is off, the timing jumped there, usually because that bit of the chart picture was read slightly wrong.

- If iyz can see the notes on your screen, it fixes this itself within a few notes and prints `Re-locked onto the highway at 1:42: the chart had slipped 200 ms ahead`.
- If it can't, tap `;` to catch up, 100 ms per tap (about 10 taps for a second). Overshot? Tap `'`.
- These taps only count for the current song. They reset on `]` or when you choose another song.

## What the window tells you

| Message | Meaning |
|:--|:--|
| `First note marked, the chart takes it from here` | Your `]` tap was picked up |
| `Locked onto Believer at 0:12, the chart is playing now` | iyz lined the chart up with the screen by itself, without `]` |
| `Re-locked onto the highway at 1:42: ...` | The chart slipped and iyz put it right |
| `No notes visible on screen, so timing comes only from your first-note press ...` | iyz can't see the highway. It still plays from your tap, but can't correct drift |
| `Highway check for this song: 560 of 563 notes seen lined up with the chart` | End of song report. Most of them lining up means the screen check is working |
| `This song now runs 300 ms early (only for this song)` | You used `;` or `'` |
| `Notes now land 15 ms late (saved as timing.note_offset_ms = 15)` | You used `-` or `+` |

## Overlay

A small see-through display sits in the top right and never steals focus from Fortnite. Turn caps lock off to drag it, and it remembers the spot.

- The big number is the song timer, counting down like the game's.
- `] on your first note` means a song is loaded and waiting for your tap.
- `next OD 2:31  3rd RY` is when the next overdrive fires and on which notes. `OVERDRIVE` flashes as it happens.
- After a key like `]`, `-`, `+`, `;` or `'` it briefly shows what changed.

## settings.json

Restart iyz after editing. Anything you delete from the file falls back to the value shown here.

**`keys`**

| Setting | Default | What it's for |
|:--|:--|:--|
| `lanes` | `["d", "f", "j", "k", "l"]` | Your Festival lane keys, left to right |
| `overdrive` | `"space"` | Your Festival overdrive key |
| `pick_song` / `first_note` | `"["` / `"]"` | Choosing a song / marking the first note |
| `earlier` / `later` | `"-"` / `"+"` | Saved 5 ms timing steps |
| `catch_up` / `fall_back` | `";"` / `"'"` | This-song-only 100 ms jumps |
| `quit` | `"p"` | Closes iyz |

**`timing`**

| Setting | Default | What it's for |
|:--|:--|:--|
| `note_offset_ms` | `0` | Your saved timing. Negative plays sooner. `-` and `+` change it |
| `fine_step_ms` | `5` | Size of one `-` or `+` step |
| `song_step_ms` | `100` | Size of one `;` or `'` jump |
| `overdrive_offset_ms` | `0` | Extra shift for overdrive only. It has plenty of room, so 0 is fine |
| `match_window_ms` | `50` | How close a note seen on screen must be to the chart to count as matching |
| `key_hold_seconds` | `0.05` | How long a normal note is held down |

**`charts`**

| Setting | Default | What it's for |
|:--|:--|:--|
| `enabled` | `true` | Play from charts. `false` means screen reading only |
| `default_part` | `"drums"` | Part chosen when you press Enter (`drums`, `lead`, `bass`, `vocals`, `pro_lead`, `pro_bass`) |
| `auto_overdrive` | `true` | Fire overdrive automatically along the best path |
| `overlay` | `true` | Show the timer and overdrive overlay |

**`screen`**

| Setting | Default | What it's for |
|:--|:--|:--|
| `lane_count` | `5` | 5 for Expert. Charts only exist for Expert |
| `ask_lane_count` | `false` | Ask for the lane count each time iyz starts |
| `capture_rate` | `200` | Screen captures per second |
| `press_line_px` | `125` | How far down the highway a note must be before it counts (1080p pixels). Lower reacts sooner |
| `lane_rest_seconds` | `0.02` | Pause before a lane can fire again while reading the screen |
| `sprite_variant` | `""` | Set to `"_contrast"` to use the high contrast note images |
| `note_threshold` | `0.62` | How closely something must look like a note to count |
| `white_notes` / `white_threshold` | `true` / `0.62` | Also look for white (overdrive) notes |
| `battle_notes` / `battle_threshold` | `false` / `0.62` | Battle Stage note style |
| `diamond_notes` / `diamond_threshold` | `false` / `0.95` | Diamond note style |
| `show_detections` | `false` | Print every note iyz spots, for troubleshooting |

**`console`**: `keep_on_top` (`true`) keeps the iyz window above Fortnite.

## Note images

The `sprites` folder holds the note pictures iyz searches the screen for, in `1080p`, `1440p` and `768p` folders. Other screen sizes use the nearest set, resized, which might need the thresholds adjusting. To add your own, keep the file names (`note.png`, `note_white.png` and so on) in a folder named after your screen height, such as `sprites/1200p`.

If notes aren't being spotted, turning off **Lift Notes Connectors** and the **Good** hit feedback under Settings > Game > Festival can help.

## Known limits

- **Expert only.** fnfpaths only publishes Expert charts (5 lanes).
- A song that isn't on fnfpaths yet can't be played from a chart. New songs usually appear within a few days.
- Lift notes are pressed like normal notes, because the charts don't mark them.
- Chart tempos are whole numbers, so long songs can creep out of time when iyz can't see the screen.

## Credits

- Charts and overdrive paths: [fnfpaths](https://fnfpaths.github.io), drawn by [CHOpt](https://github.com/GenericMadScientist/CHOpt)
- Reading the chart pictures and the overlay are adapted from [Festival OD Coach](https://github.com/Aknownthreat/-fortnite-festival-overdrive-timer) by Aknownthreat, GPL-3.0
- Song lengths: Epic's public Festival track list

Not affiliated with or endorsed by Epic Games.

## Use at your own risk

Autoplayers may break Fortnite's rules. Keep it off any account you care about.
