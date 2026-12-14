# NFL DFS Lineups — User Manual

## One-time setup (already done if Claude set it up with you)
Run these in Terminal, in the NFL_DFS folder:
1. Turn on the weekly schedule: `bash scripts/install_schedule.sh`
2. Let the Mac wake itself before each run: `sudo pmset repeat wakeorpoweron TRU 08:55:00` (it asks for your
   Mac password). Check it with `pmset -g sched`; stop it with `sudo pmset repeat cancel`.
3. Let the app read your Downloads folder. If the sidebar ever says **"Results import failed: PermissionError"**:
   open **System Settings → Privacy & Security → Full Disk Access**, click **+**, press **⌘⇧G**, paste
   `/Library/Frameworks/Python.framework/Versions/3.14/Resources/Python.app`, click **Open**, then switch it on.
4. Stay logged in on the Mac and keep it plugged in — scheduled runs only happen while you're logged in.
5. For My Results, add one line to `env.txt`: `DK_USERNAME=<your DraftKings username>`. The app shows a reminder
   in the sidebar if it's missing. The username stays on your Mac and is never published.
6. The NBA schedule (2:00 PM and 6:30 PM ET) is installed by the same `bash scripts/install_schedule.sh`.
7. The Mac app keeps the Mac awake while it's open. Quit it when you're done: **Ctrl+C** in its Terminal
   window, or run `pkill -f "streamlit run app.py"`.

## What happens automatically each week
| When | What your Mac does |
|---|---|
| Tuesday 9:00 AM | Downloads this week's DraftKings salaries and last week's NFL stats, fills in last week's actual points, publishes to your phone |
| Thursday 9:00 AM | Gets Vegas lines, builds every contest type's lineups for the main slate, then the week's other slates, publishes to your phone |
| Sunday 9:00 AM | Re-checks injuries and lines, rebuilds (main slate, then the other slates), publishes |
| Sunday 11:45 AM | Re-checks injuries after inactives are announced, rebuilds (main slate, then the other slates), publishes |
| Every NBA day, 2:00 PM and 6:30 PM ET | Builds the NBA slates and publishes (see 🏀 NBA below) |
| Whenever a results file lands in Downloads | Imports it and updates the report card |

Your Mac should be plugged in. It wakes itself 5 minutes before each NFL run (not before the NBA runs, so keep it
awake then).

## Your 2 minutes on Sunday
1. Open the app — on your phone (https://nfl-dfs-optimizer.streamlit.app/) or on the Mac (double-click **Launch_NFL_DFS** on the Desktop; it starts or restarts the app at http://localhost:8502).
2. In the DraftKings app choose **Classic** and the **Sunday 1:00 PM main slate**, then pick the matching **Classic contest type** in this app (top of the page). Showdown Captain Mode, Tiers, Pick6 and other game styles aren't supported yet.
   The app's main slate is DraftKings' plain Sunday 1:00 PM slate, not the "(Sun-Mon)" or "(Early Only)" versions.
   Playing a different Classic slate (Thanksgiving, Sun-Mon, Early Only, Primetime…)? Use the **Slate** picker at the
   top of the NFL page; it appears when other slates exist this week and opens on the Sunday main slate. Other
   slates are built lighter (fewer simulations and candidate lineups), so treat them as a bit rougher.
3. Use the ⭐ **Recommended** lineup, or build your own in 🛠 **My Lineup**.
4. Click **Download** and upload that CSV on DraftKings (Lineups → Upload Lineups).

## Building your own lineup (🛠 My Lineup)
- Click a slot on the left → the right side shows who can fill it. Click a player to swap him in.
- Or click a player on the right → slots he can't fill turn gray. Click a highlighted slot.
- Or drag a player onto a slot. On a phone, tap instead of dragging.
- The salary bar turns red over $50,000 and the download button turns off until you fix it.

## Tweaking the recommended lineup (🔁 Tweak & Rebuild)
Use this when news breaks or you have a hunch, e.g. a recommended player is questionable with an injury.
- Pick the contest type at the top as usual.
- **✖ Exclude players:** anyone you don't want. **🔒 Lock players:** anyone you must have.
- Click **🔁 Rebuild … lineup with my locks**. It re-picks the other spots around your choices in a few seconds
  (it works on the phone too).
- **Send to 🛠 My Lineup** copies the new lineup there to fine-tune or download for DraftKings.
- The full list of players (filters and sort) is below, under **All players**.

## What the colors and labels mean
Open **ℹ️ Key** in the app. Short version: 🔥 Chalk = most people have him; 💎 Contrarian = few do.
Green matchup = soft defense, red = tough defense.

## After Sunday's games (optional, 2 clicks)
Follow **📥 How to import last week's results** in the app's sidebar. The 📈 report card then shows how
close the projections were. After 3 imported weeks, ownership estimates start learning from your results.

## 📒 My Results
The **📒 My Results** tab keeps a record of your contest entries and how each player did.

**What fills in by itself.** After you export a contest's standings (the sidebar import guide), the app finds your
entries and fills in the place, your points, which app lineup it was (if any), and actual vs. projected points.
An entry made from any of the slate's builds (Thursday, Sunday 9:00 or Sunday 11:45) is recognized, even if a
later rebuild changed the lineup. If the app saw that contest in the DraftKings lobby, the entry fee and contest
name fill in too. If it can't tell the contest type, the entry shows **Type not set**.

**Fees and winnings.** Download your **entry history** from DraftKings (`draftkings-contest-entry-history.csv`, from
the same My Contests page's history view). It imports by itself from Downloads (the file is then moved out of
Downloads into `data/raw/entry_history/`, as are standings files into `data/raw/standings/`), in either order with the standings,
and fills in fee, winnings, place and points for every NFL Classic entry. DraftKings' numbers replace anything you
typed for fee and winnings.

**Typing winnings (Mac only, the fallback).** If you don't have the entry history yet, open the entry, fill the
boxes (winnings, and entry fee or contest type if they're blank), then **Save**. Only the boxes you change are saved; a
blank fee or a **Type not set** you leave alone stays blank. If saving worked but the phone copy couldn't be
updated, you'll see a yellow warning instead of the green "Saved". A 💲 marks entries still waiting on winnings.
For a contest you didn't export, use **➕ Add entry by hand**.

**My Lineup downloads.** Lineups you download from 🛠 My Lineup on the Mac are remembered, so those entries show
**My Lineup build**. Downloads made on your phone can't be remembered.

**Player history.** Pick a player to see his weeks. **Every slate the app projected** shows all weeks; **Only my
entries** shows just weeks you played him. Actual points fill in after the Tuesday run (which also publishes
them to your phone); actual ownership fills in after a standings import.

**Season filter.** Seasons are NFL seasons: games in January (weeks 17-18) count toward the season that started
the previous September.

**On your phone** My Results is read-only and says "Edit on your Mac".

## 🏀 NBA
Use the 🏈 / 🏀 pages in the left-hand menu to switch sports. The 🏀 NBA page works like the NFL one.
- **Top of the page (both sports):** the title, then one row with **Last refreshed**, the refresh button
  (**⟳ Refresh** on the Mac, **🔄 Get latest** on your phone) and the **✅ Everything refreshed** checklist, then one
  row with the **Slate** and **Classic contest type** dropdowns and the **ℹ️ Key**.
- **Automatic builds:** every NBA day at **2:00 PM** and **6:30 PM ET** your Mac pulls DraftKings salaries,
  injuries and Vegas lines, builds the lineups, and publishes them to your phone. On days with no NBA slate
  nothing runs. Keep the Mac plugged in, or at least with the lid open, at those times. These times follow the Mac's clock,
  so set the Mac to Eastern time.
- **Slate picker:** the page opens on the slate that still has games to play (the earliest one whose first game
  hasn't tipped; once everything has started, the latest one that still has a game left). Choose Main, Night or
  Late Night. After a slate's first game starts, DraftKings drops it from its lobby, but the app keeps it for the
  rest of the day so you can still use it.
- **Games list:** each slate shows its games as tip time · matchup · total · spread. Games that have already started
  are grayed out.
- **Refresh warning:** if a game tipped off after the lineups were built, you see "⚠ Built before X tipped off"
  with the tip time. For the latest news click **⟳ Refresh NBA now** on the Mac, or **🔄 Get latest** on your phone.
  After the 6:30 PM build the warning comes back each time a later game tips. If no news has changed, you can
  ignore it.
- **Matchup column:** "vs BOS · Good · 8th-easiest for G" — DraftKings points that opponent allowed to the
  player's position group (guards, forwards or centers) over its last 10 games, ranked 1–30 (1st = gives up the
  most = easiest). Green is a good matchup, red a tough one. A player listed at two positions (PF/C) is rated at the
  first one. It updates with each build and is for information only: projections don't use it. If the stats
  download fails you just see "vs BOS" with no color.
- **⭐ Recommended:** the best lineup for the slate, with swap suggestions. ▲ means the swap scores better,
  ▼ means it scores worse. Click **Download** to get the CSV for DraftKings.
- **🛠 My Lineup:** build your own. Slots are PG, SG, SF, PF, C, **G** (a PG or SG), **F** (an SF or PF) and
  **UTIL** (anyone).
- **🔁 Tweak & Rebuild:** exclude or lock players and rebuild, same as the NFL page.
- **Injuries:** players listed Out are left out. Questionable / Game-Time Decision players are flagged. If you
  lock a player who is Out, your lock wins and the page shows a ⚠.
- **Late news:** on the Mac, click **⟳ Refresh NBA now**.
- **🔄 Re-pick open games** (late swap): once some games on the slate have started, a button appears on
  ⭐ Recommended and 🛠 My Lineup. It rebuilds the lineup around what already happened. On 🔁 Tweak & Rebuild
  there is no extra button. After a tip, **🔁 Rebuild** keeps the players whose games have started in their slots
  and re-picks only the rest. It works from your 🛠 My Lineup if you sent a lineup there, and otherwise from the
  recommendation on screen.
  - If the slate was rebuilt after its first game tipped, you see "This slate was rebuilt after X tipped…". The
    recommendation may then not be the lineup you entered. Put your real entry in 🛠 My Lineup and re-pick there.
  - Players in games that have started stay in their slots and are marked **⏱**. Only spots whose game hasn't
    tipped can change.
  - Players who are Doubtful, Out or on IR are never suggested.
  - The new lineup may cost less than the app's usual **$49,000** minimum, because DraftKings has no minimum.
    When that happens the page says so.
  - **↩ Back to the original** puts the first lineup back. **Download** always uses the lineup you are looking at.
  - One-player swap suggestions after tip-off skip started players, and are hidden while a re-pick is showing.
  - Injury backups after tip-off never involve players whose game has started.
- **Matching your real DraftKings entry:** send your actual lineup to 🛠 My Lineup, and the re-pick starts from
  it. Or, on 🔁 Tweak & Rebuild, lock the ⏱ players you really have. Started players can be locked but not excluded
  (they are already in the books).
- **Slate picker note:** if DraftKings listed a slate that the app hasn't built yet, a gray line under the picker says
  "Not built yet: …" with the slate names. They show up after the next build.

### 📒 My Results (NBA)
The 🏀 NBA page has its own **📒 My Results** tab. It looks and works like the NFL one.
- **One download fills both sports.** Download your DraftKings **entry history** once (from any sport). The app
  files your NFL rows under 🏈 and your NBA rows under 🏀, with fee, winnings, place and points.
- **Standings add the lineup.** When you download an NBA contest's standings, the app adds your lineup, your
  actual vs. projected points, and whether it was the app's lineup. This works if you download a contest's standings
  within a week of the games. If a file matches neither sport's slates, it is set aside and the sidebar says why.
- **Filters:** **Season** (NBA seasons run October to June and read like "2026-27"), **Contest type**, and **Slate**
  (Main, Early, Late and so on). **Unknown slate** means the app never saw that contest in the DraftKings lobby.
- **Lineup labels:** **Recommended …** or **Alternate …** (one of the app's lineups), **My Lineup build** and
  **Late-swap re-pick** (only for lineups you downloaded on the Mac, since the phone can't remember downloads),
  **Not from the app**, and **No standings imported** (the entry is known from the entry history only).
- **Off days:** you can open My Results on days with no NBA slate.
- **Editing is Mac-only.** Typing winnings or adding an entry by hand works on the Mac; the phone is read-only.

## 🩹 Injuries
Works the same on the 🏈 NFL and 🏀 NBA pages.
- **Chips next to a name:** yellow **Q** / **GTD** = questionable or game-time decision, orange **D** = doubtful,
  red **OUT** / **IR**, gray **P** = probable. Beside it, **📰 leans in** means the latest news says he is expected
  to play; **📰 leans out** means the news says he won't.
- **How the app reads the news:** it only counts statements about the game itself ("expected to play",
  "ruled out", "won't suit up"). Practice notes alone (a missed practice) never count as out, and "expected to
  play" beats a missed practice. News about a future game, or a negated line, is not counted.
- **What is never recommended:** Doubtful, Out and IR players, and questionable players whose news says they
  won't play.
- **Questionable players** count at 85% of their usual projection and sit out in 15% of the simulations, so
  the app uses one only when he is clearly better value than the healthy options.
- **🩹 Injury watch** (box on the page): each tagged player in the recommended lineup (and in the alternates #2 and #3)
  with the latest news, how old it is, a **Full story** link, and a backup line, "If X sits: ...". The best
  healthy like-for-like swap is shown first. If a **two-player rework** that spends the leftover salary beats it by
  at least 0.5 percentage points, it is shown under it ("Or, using the extra salary: ..."); if no single swap fits,
  the rework is shown alone. Each has an **Apply** button that copies it into your **🛠 My Lineup**.
- **Hover a player name** under a recommended lineup to see the latest news. On the phone there is no hover, so
  use the Injury watch box.
- **Your own picks:** if you choose (or lock) an injured player, he stays in your lineup with a **⚠** and a
  suggested backup. The app never removes him for you.
- **Filter:** tick **Injured / questionable only** in the player pool to see just those players.
- **When it updates:** on every scheduled build and every **Refresh** (Mac button or phone "Get latest").
  News the app can't fetch just shows no news line; the tag from DraftKings still applies. A run spends at most
  about 2 minutes on news. "Injury news unavailable (ConnectionError)" in **What refreshed** usually means the Mac
  was asleep (on battery with the lid closed) during a scheduled run; click Refresh once it's awake.

## If a scheduled run was missed
- **Best setup on run mornings (Tue/Thu/Sun):** Mac plugged in, or at least with the lid open. Each scheduled run keeps the
  Mac awake while it works (even on battery), but a closed lid on battery forces sleep and the run crawls along in
  short bursts (in October a 2-minute build took 3½ hours that way).
- **Mac asleep:** the missed run happens as soon as it wakes.
- **Mac off or logged out:** the run doesn't happen.
- Each later run catches up: Thursday covers a missed Tuesday, Sunday 9:00 covers a missed Thursday, and
  Sunday 11:45 covers a missed 9:00.
- **How to notice:** look at the header. Under **Last refreshed** a short **What refreshed** list shows each step
  (✅ refreshed, ⏭ already current, ⚠️ partly refreshed, ❌ failed) and whether the phone app was updated; it opens by itself when
  something didn't refresh. **Last refreshed** shows when the lineups were last built; its color is
  green under 1 hour old, orange under 1 day, red older. **Next automatic refresh** shows when the next run is due.
- **What to do on the Mac:** open the app (double-click **Launch_NFL_DFS** on the Desktop) and click
  **⟳ Refresh data now** (it also rebuilds the other slates, so it can take several minutes; it waits up to an hour). Or in Terminal, in the NFL_DFS folder: `./py run_pipeline.py --stage sunday`
- **On the phone:** **🔄 Get latest** only loads what the Mac has already published. If the time is still old,
  check injuries yourself before entering.

## If something goes wrong
- **A red banner at the top** says which step failed and what to do. Most fix themselves on the next run.
  The **What refreshed** list under **Last refreshed** shows which parts did and didn't update.
- **The phone app looks out of date after a code change:** in Streamlit Cloud choose **Manage app → Reboot app**.
- **"DraftKings returned something other than the salary CSV"**: on draftkings.com open any main-slate
  contest, click **Export to CSV**, then in the Mac app's sidebar use **Upload DKSalaries.csv**.
- **"The Odds API request failed"**: the monthly free limit may be used up (shared with the MLB app). The app
  reuses lines up to 48 hours old automatically.
- **"Results import failed: PermissionError"**: the Mac can't read your Downloads folder — follow step 3 of
  **One-time setup** above, then click **Check for results**.
- **"skipped … (wrong contest?)"**: that results file wasn't from the Sunday main slate (e.g. a showdown or
  another week). It was moved to `data/raw/standings/skipped`. Export last Sunday's **main-slate** contest
  instead.
- **The phone copy didn't update**: check `logs/pipeline.log` on the Mac for the `publish` line.

## Useful commands (Terminal, in the NFL_DFS folder)
- Run a stage now: `./py run_pipeline.py --stage thursday` (or tuesday, sunday, sunday_late, refresh, results, build, nba)
- Start the Mac app: `bash launch.sh` (or the Desktop launcher; re-create it with `bash scripts/make_desktop_launcher.sh`)
- Turn the schedule off / on: `bash scripts/uninstall_schedule.sh` / `bash scripts/install_schedule.sh`
- Logs: `tail -50 logs/pipeline.log`, `tail -50 logs/launchagent.log`, `tail -50 logs/streamlit.log`
