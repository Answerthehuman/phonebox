# Patch tracker

What changed in each patch of this fork (a restyle of the PhoneBox phone panel). Newest at the bottom. Every patch
is one commit on `apple-ui-patches`. Details of how the APK is patched: [docs/PATCHING-THE-APK.md](docs/PATCHING-THE-APK.md).

Base: PhoneBox 0.9.19 (`ersinkoc/phonebox`).

## Patch 1: Apple look, seven fixed pages, Music page

**Look**
- `apple.css`: flat Apple-style skin (warm near-black, grouped surfaces, hairlines, one accent), Inter font
  (SIL OFL, `fonts/`) as the Helvetica stand-in.
- Real app icons on colour-coded shortcut cards (`icons/`, `shortcut-skin.js`); shortcuts Snip and Calculator became
  Claude Code and Netflix in the desktop settings.

**Pages** (`pages.js`, replaces the saved layout; `USE_FIXED_PAGES = false` brings it back)
1. Home  2. Music  3. System  4. Sessions (Claude only, one per row)  5. AI quotas  6. Shortcuts  7. Clock
   (clock, weather, 3-day forecast, calendar).

**Music page** (`widgets/music.js`, `music.css`)
- Spinning record with the cover as its label, tonearm, synced lyrics from LRCLIB, queue and like (Spotify, needs the
  Spotify connection in the desktop settings), tap the lyrics' empty space to hide the controls and the page dots.

**Navigation**
- Windowed page dots with the page name, tap a dot to jump, readable overview tiles with a Music shortcut.
- "Unpin screen" button, "Stays awake" setting (never sleeps while charging, 30 min on battery by default).
- Weather location found from the phone's internet address when the desktop setting is still the default city.

**Tools**: `tools/live-panel.py` (live panel in a desktop browser), `tools/patch-apk.py` (APK patching).

**Known limit**: the Claude quotas page needs a fresh Claude Code sign-in on the computer (`claude auth login`).

## Patch 2: no overlap, full screen, pages stay put, Claude chats and permission prompts

1. **Dots bar no longer collides with content.** A 30 px strip (`--nav-h`) at the bottom of every page is reserved for the
   slim page-dots bar; the Music controls and lyrics sit above it. The dots bar is always visible (the idle fade-out
   from Patch 1 is gone).
2. **Tonearm moved to the top-left corner** of the record and swings in from the left.
3. **Every page is full screen.** The gutter kept for the camera cut-out is gone: pages use the whole width (6 px
   gutter); the Music page is edge to edge. If the camera hole covers a left-aligned label on some page, tell me which.
4. **Claude permission prompts.** The agent already ships this (a `PermissionRequest` hook posts each prompt to the
   agent, which pushes it to the phone). The panel now jumps to the **Sessions** page the moment a prompt arrives and
   shows the tool, the command or file and **Allow / Deny** (a countdown shows when the terminal takes over). Questions
   (`AskUserQuestion`) are shown with their options as text, but are answered at the computer: Claude Code does not let
   a hook answer them. **The hook has to be installed once** (desktop settings, Claude section, or `POST /api/claude/hook`);
   it was not installed at the time of this patch.
5. **Sessions page shows Claude Code chats.** Each row is the chat's own title, with the project folder, model and
   status under it (before, it showed the project folder name). Message text is never sent by the agent.
6. **Pin / Unpin.** The overview now has one button that reads "Pin screen" or "Unpin screen" depending on the state
   and toggles it (Android asks once to confirm pinning).
7. **No pause or play, no automatic page changes.** The pause button on the dots bar, the long-press pause and the
   "Pause rules 1 h" button are removed. The page you are on stays until you leave it: no return to Home when idle,
   and rules, webhooks and notifications no longer switch pages (`KEEP_PAGE` in `pages.js`). The pause/play buttons
   only paused the idle return and the rule-based page switching.

Also: the repository is pushed with `git config http.postBuffer 524288000` (the default buffer made the first push
of this large history fail without a message).

## Patch 3: smoother Music page

The jump between the record view and the lyrics / queue view stuttered. Causes and fixes (`music.css`, `widgets/music.js`):
- The record, title and controls animated `left`, `top`, `width` and `height`, which re-runs layout on every frame. They
  now switch layout at once and each block is played from its old position with a transform (FLIP, Web Animations API).
- Lyric lines used a blur filter and colour transitions on every line. They now fade with opacity and a small scale only.
- Moving to the next lyric rewrote every line; it now touches only the lines near the old and new position.
- The progress bar moves with `transform: scaleX` instead of changing its width, and its text updates once a second.
- Removed a blend mode over the turning record and the always-on layer hints; the hidden lyrics and queue panels are
  `visibility: hidden` when not shown.

Measured on the phone with `dumpsys gfxinfo` while switching views and the record spins: janky frames 20.7 % -> 5.7 %,
95th percentile frame time 105 ms -> 40 ms (one earlier before-run did not land on the Music page, so only the valid one
is quoted).

## Patch 4: Minecraft page, meeting controls, ambient screen, repeat, song colours, no upstream updates

1. **Bold home clock** (`apple.css`): the big time on Home and the Clock page is now weight 700.
2. **Updates from the original project are switched off.** The "0.9.24 available" notice came from the *computer agent*,
   which checks `ersinkoc/phonebox` for releases and, with "install new releases automatically" on, had been trying to
   install the stock app onto the phone over USB (the swap fails because the signing key differs, which is why it
   "timed out"; it would have undone these changes had the key matched). Now:
   - the phone panel no longer shows the notice (`UPSTREAM_UPDATES = false` in `pages.js`);
   - the agent's setting `updates.auto` is `false` and `updates.repo` points at this repository (`tools/install-shortcuts.py --no-updates`),
     so it checks nothing upstream. The agent on the laptop is already 0.9.24; the phone app stays 0.9.19 plus these patches.
   - Not changed: the first-time pairing QR still opens a page hosted by the original project (`ersinkoc.github.io/phonebox/pair`).
3. **Music: repeat button** beside mic / queue / like. Off -> repeat all -> repeat one, through the computer's media session
   (works for Spotify's desktop app). Lit when on; the "1" shows for repeat-one.
4. **Music: song-coloured backdrop.** `coverPalette()` reads the cover and picks its strongest hue, a second hue and the overall
   tone; two layers cross-fade between songs and drift slowly while it plays (opacity and transform only). Grey covers get a
   neutral blue-grey.
5. **Minecraft page (page 8)**, `widgets/minecraft.js`: status of the game on the PC (running, memory, CPU/GPU/RAM) and five tabs:
   *Controls* (screenshot, HUD, debug screen, camera, full screen, chat, inventory, menu, copy position, chunk borders, and three
   chat commands: day / night / clear weather), *Coordinates* (Overworld <-> Nether converter that also reads the line F3 + C copies,
   saved places), *Stronghold* (two eye-of-ender throws -> position), *Timers* (furnace / brewing countdowns that buzz, and a day-night
   clock), *Guide* (ore depths, Nether / End facts, F3 keys). Everything except Controls works on the phone alone.
6. **Meeting page (page 9) and "On air" pill**, `widgets/meeting.js`: the agent reports which app uses the microphone or camera;
   while that is true a red "On air" pill shows on every page (tap it to open the Meeting page; nothing switches by itself). The page
   sends each service's own keyboard shortcuts: Google Meet (mute, camera, hand, chat, captions), Microsoft Teams (mute, camera, share,
   hand, leave, open), Discord (mute, deafen, open). Keys go to the window in front on the computer.
7. **Ambient screen** (`ambient.js`, overview button "Ambient screen after N min", default 10): after the panel is left alone, a slowly
   moving gradient in the colours of the hour with a big clock covers the page; a tap brings the page back unchanged. Hours: early light,
   morning (bright), afternoon (clear), evening (calm, dimmer), night (deep, dimmest). It stays away during a call, a prompt, the night
   screen, and music playing on the Music page.
8. **Time colours** (overview button, **off by default**): the same palette as a faint wash behind every page.
9. **Shortcuts for the new pages** live in the agent's settings with ids starting `pb-` (the general Shortcuts page hides them). Add or
   refresh them with `python tools/install-shortcuts.py` (`--remove` takes them out; a copy of the old settings goes to
   `%APPDATA%/PhoneBox/config.before-patch4.json`).

Not possible from this app: using the phone's camera in meetings (a virtual camera needs a driver on the computer, see the answer in the
patch notes of the chat: Windows 11's "Use as a connected camera", Iriun or DroidCam do it).

## Patch 5: optional pages, Minecraft rework, meeting icons, tidy overview

1. **Minecraft and Meeting pages stay hidden until needed** (`visibility.js`). In the overview, *Optional pages* has a choice for each:
   **Auto** (the page appears when the game or your server starts, or when a call is on air, and leaves about 90 s after it ends; you are
   never pulled off the page you are standing on), **Always**, or **Hidden**. The choice is kept on the phone. The "On air" pill
   hides too when Meeting is Hidden.
2. **Minecraft page = Controls + Coordinates only.** Timers, Stronghold and Guide are gone.
   - *Controls*: hot bar (9 slots, the selected one outlined, item colour and initials plus count), health and food, position,
     **game mode** buttons (Survival / Creative / Adventure / Spectator), **Go Home** (types `/trigger home`), the keys and
     Day / Night / Clear sky, what the computer is playing (tap for the Music page), and a **Start server** button that runs
     `start.bat` in `C:\Users\anshu\MinecraftServer\snowblack` and the reader below.
   - *Coordinates*: your live position and last death with Convert / Save, the Overworld <-> Nether converter, saved places.
3. **The live part needs the reader**, `tools/mc-bridge.py`: it asks your local server over RCON for the online player's
   position, hot bar, selected slot, game mode, health, food and last death (read-only `data get entity ...`) and hands it to the
   agent (`/api/push/mc`). One-time setup: `python tools/mc-bridge.py --enable-rcon`, then restart the server (a backup,
   `server.properties.before-phonebox`, is kept). Without it the page still works: keys, game mode, Go Home, converter and notebook
   do not need the server. Tested against a stand-in RCON server (with a 6 KB split reply and tricky item data), not yet against
   your real server.
4. **Game mode and Go Home type chat commands into the game window** (open chat with T, type, Enter), like Day / Night. Game mode needs
   operator rights (you are op on the server); `/trigger home` does not. The game has to be in front on the computer.
5. **Not possible: the track Minecraft itself is playing.** The game's music is played inside the game and is not exposed to the server,
   a log or Windows' media controls. The page shows what the computer's media player is playing instead.
6. **Meeting buttons are icons**, drawn in each app's style: Google Meet (round grey buttons), Microsoft Teams (rounded purple buttons,
   red Leave), Discord (round dark buttons, blurple Open). The camera button is struck through while no app has the camera open (real
   state); the microphone has no state because Windows reports a muted call as "in use" too. The icons are drawn here as simple line
   glyphs; the apps' own icon files are not used.
7. **Overview redesigned** (`extras.css`, `openOverview()` in `main.js`): page tiles with a coloured icon, name and number on the left,
   and settings as grouped rows like the iOS Settings app on the right (Screen: stays awake, ambient screen, time colours, pin;
   Optional pages; Computers). The old mini-maps and row of pills are gone.
8. `tools/install-shortcuts.py` now also installs the game-mode, Go Home and server shortcuts (`--server-dir` if your server folder
   moves). Already run on this computer.

## Patch 6: commands work again, real Minecraft icons, level / hunger / armour, calmer gradient, meeting layout

1. **Why taps did nothing (the important one).** The laptop agent had updated itself to 0.9.24 (before updates were switched off in
   Patch 4) while the phone app was still 0.9.19. 0.9.24 changed the USB link: the adb tunnel now points at a private port that
   only the 0.9.24 app understands. The 0.9.19 app still tried that tunnel first, and for a command (a POST) it never falls back to
   Wi-Fi, so every button that sends something to the computer (play/pause, keys, Start server) failed with "The PC did not take
   that", while reading data still worked over Wi-Fi. **Fix: the panel is now built on the matching 0.9.24 app** (the APK the agent
   had already downloaded and checked, SHA-256 a84f354a...). My changes were merged into 0.9.24's web files (three-way merge:
   stock 0.9.19 / mine / stock 0.9.24; conflicts in `main.js`, `widgets/basic.js`, `widgets/sky.js` resolved by hand, the rest took
   0.9.24's changes). Verified on the phone: a tap on the Music page's play/pause pauses and resumes the laptop's player, and the agent
   log shows the phone on USB. Build with `python tools/patch-apk.py PhoneBox-0.9.24.apk android/app/src/main/assets/www ...`.
2. **Start server** works (it was the same failure). It runs `start.bat` and the reader.
3. **RCON is on** in your `server.properties` (backup: `server.properties.before-phonebox`). The server listens for it on all network
   interfaces, protected by a long random password; keep Windows Firewall's "private networks" box for Java unticked if other devices
   on your network should not be able to try it. Tested with your real server: it started, RCON answered, the reader reported "no
   player"; it has not yet seen a player, so the hot bar itself has only been tested against a stand-in server.
4. **Real item pictures in the hot bar**, plus the game's own hearts, hunger drumsticks and XP bar. `tools/extract-mc-icons.py` copies
   them from your installed 26.2 game (1,153 items, 11 HUD sprites) into `www/mcicons/`, which is in `.gitignore`: they are Mojang's
   and are never committed or pushed; they exist only inside the APK built on your computer. Items with no flat picture (chests,
   beds, banners...) show the coloured tile.
5. **Level, hunger and more**: XP level with progress bar, health (hearts, with absorption), hunger, armour and off-hand pieces, plus
   position, dimension, in-game day and time in the status line (`tools/mc-bridge.py` reads them from the server).
6. **Meeting page**: the explanation and the "use this phone as the laptop camera" tip moved to the top right; the buttons fill the
   rest of the page and scale with it.
7. **Music gradient** is calmer: one hue from the cover plus a close neighbour and a deep tone, always soft and dark (no more
   contrasting second colour).
8. The ambient screen, hidden pages and overview from Patch 4 / 5 carry over unchanged.

## Patch 6b: quieter reader, steady Minecraft page, no play/pause flicker

- **RCON log spam and load.** The reader opened a new RCON connection every second and sent about 15 commands each time; each
  command waits for a server tick, so on a busy server (your modded 26.2 world with the game running) it piled up. Now it keeps
  one connection open, reads everything with a single `data get entity` plus one time query every 3 s, waits up to 20 s for a slow
  answer, and keeps the last good reading for 20 s if one fails. The server log shows one RCON line pair instead of one every
  few seconds. The "Can't keep up" warnings come from the server itself being short of memory/CPU (a modpack with TerraFirmaCraft
  and the game on a 6 GB laptop); the reader only adds a small amount.
- **Minecraft page flapping** was that: failed readings flipped the page between "live" and "down". Fixed by the keep-last-reading rule.
- **Time on 26.x**: the game now answers `Timeline minecraft:day is at N tick(s)`; the reader understands both forms.
- **Play / pause flicker** (`main.js`, `widgets/music.js`, `widgets/basic.js`): a tap flips the button at once, but the agent's next
  state samples still said the old state for a moment, so the button jumped back and forth. The tapped state is now held for up to
  3 s, until a sample agrees with it.

## Patch 7: steady RCON, in-game icons, HUD-style hot bar

- **RCON connections that kept shutting down.** The reader sent a second "marker" request behind every command to find the end
  of long answers; this server closes the connection after a few of those, so the reader reconnected every ~10 s (and each reconnect
  logged two lines and started a thread). The marker is gone: long answers (over 4096 bytes) are read as consecutive packets. One
  connection now lives for as long as the server does. Checked live: 14 readings over a minute on one connection, no server-log lines.
  That also fixes the page dropping out of sync (the readings were being cut off every few seconds).
- **Game / server detection** on the page no longer relies on memory use (Windows trims a running game's working set, so it said
  "game not running"): any `javaw` counts as the game, `java` as the server, and the reader's answer proves a live server.
- **Real inventory icons** (`tools/extract-mc-icons.py`, now needs Pillow and numpy): blocks are rendered as the game draws them in the
  inventory (isometric cubes, stairs, slabs, fences, trapdoors, lanterns, chests, shulker boxes... from the game's own models and
  textures), flat items use their own texture. 1,475 of 1,537 items; the rest (banners, beds, heads, stained glass, decorated pots,
  conduit, copper golem statues) show the coloured tile. Still local-only (`.gitignore`).
- **Left half laid out like the player's HUD**: hearts on the left, armour in the middle, hunger on the right (filling from the right as in
  the game), the XP bar with the level above it, then the hot bar, game modes and Go Home.
- **Unpin**: the phone locks itself because Android is set to "lock device when unpinning" (the app only asks Android to leave pinning); that
  is a phone security setting, so it is not changed from here.

## Patch 8: reader starts itself, play/pause flicker (really), full-colour beat-synced backdrop

- **Minecraft page "not working today".** The live data comes from the reader (`tools/mc-bridge.py`), which exits after the server has
  been down for 15 minutes; the server was started directly (`start.bat`), not with the page's Start server button, so nothing
  started the reader again. The panel now starts it by itself (through the agent's `pb-mc-bridge` shortcut) whenever the server is
  running and no live data is arriving; a second copy exits at once, so this is safe. Checked: started by hand it reported
  immediately; the automatic start is untested on the phone.
- **Play / pause flicker, second cause.** Patch 6b held the tapped state, but (a) on the Home page's player the hold was never set (the
  line had landed inside a comment) and (b) both players painted the button from the raw agent sample instead of the held state. Fixed
  both; the hold is now 8 s and lets go only after two consecutive samples agree.
- **Music backdrop is a complete gradient**: the centre now carries the cover's colour too (a diagonal blend of the three colours plus
  a central glow), no black middle. **It breathes once per beat**: the bass of the PC's audio (the spectrum the agent already analyses,
  streamed to the phone) gives the beat, the median gap between bass hits gives the tempo (folded into 70-160 bpm) and the whole backdrop
  swells in that rhythm; 4 s per breath until a tempo is found. The tempo is an estimate from sound, not Spotify's own BPM (Spotify no
  longer gives that out). Not yet seen with real music on the phone.

## Patch 9: beat data for the breathing, real meeting-app icons, darker gradient

- **Why the breathing could not work.** The agent only analyses the PC's audio while an enabled page in its settings has a Spectrum
  widget, and the phone's own fixed pages are invisible to the agent, so no beat data ever arrived. `tools/install-shortcuts.py` now adds
  a hidden page `pb-beat` with a Spectrum widget (never shown on the phone). The beat detector also read the wrong bands (the first six
  are empty); it now uses the low end (bands 6-13). Tested against the live agent with Spotify playing: it settled on 82 bpm (732 ms
  per breath) after about 8 s and the backdrop animation ran at that period. Until a tempo is found it breathes every 4 s.
- **Meeting page selector** uses Discord's real icon (copied from the installed app, `icons/discord.png`) and Google Meet's logo; Teams is
  not installed here, so its tile is drawn to look like its logo.
- **Darker gradient**: all three colours (and the grey fallback) are several shades darker.

## Patch 10: drag to reorder pages, Discord icon the right way up

- **Reorder pages**: in the overview, hold a page tile for about 0.4 s until it lifts, drag it over another tile and let go. The order
  is kept on the phone (`page-order`); pages that appear later (Minecraft, Meeting) go to the end until you move them.
- **Discord icon** in the Meeting page's selector was upside down (the icon extracted from Windows is stored bottom-up); flipped.

## Patch 11: Start / Stop server button, drag-to-reorder made easier

- **Server button was wrong.** "Server running" came from "some Java program is running", but the game itself is Java, so it showed
  "running" while the server was stopped (and the line on the left, which used the reader's answer, disagreed). The state now comes only from
  the reader talking to the server over RCON, so the line and the button always agree. The button is **Start server / Starting… / Stop
  server / Stopping…**; Stop needs two taps (the first says "Tap again to stop") and saves the world first
  (`tools/mc-bridge.py --stop`, the `pb-mc-stop` shortcut). Checked against the real server: Start -> Starting… (3 s) -> Stop server
  (about 40 s, once RCON answered), then two taps -> Stopping… -> Start server in about 5 s, and the server log shows a clean save.
- **Reordering pages**: tested on the phone with real touches (hold, then drag): it works and the order is kept. For slower or shakier
  fingers the hold is now 0.3 s and tolerates 28 px of drift (it was 0.38 s and 10 px), a hint under "Pages" says what to do, and the
  long-press menu is suppressed.

## Patch 12: lyrics fallback

LRCLIB (the lyrics source) can be down or blocked on a network, and the panel then said "No lyrics for this track". The lookup now tries
LRCLIB (exact match, then search) and, when it finds nothing or cannot be reached, **lyrics.ovh** (plain, not time-synced, lyrics). A lookup that
failed because nothing could be reached is not remembered, so the next play tries again. Checked with LRCLIB blocked: Coney Island came
back from lyrics.ovh in about 0.5 s. This is in the phone app, so it needs the new APK on the phone; pulling the repo is not enough.

## Patch 13: time-synced lyrics even when the phone cannot reach LRCLIB

Time-synced lyrics only come from LRCLIB (the free service the Music page uses); no other service I tried gives synced lyrics that a
phone page may read. LRCLIB is up (checked), but some networks block it, which showed as "No lyrics". Now there are three roads:
1. the phone asks LRCLIB directly;
2. if that fails, the **computer asks for it** (`tools/lyrics-relay.py`, started by the phone through the `pb-lyrics-relay` shortcut, exits after 20
   idle minutes; it only fetches lrclib.net `get` / `search` URLs and only song title, artist, album and length travel). Tested with the
   phone-side road blocked: Coney Island and Cruel Summer came back **time-synced** (60 lines each) in about 1 s. This helps when the
   computer can reach LRCLIB while the phone cannot; if the computer's network blocks it too, only mobile data on the phone will help;
3. plain, unsynced lyrics from lyrics.ovh, with a note saying they are not synced. These are not remembered, so the next play asks
   LRCLIB again.
Synced lyrics already fetched are kept on the phone (the last 200 songs), so they work on any network afterwards.
Run `python tools/install-shortcuts.py` once on each computer to add the relay shortcut (needs Python on that computer).

## Patch 14: your own lyrics library, sync lyrics on the phone, word-by-word highlight

- **Lyrics server on the computer** (`tools/lyrics-server.py`, `tools/lyrics/`): an LRCLIB-compatible API on port 8766 next to the agent
  (8765), backed by a SQLite library. It replaces the relay: the phone's requests through the agent are answered from the library first and
  from lrclib.net after that, and what it fetches is kept. `tools/lyrics-relay.py` stays as a wrapper so the existing shortcut works;
  `start-phonebox.bat` starts it with the agent when Python is installed.
- **Lyrics for your playlists ahead of time** (`tools/lyrics-library.py`): reads your Spotify playlists and Liked Songs (its own read-only
  sign-in; the agent's Spotify connection has no playlist rights), a CSV or Spotify's data download, and asks lrclib.net once per song.
  Also imports and exports `.lrc` files. No bulk dumps.
- **Sync editor on the phone**: "Sync these lyrics" under plain lyrics, "Sync again" under synced ones. Tap along as the song plays; Save
  keeps them on the phone and sends them to the library in parts (the agent only takes values in the URL), with an outbox when the computer
  is not reachable. Your syncs are preferred over LRCLIB's.
- **Word-by-word highlight** for lyrics with word timing (rich LRC `<mm:ss.xx>` stamps); a line under the lyrics says where they came from.
- The lookup asks the computer first once it has answered (its library comes first); songs LRCLIB lacks are checked against the library too,
  skipped for 10 minutes after the computer did not answer, so songs with no lyrics anywhere do not wait every time.
- Fixed: the empty message layer over the lyrics swallowed taps on plain lyrics.
- Checked here: `python tools/test-lyrics.py` (12 tests, stand-in LRCLIB and agent), and the panel in the web demo (word highlight, the
  editor from plain lyrics to saved synced lines). **Not yet checked on the phone, against the real agent, lrclib.net or Spotify.**
  Needs the new APK on the phone for the phone-side parts. How to use it: [docs/LYRICS.md](docs/LYRICS.md).

## Patch 14b: lyrics fetched ahead of time, playlists kept filled, server start problems found

- **Ahead of time**: the lyrics server fetches lyrics for the next songs in Spotify's queue (from the agent's own Spotify connection, no extra
  sign-in), the whole playlist that is playing (with the lyrics sign-in, which now also asks to see what is playing) and the playlists chosen
  with `lyrics-library.py choose` (kept filled, checked every 6 hours). Plain-only and missing songs are asked again after 14 days, not every run.
- **Why port 8766 may not answer, and fixes**: an old relay still running made the new server quit at start (the server no longer depends on the
  relay's lock); Python builds whose SQLite has no FTS5 made it crash (search now falls back); on Windows a second copy could share the port
  (now refused). Under `pythonw` nothing was visible: the server writes `server.log` next to the library, and `lyrics-server.py --check`
  goes through every step (Python, folder, port, old relay, agent, lrclib.net, Spotify sign-in) and says what is wrong.
- Checked here: `python tools/test-lyrics.py` (18 tests, with stand-ins for LRCLIB, the agent and Spotify's Web API). **Not checked on the
  laptop or the phone**: this cloud session cannot use a Windows computer.
