# Arcade profiles

Players sign in at the cabinet with their own button combo before
EmulationStation starts, and each profile can then start games only inside its
play hours and while it has time left. It ships dark: nothing changes until the
`arcade-profiles.enforce` flag is on.

Built: sign-in (M-1), hours and time limits (M-2), the admin on the owner's
computer (M-3), the high-score screen with score owners (M-4), the launch
checks for turning it on at the real cabinet (M-5, see Launch below), quick
switch and who is playing (M-7), the screen saver with scores and guide (M-8),
the usage view in the admin (M-9), idle sign-out (M-10), saves per
profile (M-11), the fixes for the switch flash, the bar in games and the
lost save state (M-12, below), the parents' phone page: extra time, take
time away, pause and resume (M-13, M-15), with free sessions, quitting a game
left idle, and names for guests' high scores.

## The flag

`config/cabinet.json` on the Pi:

```json
{ "arcade-profiles.enforce": false }
```

- **Off** (default, and if the file is missing or broken): the cabinet boots
  straight into EmulationStation and plays exactly as before.
- **On**: the sign-in screen comes first, and games are held to the signed-in
  profile's hours and time limit. Quitting EmulationStation
  (Start → Quit → Quit EmulationStation) goes back to sign-in for the next player.

Turn it on or off from the admin on your computer (below). The cabinet reads it
each time EmulationStation quits, both ways, so a change takes effect at the
next quit with no restart: turned on, the next quit goes to sign-in; turned
off, the next quit drops to the console, as quitting did before profiles.
Mid-session nothing changes.

## Profiles and combos

`config/profiles.json` holds the shipped profiles: Matt (owner), Theo, John and
Guest. Change them from the admin on your computer (below); nothing at the
cabinet can change them.

| Profile | Combo (shipped default — change these) |
|---------|------|
| Matt  | Up, Up, Down, Down, 1, 2 |
| Theo  | Left, Right, Left, Right, 1 |
| John  | Right, Left, Right, Left, 2 |
| Guest | Start |

Rules, checked when the sign-in screen loads:

- A combo is up to 8 inputs pressed one after another: joystick directions, buttons 1–6, Start.
  The admin names the buttons by the letter on the panel: 1 Y, 2 X, 3 L, 4 B, 5 A, 6 R
  (top row Y X L, bottom row B A R); `profiles.json` keeps the numbers.
- Coin is never part of a combo. On the sign-in screen, Coin starts the combo again.
- No combo may be the start of another, since a combo signs in the moment it is complete.

## Hours and time limits

Each profile but the owner's has `limits` in `config/profiles.json`:

```json
"limits": { "hours": { "weekdays": "15:00-20:00", "weekends": "09:00-20:00" },
            "time":  { "minutes": 60, "per": "day", "rollover": false } }
```

- **hours**: `weekdays` (Mon–Fri), `weekends` (Sat, Sun), or a single day
  (`mon` … `sun`, which wins over its group). A value is `"HH:MM-HH:MM"`, a list
  of them, or `[]` for no play. A day not listed has no play.
- **time.minutes** per **time.per**: `"day"`, `"week"` (Monday to Sunday) or
  `"N days"` with `"from": "YYYY-MM-DD"`, the first day of the first N-day stretch.
- **time.rollover**: `true` adds what was left unused of the last period's
  minutes to this period (one period back only, so at most double).

Shipped: Theo and John 60 minutes a day, Guest 30 minutes a day, all 3–8 pm on
school days and 9 am–8 pm at weekends. Matt (owner) has no limits.

What the cabinet does:

- **Starting a game** checks the signed-in profile. Outside its hours, or with
  less than a minute left, the game does not start; the screen says why and when
  play is next allowed, for 10 seconds or until a button is pressed.
- **During a game** time is counted, and the game is stopped when the time left
  runs out or the play hours end, whichever is first; the screen says "Time is up".
- **A game left idle**, with no button pressed or joystick moved for
  **5 minutes**, is quit and its player signed out; "Who is playing?" comes up.
  The time since the last press is not counted. This applies to every profile,
  the owner included, and in free sessions. The game is quit as when time runs
  out, so progress not saved in the game is lost.
- Time counts from game start to game end, over every game and sign-in in the
  period. It is kept in `/home/pi/.pi-arcade/usage.json` and survives a reboot or
  power cut (losing at most 15 seconds).
- **Guest** has its own 30 minutes, and cannot play at all while Theo's or John's
  time is used up, so a player out of time gets nothing more by signing in as
  Guest. Guest plays again when that player's next period starts (for a daily
  limit, the next play hours).
- **Clock**: the Pi has no battery clock. Until it has set the time from the
  network (`timedatectl` says NTP synchronised), or if the clock reads earlier
  than the last game played, only the owner can play.
- The welcome screen after sign-in says the time left and until when, or why
  play is not allowed now.

Change them from the admin (below). A change applies to the next game, and to
a game already running within 15 seconds: raised, it plays on; lowered below
what was already played, it stops with "Time is up" and the time played
still counts.

## From a parent's phone (M-13, M-15)

The owner and the owner's wife can change a profile's time **for today** from
a phone on the home wifi, without the owner's computer. Open
`http://retropie.local:8090/` on the phone and sign in with your own PIN; the
phone stays signed in for 30 days (Sign out on the page ends it).

- **Give** +5, +15, +30 or +60 minutes for today: at most 60 extra minutes per
  profile per day (Q-9). Unused extra time ends at midnight; the next day the
  profile has its usual limit.
- **Take** 5, 15, 30 or 60 minutes off today. A take never goes below the time
  already played: with 10 minutes left, taking 30 takes 10. It ends at
  midnight.
- **Pause** a profile: it cannot start a game until a parent resumes it, and a
  game it is playing is stopped within 15 seconds ("Play is paused"; the time
  played still counts). A pause lasts across midnight until **Resume**. While
  a player is paused, Guest cannot play either (as when a player's time is used
  up).
- A game already running follows a change within 15 seconds: extra time lets it
  play on, time taken shortens it.
- The owner's own account cannot be given, reduced or paused from a phone.
- **Free session** (at the top of the page): start one for 30 minutes, 1, 2 or
  4 hours, and while it runs, play counts against nobody's time limit, daily,
  weekly or rolled over, and play hours do not apply (M-16, DEC-4). Anyone,
  Guest included, can play until it ends: a profile with no time left, Guest
  beside a used-up player, and anyone outside their play hours, at 9:00 pm or
  on a day with none. The cabinet says "Free session: time not counted". A
  game running as it ends goes on until the end of the profile's hours, so it
  stops at once when they are already over, and with whatever time the
  profile has left, else stops; the next start outside the hours is refused
  as usual. Choosing a length again sets a new end from now; **End free
  session** ends it at once. Pauses still apply, and the time still shows in
  the owner's usage view.
- Everything else (profiles, combos, hours, limits, high scores, enforcement,
  the PINs) is in the admin, which the owner can also open from the phone:
  see below.

Who can: only a phone signed in with one of the two parents' PINs, set in the
admin on the owner's computer (Parents' phones). PINs are 4 to 8 digits, kept
hashed on the cabinet, and the two must differ, so each change records which
parent made it (`/home/pi/.pi-arcade/adjust.json`). Five wrong PINs within 10
minutes lock signing in for 10 minutes. Changing a parent's PIN signs that
parent's phones out. The page answers only addresses on the home network.

The page is served by the `pi-arcade-phone` service (port 8090), which
`make install` sets up. With `arcade-profiles.enforce` off it serves nothing
but the admin (below): the page and its API answer 404, and nothing at the
cabinet changes.

### The admin on the owner's phone

The whole admin (the same page as on the owner's computer, below) is at
`http://retropie.local:8090/admin/`, or **Settings** on the phone page. Only
the owner's PIN opens it: the wife's PIN keeps the phone page and is refused
here. A phone already signed in as the owner goes straight in; otherwise the
page asks for the owner's PIN, which counts toward the same five-wrong-PINs
lockout. It works with enforcement on or off, so the owner can turn
enforcement back on from the phone. Like the phone page, it answers only
addresses on the home network. Changing the owner's PIN here signs this phone
out too; sign in again with the new PIN.

## At the cabinet

1. "Who is playing?" Enter your combo; a `*` appears per input.
2. A wrong combo says "Combo not recognised. Try again." Stopping for 5 seconds also starts over.
3. "Signed in: Theo", with the time left (or why play isn't allowed now). Press
   any button to play.

Combos are read only on the sign-in screen, which is not running while
EmulationStation or a game is, so a combo never fires inside a game. Anything
pressed together with Coin (the Coin + Start exit chord, Coin hotkeys) is ignored.

Who is signed in is kept in `/home/pi/.pi-arcade/session.json`.

### Switch player and who is playing (M-7)

- **Switch player:** hold **Coin on its own for 2 seconds** on the
  EmulationStation menu or the welcome screen. "Switch player: who is
  playing?" comes up and the next player enters their combo. EmulationStation
  keeps running underneath; after "Press any button to play" its menu is back
  where it was. Time already played still counts against whoever played it.
  Coin held with anything else (Coin + Start, Coin hotkeys) is not a switch,
  and Coin is not read for switching while a game runs.
- **Who is playing:** the welcome screen and a bar across the top of the
  EmulationStation menu name who is signed in and their time left, e.g.
  `Signed in: Theo | Time left: 40 min (play until 5:00 pm) | Hold Coin: switch player`.
  The bar is worked out again every 5 seconds and is hidden during games.

On the cabinet both come from `arcade_profiles.hud`, which
`arcade-session.sh` starts beside an EmulationStation under profiles and stops
when it quits (never with the flag off). It draws on a VideoCore dispmanx
layer above EmulationStation with the console font, and grabs the pad while
the switch screen is up so nothing pressed there reaches EmulationStation.
EmulationStation sees the Coin press that starts the hold, so its own Coin
(Select) menu may be open afterwards; Button 2 closes it.

### Idle sign-out (M-10)

A signed-in player who leaves EmulationStation (game list, home page, its
Start menu or the screen saver) with no game running and no button pressed for
**3 minutes** is signed out, and the sign-in screen ("Who is playing?") comes up
over EmulationStation, as for switch player; after the next player signs in,
the menu is back where it was. Any button pressed or let go inside the 3
minutes starts the count again. This count does not run during a game (a game
left idle has its own, above), and it starts again when one ends. The welcome
screen ("Press any button to play") left alone for 3 minutes goes back to
sign-in the same way. With the flag off nothing signs out. On the cabinet it
is `arcade_profiles.hud` again (`arcade_profiles.idle` holds the 3 minutes).

### Fixes found at the cabinet (M-12)

Causes found on the cabinet on 2026-11-28, not guessed:

- **The bar stayed on during games, and a save state was lost (F-7, F-8).**
  The hud told a game was running by a process named `runcommand.sh`, but
  RetroPie's `runcommand.sh` starts with `#!/usr/bin/env bash`, so its process
  is named `bash` (checked with `ps` on the cabinet). The hud never saw a game,
  so it kept the bar over every game, and in a game Coin held for 2 seconds
  (or 3 minutes without a press) brought up the sign-in screen over it with
  the pad grabbed: RetroArch then got no Coin + Button 6, and no state was
  saved. RetroArch itself saves and loads per profile: with the hook's save
  folders appended, Aladdin's state went to the profile's folder and loaded
  back (run on the cabinet, RetroArch 1.10). The hud now finds runcommand by
  its command line, so during a game nothing is drawn and Coin and idle are
  left to the game.
- **The switch screen flashed (F-6).** Each redraw of the layer took the old
  picture off in one display update and put the new one on in the next, so
  EmulationStation showed through for a frame each time; the switch screen
  redraws as it comes up, at each combo input, at the welcome screen and as
  it goes. Now the new picture replaces the old in one update, and the same
  picture is not drawn twice.
- **The bar sat about an inch below the top (Q-8).** The cabinet's
  `/boot/config.txt` has overscan on with `overscan_scale=1`, so the firmware
  draws everything, EmulationStation, games and the bar alike, inside a frame
  48 pixels in from each edge of the TV (`vcgencmd dispmanx_list`: games and
  the bar at `dst:48,48`). The bar is flush with the top of that picture;
  nothing drawn can go into the border (a layer placed above it is not shown
  at all). To put it on the TV's very top edge, set `disable_overscan=1` in
  `/boot/config.txt` and reboot; that makes EmulationStation and every game
  fill the screen too, flag on or off, so it is the owner's call and not
  done by `make install`. `make preflight` says where the bar sits
  ("screen edge").

## Saves per profile (M-11)

With the flag on, each profile's saved games are its own: Theo playing
Pokemon starts from his own save (or a new game), not Matt's, and his saving
leaves Matt's alone. That holds for both kinds of save:

- **In-game saves** (the game's own Save, kept in a `.srm`), and
- **save states** (Coin + Button 6 saves, Coin + Button 3 loads).

Where they are kept:

- **The owner** saves where games always have, beside each ROM
  (`/home/pi/RetroPie/roms/<system>/`). So every save already on the cabinet
  before this milestone is the owner's, and so is every save made with the
  flag off.
- **Every other profile**, Guest included, saves in
  `/home/pi/.pi-arcade/saves/<profile id>/<system>/`. The first time a player
  starts a game there is no save there yet, so it starts as a new game.
- **Arcade games** (lr-mame2003, lr-mame2003-plus, lr-fbneo): save states are
  per profile like every other game's, but their in-game save stays shared
  beside the ROM. For an arcade machine that is its high-score table and
  settings (`mame2003/hi`, `nvram`), which the high-score screen reads and
  credits to whoever set the score.
- **LBreakout2**: its Resume Last Game (`~/.lgames/lbr2_save_*`) is per
  profile. For a profile other than the owner the owner's file is moved aside
  before the game and the profile's put in its place, and after the game they
  swap back (`saves/live.json` notes a swap in progress; after a power cut
  mid-game it is put right at the next boot or game). Its settings are shared.
- **Space Cadet Pinball** keeps no saved game, only its settings and its own
  high scores, so there is nothing to keep apart.

With the flag off nothing changes: every game saves beside its ROM as before.
Removing a profile in the admin leaves its saves in `saves/<profile id>/`;
a new profile given the same id later would find them.

On the cabinet `scripts/runcommand-onlaunch.sh` (linked by `make install`
into `/opt/retropie/configs/all/`, beside the start and end hooks) runs just
before the emulator starts, after runcommand has written the RetroArch config
it appends to the game's command (`/dev/shm/retroarch.cfg`). For a profile
other than the owner it adds `savefile_directory` and `savestate_directory`
there (`arcade_profiles.saves`); for the owner, and with the flag off, it adds
nothing. If it fails, the game is stopped rather than started on the owner's
saves. `make preflight` checks it is linked ("game hooks").

Simulator: the game list has Pokemon Emerald. Button 1 wins a badge, Button 5
saves in the game (read back the next time it starts), Coin + 6 saves a state
and Coin + 3 loads it. Aladdin, a Mega Drive game, has save states only:
Button 1 clears a level, Coin + 6 saves a state and Coin + 3 loads it. The
side panel's **Saved games** lists every save on the simulated cabinet: the
owner's in `roms/<system>/`, everyone else's in `saves/<profile>/<system>/`.
Each start of `make sim` clears them.

RetroArch 1.10 on the cabinet honours the appended save folders: checked
2026-11-28 by saving and loading an Aladdin state with them appended (M-12).
Not yet checked: LBreakout2's save file name, read from the game binary
(`lbr2_save_%d` in `~/.lgames`), not from a saved game.

## High scores

With the flag on, a sign-in screen left alone for 30 seconds (nothing entered)
turns into the high-score screen: every score at once, a line each with the
game, its top score and the profile that holds it (`-` for none), in two
columns once there are more than 24. The second highest scores follow on a
screen of their own, then the third, 10 seconds each. Any button brings sign-in back; that press is not part of a combo. With no high
scores yet, sign-in stays up. With the flag off there is no sign-in screen and
so no high-score screen: the cabinet behaves as before.

Where the scores come from: the games keep their own, and
`config/hiscores.json` says where the scores are in each save. All the
positions are checked against copies of the cabinet's saves
(`tests/fixtures/cabinet-saves`).

| Games | Saved in |
|-------|----------|
| Pac-Man, Galaga, Donkey Kong, Space Invaders, 1942, Dig Dug, Frogger, Mario Bros., Street Fighter II | `mame2003/hi/<game>.hi` |
| Centipede, Joust, Q*bert, Metal Slug, 2, X and 3 | `mame2003/nvram/<game>.nv` |
| LBreakout2 | `/var/games/lbreakout2.hscr` |
| Space Cadet Pinball | `~/.local/share/SpaceCadetPinball/imgui_pb.ini` |
| Tony Hawk's Pro Skater 2, the top score of each of the 8 career levels | every profile's memory card; the best of them counts |
| Apotris, Blitz mode only | every profile's `Apotris.srm` (the owner's in `roms/gba/`); the best of them counts |

The MAME folders are under `/home/pi/RetroPie/roms/mame-libretro/`; a game
switched to lr-mame2003-plus in the runcommand menu saves under
`mame2003-plus/` instead, and the cabinet reads whichever save was written
last. A save is written when the game exits. Tony Hawk's records reach the
memory card only when the game saves there (its save or autosave).

A coin buys a longer game, so a score is only listed where that is either
impossible or visible. Street Fighter II and the Metal Slugs count the
continues used in the score's last digit, and the table shows it ("+4 coins";
9 means 9 or more). Teenage Mutant Ninja Turtles and Marvel vs. Capcom leave
no such mark and are not listed. Tecmo Bowl keeps rankings rather than a
score. Console games other than Tony Hawk and Apotris keep no score once
powered off, or keep times rather than scores, and are not listed.

Apotris keeps a table for each of its modes; only Blitz, the two-minute score
attack, is shown. A score is saved once the name is confirmed with Start;
quitting before that loses it.

Joust and Q*bert are decoded from the structure of their saved tables and have
not yet been compared with the game's own high-score screen.

Second and third places come from the game's own table, factory records
included. Pac-Man and Space Invaders save only one score, so they are on the
first screen only. A Space Cadet Pinball score is recorded at game over, once
**X** (Button 2) confirms the name box; quitting before that loses it.

A score held by Guest can carry the visitor's own name (up to 8 characters),
typed beside it in the admin; the high-score screen shows it instead of
"Guest". The name stays with that score as it moves down the places.

Before each game the
cabinet reads the scores; after it, a new score is credited to the profile that
just played, and one it pushed down a place keeps its holder. Second and third
places already on the cabinet when first read hold no profile. A top score that changed while the flag was off
(including every score already on the cabinet at launch) is noted with no
profile at the first game start, for the owner to give to someone in the admin.
Who holds what is kept in `/home/pi/.pi-arcade/scores.json`.

Not yet checked on the cabinet: that a game stopped because time ran out still
saves its table.

## Screen saver with scores and guide (M-8)

With the flag on, EmulationStation's screen saver shows the high scores and
the cabinet guide instead of only dimming the screen. Start it from the home
page (the system carousel) with **Coin** ("launch screensaver"); it also
comes on by itself when EmulationStation has been idle for its screen saver
time (5 minutes on the cabinet).

- It rotates: the table of every high score, naming the profile that holds
  each, then the second and third highest, 15 seconds each; then one page of the cabinet guide for 10 seconds; then
  the scores again and the next guide page. With no
  high scores yet it shows only the guide.
- The guide pages are read from `docs/cabinet-guide/guide.html`, the same file
  the printed guide comes from, one page per card: each "What should I play?"
  list (a long one takes two pages), the controls and Coin hotkeys, and each
  system's game moves. The paper score board is left out; the screen saver
  shows the real scores. Edit the guide and `make deploy`; the next screen
  saver shows the change.
- **Any button** returns to the menu, and that press does nothing else.
- Holding Coin on the home page still switches player (M-7): the Coin press
  launches the screen saver and, held for 2 seconds, sign-in comes up over it.
  On the cabinet EmulationStation's own (dimmed) screen saver is then still on
  under the menu until the next button; the simulator goes straight back to
  the home page.
- **Flag off**: nothing changes; the screen saver dims the screen as before.

On the cabinet: EmulationStation runs `scripts/es-screensaver-start.sh` and
`es-screensaver-stop.sh` (linked by `make install` into
`/opt/retropie/configs/all/emulationstation/scripts/screensaver-start/` and
`screensaver-stop/`, as `arcade-profiles.sh`) when its screen saver starts and
stops. Unless EmulationStation was started under profiles they exit at once;
under profiles they create and remove `/home/pi/.pi-arcade/screensaver`, and
`arcade_profiles.hud` draws the rotation full screen over EmulationStation
while that file is there, with the console font, as it draws the bar.
`make preflight` checks both are linked ("screen saver").

Not yet checked on the cabinet: the event scripts firing on the real
EmulationStation (RetroPie's stable build from December 2021 has them) and
the rotation drawn over its screen saver.

## Admin, from the owner's computer

```bash
make admin PI_HOST=pi@retropie.local      # then open http://127.0.0.1:21010
```

The admin page shows what the cabinet has and changes it:

- **Profile enforcement**: turn `arcade-profiles.enforce` on or off.
- **Profiles**: each profile's name, combo (pressed into the page with the
  cabinet's inputs, buttons named A B X Y L R as printed on the panel), play hours (weekdays, weekends, or one day different) and
  time limit (minutes per day, week or N days, with rollover). Add a player or
  remove one. **Save to cabinet** checks the change first; a combo that clashes,
  hours that end before they start, a missing owner or the like is refused with
  the reason, and the cabinet keeps what it had.
- **High scores**: each game's top score and who holds it. Pick a different
  profile (or No profile) and it saves to the cabinet at once; the high-score
  screen shows it on its next turn. For Guest, type the visitor's name in the
  box beside it. **Reload from cabinet** picks up scores set
  since the page was opened.
- **Usage** (only while enforcement is on): how many times each profile played
  each game and for how long, per profile with its total, then every game
  across all profiles. Each game is recorded under the system and ROM
  runcommand starts, named from EmulationStation's gamelist, else
  `config/hiscores.json`, else the ROM's file name. Plays recorded before games
  were named show as Unknown game. Read only; the cabinet shows no such view.
- **Parents' phones** (only while enforcement is on): the names and PINs of
  the two parents who can use the phone page (you, and your wife). A PIN field
  left empty keeps the PIN set; **Save phone PINs** saves both at once. The
  section says the address to open on the phone.

It reaches the cabinet over SSH (the computer needs passwordless SSH to the
Pi) and runs `python3 -m arcade_profiles.settings` there, which checks the
change again and writes it to `/home/pi/.pi-arcade/cabinet.json` and
`profiles.json`. Those win over the shipped `config/` files and are outside the
repo copy, so `make deploy` never undoes them. The admin listens on
127.0.0.1 only, so no other device on the network can reach it, and the
cabinet's controls have no way to change any of this. Deploy this version to
the Pi first (`make deploy`).

- Combos: the sign-in screen picks up a change while it is showing.
- Removing a player signs them out at once: on the welcome screen they are back
  at sign-in, at the game list their next game is refused ("Profile removed"),
  and a game they are playing is stopped within 15 seconds.
- Hours and time limits: the next game, and a running game within 15 seconds.
- The flag: the next time EmulationStation quits.

## Install

`make deploy-install` hooks `scripts/arcade-session.sh` into
`/opt/retropie/configs/all/autostart.sh` (the original is saved as
`autostart.sh.pre-profiles`). With the flag off the script runs
`emulationstation` as the original line did; when it quits, the script checks
the flag once more and, unless the owner turned it on meanwhile, ends there
with EmulationStation's exit status, as before.

It also links `scripts/runcommand-onstart.sh`, `runcommand-onlaunch.sh` and
`runcommand-onend.sh` into `/opt/retropie/configs/all/`, which RetroPie's
runcommand runs before every game, just before its emulator starts, and after
it. They do nothing unless EmulationStation was started by
`arcade-session.sh` with the flag on (it sets `ARCADE_PROFILES_ENFORCED=1`), so
with the flag off games launch exactly as before. If either file already exists
and is not a link, the installer leaves it alone and warns.

## Launch (M-5)

Turning it on at the real cabinet. Steps 1–3 change nothing players see while
the flag is off; step 4 is the switch.

1. `make test-pi`: runs every test on the cabinet's own Python (3.7) from a
   copy in `/tmp`, removed afterwards; the cabinet's install is untouched.
2. `make deploy-install`: copies this checkout to the cabinet and hooks
   arcade-session.sh and the game hooks in (above). With the flag off the
   cabinet still plays as before.
3. `make preflight`: changes nothing; checks the cabinet is ready and says what
   to fix. Each line is `ok`, `FAIL` with what to do, or `info`:
   - **cabinet / deployed**: reachable over SSH, and running this checkout.
   - **autostart / game hooks / screen saver**: what `make install` sets up.
   - **controls**: the panel's pad is there, so players can sign in.
   - **sign-in font**: the large console font for reading from across the room.
   - **clock**: set from the network (until it is, only the owner can play).
   - **time zone**: the cabinet's is this computer's. Play hours are the
     cabinet's clock hours, so a cabinet on another time zone opens and closes
     play at the wrong time. The fix it prints is
     `sudo timedatectl set-timezone <yours>`, run on the cabinet (`make ssh`).
   - **high scores**: each game's save and its top score, or that it has none yet.
   - **phone page**: the `pi-arcade-phone` service is running, and whether
     both parents' PINs are set (set them in the admin, Parents' phones).
   - **profiles / flag**: what the cabinet will use, and whether the flag is on.
   Run it again until nothing fails.
4. `make admin`, open http://127.0.0.1:21010 and turn **Profile enforcement**
   on. At the cabinet, quit EmulationStation once (Start → Quit → Quit
   EmulationStation): sign-in comes up and stays from then on, through reboots.
5. Walk it at the cabinet: each player signs in with their combo and sees their
   time left; a game outside the hours or with no time left is refused; Guest is
   paused while a boy is out of time; a change in the admin reaches the screen
   already up; the high-score screen comes up after 30 seconds idle; give the
   launch-day scores (held by no profile) to their players in the admin.

To switch it back off at any time: **Profile enforcement** off in the admin,
then quit EmulationStation once; the cabinet plays as before profiles.

## Simulator

`make sim`, then open http://127.0.0.1:21000. It runs the same sign-in and
play-rules code in front of a stand-in EmulationStation. `make sim-flag-off` uses
the shipped config (flag off). Keyboard: arrows, 1–6, Shift = Coin, Enter = Start.

`make admin-sim` (in a second terminal, after `make sim`) runs the admin
against the simulator's cabinet at http://127.0.0.1:21010, through the same
settings command the Pi runs. The simulator keeps its cabinet's settings in
`.sim-cabinet/` (`SIM_DIR`); each start of `make sim` resets them from
`config/` and forgets every play, and a power-cycle keeps them. To run both
simulators at once, give the second its own `SIM_DIR` and `PORT`, and point
`make admin-sim` at it with the same `SIM_DIR` and another `ADMIN_PORT`.

The side panel (simulator only) sets the cabinet clock, lets time pass (+1 min,
+10 min, +1 hour, which also counts toward a running game), turns network time
sync off and on, and shows each profile's time used and left. It starts at the
real time with a fresh, empty play record each run. Setting the clock earlier
than a game already played makes the clock untrusted (only the owner plays),
as on the cabinet; **Clear play record and power-cycle** starts over.

Parents' phone page: http://127.0.0.1:21000/phone/ is the cabinet's phone page
for the simulated cabinet, on its clock (a phone-width browser window shows it
as a phone would). Sign in with `1234` (Matt, the owner) or `5678` (Mom, the
owner's wife), from `config/phone.dev.json`; each start of `make sim` resets
them and forgets every grant, take, pause and free session. The side panel's time left
follows a change at once. With `make sim-flag-off` the page is a 404.
`make admin-sim` shows and changes the two PINs under Parents' phones.

Screen saver: Button 2 on the game list goes back to the home page, and Coin
there launches the screen saver. Flag on (`make sim`) it alternates the high-score
table and the guide pages; flag off (`make sim-flag-off`) it dims the home
page. Any button returns.

Idle sign-out: sign in, then press **+1 min** three times in the side panel
(those clicks are not cabinet input); the sign-in screen comes up. A button in
between starts the 3 minutes again. In a game it takes five: the game is quit,
the player signed out and that time not counted. So to see time run out in a
game, press a button between advances of less than 5 minutes.

The stand-in games score points (Button 1: 100, Button 2: 1,000) for Pac-Man,
Galaga, Donkey Kong and Space Invaders, up to the most each game's save holds
(9,999 for Space Invaders), and on exit save a new top score to
`hi/` in the simulator's cabinet the way the MAME core does; the real
high-score code reads it from there. The side panel lists the high scores and
who holds each. Each start of `make sim` clears them.
