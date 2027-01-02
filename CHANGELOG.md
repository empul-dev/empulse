# Changelog

## Unreleased

- **Empulse speaks German.** Every page, message and error is translated. Texts that come from Emby, such as titles and names, stay as they are. Another language is one file, see [docs/translating.md](https://github.com/empul-dev/empulse/blob/main/docs/translating.md).
- **Everyone chooses their own language, date format, time format and start of the week,** under "Language & formats" in the user menu. The choice is the same on every device. Only someone who signs in with `AUTH_PASSWORD` has it in the browser. Without one, the language is that of the browser.
- Settings: the date format, time format and start of the week are defaults now, for everyone who has not chosen. They can also be "Automatic", which fits the language and region of each user. Saved settings stay as they are. If nobody has ever saved any, all three start as "Automatic". The timezone still applies to everyone.
- Unwatched and the pages of titles show dates in the chosen format, instead of always as 2026-02-28. "Last Seen" in the list of users has the day first if the date format has.
- **"Transcode Reasons by Client" and "Stream Type by Date" tell which devices it was.** Point at a part of a bar, or tap it, to see its devices and how many plays each had. Admins also see whose they are. A click, or a second tap, opens exactly these plays in the history. With the keyboard, the arrow keys choose a part and Enter opens its plays. The chosen period stays when you go back. In the chart of the reasons, a play now counts only once as "Other", and once for reasons with the same name, so some bars are shorter.
- Large numbers have a separator on every page, such as 14,108 or, in German, 14.108. On phones, a number stays beside its unit.
- Most pages take a little less time on the server, and pages without charts no longer load the chart library.
- Settings: the line below "Server Info" is gone, because it said nothing.
- **Diary: changing between the views is smoother, above all in Safari and on slower computers.** The colours behind the posters are only blurred once instead of for every frame, and look almost the same.
- Diary: the calendar opens sooner, because its posters are loaded before, and so are those of the months beside the open one. A slow poster holds up the change for 80 milliseconds at most, instead of 400, and fades in later.
- Diary: if the change still stutters, only the poster of the current entry flies, and if that is too much, the views change without an animation. This lasts until the tab is closed.

## 0.2.29

- **The new page "Diary" shows everyone what they have watched and when, with posters.** The timeline has one evening large and a film strip of all others, the calendar shows a month at a glance, and under "Titles" is every movie and series once, with all the dates on which you watched it. A bar at the bottom shows how much you watched each week and leads to any time with a click. You can search for a title in all three.
- The episodes of a series you watched on one day are one entry, with the name and time of each. A movie that took two evenings counts once, on the evening you finished it, and stays there if you play only the credits the next day. Titles you did not finish are marked with how far you got, and plays under 10 minutes are left out unless they finished the title.
- Diary: titles that are only marked as played in Emby are listed under "Titles" as "Seen according to Emby", without a date, because Emby cannot tell when that was.
- The diary goes back as far as your history, including imported plays, and keeps titles that are no longer in Emby. It covers all servers, and linked users have one together.
- Diary: a series that was removed from Emby and added again has its poster and leads to its page, also if nobody has watched it since. If Emby has several series of that name, the placeholder stays.
- Everyone sees only their own diary. Admins open the one of a user from the user's page. Signed in with `AUTH_PASSWORD`, "Diary" lets you choose a person.
- History: if someone stops a movie or episode after at least 80 % and goes on after a break of 4 hours or more, that is a play of its own. Until now it was added to the earlier play if the break was shorter than a day. Plays that are already in the history stay as they are.
- Posters no longer stay away or blurry after many of them were loaded within a minute.
- The menu is behind a button on windows up to 1255 pixels wide, because it has one more entry.
- Light theme: the background no longer ends below the content of short pages.
- Posters of titles that were deleted from Emby no longer slow down a page. Each took over a second, every time, and held up the other posters. Now the placeholder appears right away, and the browser keeps it for five minutes.

## 0.2.28

- **"Cleanup" shows admins what they can delete to free disk space.** It replaces "Unwatched" for them and lists the movies and series nobody has used for a long time, the largest first, with the size of each and of all together. Besides titles that were never played, it finds those last played long ago. What users watched before Empulse was installed counts too, because Emby is asked for the played status of every user. Titles that were played at an unknown time have a filter of their own. Each title links to its page in Emby. Empulse itself deletes nothing.
- With several servers, "Cleanup" shows the size on each. If a server does not answer completely, none of its titles are listed.
- Unplayed songs are no longer listed for admins. Normal users keep "Unwatched" as it is.
- Added `EMBY_EXTERNAL_URL`, for when your browser opens Emby under another address than Empulse, such as `https://emby.example.com` instead of a container name. The links in "Cleanup" lead there. Further servers have `EMBY_EXTERNAL_URL_2` and so on.
- Dropdown menus have an arrow. In browsers that allow it, such as Chrome, Brave and Edge, the opened list looks like the rest of Empulse.
- Dashboard: the cards of the active streams show resolution, codec and bitrate, and when the stream ends. For a transcode they also show what the player gets instead and why Emby transcodes, which was only in the history before.
- **The history and the cards of the active streams say what is converted.** Instead of "Transcode" for everything, there is "Video transcode" (red), "Audio transcode" (gold) and "Remux" (blue), where only the container changes and which costs next to nothing. A play that Emby calls "DirectStream" although it converts the sound counts as an audio transcode. This also applies to earlier and imported plays, as far as it was recorded; "Transcode" in grey means that Emby gave no details. Up to 0.2.26, Empulse recorded some transcodes as "Direct Play"; the history now shows their real kind where the details tell it.
- History: the filter offers all five kinds. A play that changes its kind keeps the most expensive one. The export has the kind as a further column, `stream_kind`.
- From this version on, Empulse records the format of the selected subtitles, whether they are an external file, and whether Emby converts video with hardware. Nothing shows this yet, but later versions can only explain what was recorded.
- Graphs: "Stream Type by Date", "Play Method", "Platform Stream Decisions" and "User Stream Decisions" tell the same kinds apart, in the same colours, also for earlier plays. Direct streams are teal now, because audio transcodes are gold. "Concurrent Streams" shows how many streams were video transcodes, the ones that keep a server busy, instead of all transcodes.
- **The new page "Transcoding" shows admins what makes their server convert video.** It lists the causes, the longest first: which device and app, whose plays, the reasons Emby gave, what the video was converted from and to, and how many hours it took. If three or more devices have the same app and the same reasons, they are one cause. A click on the plays opens the last 10. The charts "Transcode Reasons by Client" and "Stream Type by Date" have moved there for admins; everyone else still finds them in Graphs.
- "Transcoding" also says what you can check if the reason has a clear cause: the bitrate, the subtitles or a format the player cannot show. For the bitrate, it also names the limit of the user in Emby, if there is one and plays came from outside.
- "Transcode Reasons by Client" also counts plays that Emby calls "DirectStream" although it converts the sound, like the other charts.
- The menu is behind a button on windows up to 1180 pixels wide, because its entries no longer fit beside each other there.
- Graphs: "Source Resolution" counts wide movies as the format they were cut from. Before, a 4K movie with 3840×1600 pixels counted as 1080p, and one with 1920×800 as 720p. 1440p has its own share. This also applies to earlier plays.
- History: a play that Emby calls "DirectStream" keeps what was converted and why. Emby tells that only during the first seconds, and Empulse forgot it afterwards. Plays that are already recorded stay as they are.
- History: for a file with several audio tracks, the details show the track that was played. Before, it was always the first one. Plays that are already recorded stay as they are.
- **Security:** images from Emby are only shown in formats that cannot contain scripts. Before, an SVG image that someone opened on its own could run scripts with their rights in Empulse.
- Security: in the CSV export of the history, text that a spreadsheet would take for a formula has an apostrophe in front of it, because players choose their own names.
- Security: open pages get no more live updates once their session has ended, such as after the user was disabled. They reload and lead to the login.
- Security: if another Emby server replaces the only one while Empulse is running, users who signed in on the earlier one no longer see its titles.
- Security: a line break in the address of a title page can no longer forge an entry in the log.
- If Emby sends the same page of a library or of Playback Reporting again and again, Empulse stops with an error. Before, it kept asking forever.
- User and library pages: the posters under "Most Watched" lead to the page of the title. The whole card of a user leads to them, not only the name, also on the pages of titles.
- User and library pages: "Charts", "Most Watched" and "Most Active Users" say that they cover the last 30 days. Next to the totals of all time, their numbers looked wrong.
- User page: "Duration by Type" was empty. "Last Seen" is now "Last Played", because it is the last play, however short, while the list of users also counts logins.
- Dashboard: with "Play Duration", the most active libraries and platforms are ranked by duration too, and the label of the users no longer says "plays". Durations include the minutes, where 50 minutes were "0h" before. The libraries lead to their pages.
- Charts by type use the same names and colours on all pages. Live TV no longer has the colour of movies.
- History: sorting by title sorts episodes by their series, as the column shows it, not by the name of the episode. The platform of LG and Samsung TVs is recognized by the app, also if the device has a name of its own.
- History: if Emby did not tell the bitrate of a transcoded stream, the details no longer show that of the file instead. The same goes for the bit depth and dynamic range of converted video. Video and sound that are passed on show the bitrate of the file, not Emby's estimate.
- Item page: an episode without a series shows its plays. Before, it always had none.
- Library pages exist only for movies, TV shows and music. Any other address under `/libraries/` is not found, instead of showing an empty page.
- Fixed: if Empulse tried to save something while another part of it, such as an import or the repair of play times, changed the database, saving could fail from then on until a restart. No plays were recorded then, and nobody could sign in.
- Fixed: if the database was busy at the moment a play started or stopped, the play was recorded incompletely, so that a movie watched to the end could count as not watched. Empulse now keeps the play and saves it with the next poll.

## 0.2.27

- **Empulse can watch several Emby servers.** Add `EMBY_URL_2` and `EMBY_API_KEY_2`, then `_3` and so on. A selector in the navigation switches the dashboard, history, graphs, users, libraries and "Unwatched" between all servers and a single one, and is remembered in the browser. The pages of a single user or title and the year in review always show everything. With one server, there is no selector.
- A movie or series that is on several servers counts as one title when all servers are shown, and "Unwatched" then lists what nobody has watched on any of them.
- With several servers, everyone signs in with their name and password as before, and the login page does not reveal the servers. A server only gets passwords of names it has a user for. If the same name and password fit several servers, Empulse asks which one is meant, unless these users are linked or only one of them is enabled. The admins of the first server are the admins of Empulse. Everyone else sees nothing of a server they have no user on.
- **Users can be linked to one person.** With several servers, admins do this in the settings, where users with the same name are suggested. A linked person counts once in all statistics and rankings, has one user page and one year in review, and sees their own plays from all their servers, whichever they sign in to. Unlinking undoes it. Only titles hidden from the year in review or shown again meanwhile stay so.
- A server that is down does not disturb the others. One that is taken out of the settings keeps its plays and finds them again when it returns. The settings show the state of each.
- Graphs: "User Stream Decisions" no longer adds up two users who have the same name.
- Unwatched: a movie counts as watched if any of its versions was, also if their titles differ.
- Unwatched: a series or song is no longer missing because someone watched a movie of the same name, and the other way round.
- Unwatched: with one Emby server, a movie is no longer missing because someone watched another one with the same title from a different year.
- Unwatched: titles in other scripts, such as Japanese or Cyrillic, are told apart. Before, one watched series could hide all the others.
- Posters and other images are sent as `private`, so that a proxy in between does not keep them for other people.
- After a change to another Emby server, users who are not admins no longer see the libraries of the earlier one.
- **Users who are not admins now see only their own data.** Before, only the history and the pages of other users were closed to them, while the dashboard, graphs and other pages showed what everyone watches. Now their active streams, statistics, graphs and the numbers on movie, series and library pages cover their own plays, and "Unwatched" lists what they have not watched themselves. The list of users, everything that compares users (such as "Most Active Users" and "Most Popular Movies"), the user filter of the history and the pictures of other users are for admins only, and the menu has "My Stats" instead of "Users". Libraries and recently added titles stay visible to everyone. Nothing changes for admins, including the login with `AUTH_PASSWORD`.
- Settings: added "Import from Playback Reporting". It takes over the plays that this Emby plugin recorded before Empulse was installed, so that history, statistics and the year in review do not start empty. A check shows the plays per user first. Only plays from before the first one Empulse recorded itself are imported, so none counts twice. Importing again only adds what is missing, and a play you deleted does not come back.
- The progress of imported plays is estimated from their play time and marked with "≈" in the history details. It is unknown if the title is no longer in Emby, and such plays are left out of the completion chart. Live TV and users who are no longer in Emby are not imported.
- All imported plays can be removed again. A verified backup is created before every import and removal.
- Dashboard: while there are plays to import, admins see them on a timeline that leads to the import. It can be closed.
- The supplied `docker-compose.yml` now passes `AUTH_PASSWORD` on to Empulse. Before, the password from `.env` had no effect there.
- Login page: when a proxy in front of Emby answers with an error page instead of a poster, it is left out of the poster wall. Before, the page was kept and served as if it were a poster.
- Settings: the Emby server is shown with its state and, if it does not work, the reason. The connection test updates it.
- Login: someone who is no longer an admin in Emby is logged out within an hour and can sign in again as a normal user. Before, they stayed an admin until their session ended.
- Login: while Emby is down, a wrong `AUTH_PASSWORD` no longer leads to "Invalid username or password". The message says that Emby is unavailable.
- Login: `AUTH_PASSWORD` can contain umlauts and other special characters, and also works when Emby breaks off the connection or a proxy answers for it.
- Libraries that were deleted in Emby disappear from Empulse. The plays stay.
- History and graphs: a transcoded stream is no longer recorded as "DirectPlay". Emby often reports it like that for the first seconds, and Empulse kept what it saw first. A play that was transcoded for a part of it counts as a transcode. Plays that are already recorded stay as they are.
- Live updates work in up to 20 open tabs per user. Before, it was five per IP address, which everyone shared behind a reverse proxy.
- If Emby is down when Empulse starts, users and libraries now appear as soon as it is back. Before, that could take up to an hour.

## 0.2.26

- Pages and graphs load faster, above all with a long history. Statistics are remembered until the next play is recorded, changed or deleted, so they are never out of date.
- Unwatched: the catalog is loaded from Emby once and kept for five minutes, so paging, sorting and filtering respond at once. New titles can appear there up to five minutes late, and under "Recently Added" up to one minute.
- User pictures are kept for an hour instead of being requested from Emby for every page.
- Pages, data, styles and scripts are sent compressed, and browsers keep styles and scripts until they change. This mostly helps outside the local network.
- History: when sorted by a column, plays that are equal in it keep a fixed order, so no play is shown on two pages.
- Users: users who no longer exist in Emby are marked "Not in Emby", and admins can delete their data. This removes their plays from history and all statistics. Emby is asked again right before, and a backup is created first. After a change to another Emby server, the users of the earlier one are not marked and cannot be deleted.
- Users who were deleted in Emby are logged out of Empulse within an hour. Before, they stayed logged in until their session ended.
- The first start after the update creates new database indexes. They make the database somewhat larger.

## 0.2.25

- Users: added "Year in review", an animated video of about 45 seconds of a user's year with sound, made for phones (1080×1920). It shows the hours watched, every day of the year as a 3D ring, a countdown of the top five series to the number one, the movies and the time of day the user watches most. Series and movies are kept apart, because a movie rarely reaches the play time of a series. Scenes without enough plays are left out. Admins can create it for any user, viewers for themselves.
- The video is rendered in the browser as an MP4 of about 14 MB and can be shared from there, for example with WhatsApp, Signal or Telegram, or saved. The final card is also available as an image. The video is in German or English. The review plays on its page too, with pause and sound.
- Over plain HTTP the video is recorded in real time instead, and sharing is replaced by a download. Chrome on a computer or on Android works best: other browsers get a hint, and the page says so if a finished video has no sound, is no MP4 or is too large for messengers.
- Users: a page for admins creates the videos of several selected users one after another and then offers each one to share or save. Every review can also be watched right there.
- Admins can hide titles from a user's year in review. The next title moves up, the hours still count, and the title stays hidden when its series is renamed in Emby.
- Dashboard: a banner with the posters of the most watched titles leads to the year in review in December and January. It can be closed until the next December.
- Focused fields and menus have a green border instead of a blue one, and "Sign out" is aligned in its menu.
- The fonts of the video are part of Empulse and are not loaded from Google.

## 0.2.24

- Settings: added "Database Check". It lists old plays whose counted play time is longer than the time from start to stop without pauses, and repairs them on request. Up to 0.2.22, skipping ahead could be counted as play time. Repaired plays under 10 minutes no longer count in statistics.
- A repair only lowers the counted play time, never deletes plays and skips running ones. A verified backup is created first, and every repair is listed and can be undone. Nothing is changed automatically.
- When a series gets another name in Emby, for example because it was identified again, its earlier plays now follow to the new name in statistics, history and on the series page. Links with the old name keep working. This is checked at startup and every hour and is stored separately: the recorded history is not changed.
- A series is only renamed if at least one played episode is still in Emby with the same file. Episode titles stay as they were when played.
- Series rankings load faster.
- Item pages: the TMDB link of a series now opens the series instead of an unrelated movie with the same number.

## 0.2.23

- A movie now counts once in all statistics, even if it was played in several versions (such as 4K and 1080p) or was imported into Emby again under a new ID. Versions are matched by TMDB or IMDb ID. An ID that no longer exists in Emby, or now belongs to another movie, is matched by the provider ID it had before, or else only if exactly one movie has the same title and year.
- Item pages show the plays of all versions of a movie, and links to a movie whose old ID no longer exists open the current one.
- Matching runs in the background at startup and every hour. It is stored separately: playback history is not changed, and earlier plays are grouped too. A title match ends by itself when a second movie fits.
- Play time now only counts time that playback was observed. Seeking, or a player that reports position 0 before jumping to the resume point, no longer adds the skipped part. Skipping to the end still marks an item as watched.
- If Emby is unreachable while something is playing and the session is gone afterwards, the play now ends when it was last seen instead of when Emby came back. If playback continued, the gap counts only as far as the position moved.
- The play time changes apply to new plays. Existing history is not corrected.
- Item pages, posters and backdrops now keep working while Emby is unreachable and after an item was deleted from it. Empulse saves them in a `cache/` directory beside the database when they are viewed (at most 200 MB).
- Item pages now say whether Emby is unreachable or the item is no longer in Emby.
- Failed image requests to Emby are now logged, and posters return as soon as Emby does instead of up to five minutes later.

## 0.2.22

- Graphs: added "Local vs Remote", showing daily plays from the local network vs. outside it and the average bitrate of remote plays. Client IPs are classified on the server and never sent to the browser.
- Graphs: added "Concurrent Streams", showing the peak number of simultaneous streams per day and how many of them were transcodes.
- Graphs: added "Transcode Reasons by Client", showing for the eight clients with the most transcodes which Emby transcode reasons caused them.
- Security: removed the unused `/api/recent-history` endpoint. It showed every user's latest plays, including IP addresses, to viewer accounts.
- Security: images under `/api/img/` now require a login. The login page poster wall uses a new `/api/login-posters/` endpoint that only serves already cached posters, so anonymous visitors can no longer browse library artwork by item ID.
- The settings backup download now uses SQLite's backup API, so it includes recent changes that were still in the write-ahead log.
- Restoring a database in settings no longer overwrites the open database. The upload is checked, including a trial run of the startup migrations, and applied at the next restart with the same protected restore used by the command line. The previous database is kept in an `empulse.db.before-restore-*` directory.
- Restore uploads are streamed to disk, limited to 500 MB, and only one can run at a time.
- The Docker image now uses Python 3.15. Image builds are tested on amd64 and arm64 for every pull request.
- Updated FastAPI, Uvicorn, httpx, websockets and python-multipart to their current releases.

## 0.2.21

- Users table can be sorted by user, total plays, total duration, or last seen by clicking the column headers.
- Updated FastAPI, Uvicorn, websockets, pydantic-settings, aiosqlite, python-dotenv and python-multipart to their current releases.
- Updated the GitHub Actions used for tests, security scans and Docker image builds.

## 0.2.20

- Removed the newsletter, its schedule, settings page and API endpoints, and the now unused `cryptography` dependency. Startup backs up existing databases before removing the newsletter configuration table, including the stored SMTP password.
- Kept playback history, statistics, live dashboard updates, and the generated secret key in update backups so restores to earlier releases still work.
- "Last N days" now means today plus the N-1 days before it, starting at midnight in the display timezone, instead of a rolling N×24 hours. Stat cards, charts and the period comparison now cover the same whole days.
- Dates, hours and weekdays in charts now use each play's own UTC offset, so plays are grouped correctly across daylight-saving changes. Plays per month are grouped by local month.
- Every daily chart now shows all days in the range, including days without plays. Previously the stacked, stream-type and bitrate charts skipped them.
- Added 7d/30d/90d/1y time-range buttons to the dashboard. The selected range and metric are kept when the stat cards refresh.
- Fixed the login page poster wall showing no posters when its cache was empty.

## 0.2.19

- Removed notification channels, automatic playback and new-media alerts, their settings and API endpoints. Startup backs up existing databases before removing the old channel configuration and delivery-log tables.
- Kept the newsletter, its schedule and encrypted SMTP password, playback history, and live dashboard updates.

## 0.2.18

- Added verified local database backups before release upgrades, including the generated secret key when used. Backups are retained in the persistent data volume.
- Added transactional startup migrations and an offline restore command with WAL handling and recovery copies. Failed backups stop the upgrade; failed migrations roll back.
- Kept notification support in this release so users receive backup protection before its removal in 0.2.19.

## 0.2.8

- Security (Wave 1 of the STRIDE action plan):
  - Restricted per-user history views, exports, and charts to admins and the owning user (previously any logged-in viewer could see any user's watch history).
  - Added real account-level login lockout with escalating durations (15m → 1h → 24h), independent of source IP.
  - Added per-user rate limiting on authenticated API requests.
  - Notification channel secrets (webhook URLs/headers, SMTP password, bot tokens) are now encrypted at rest, with automatic migration of existing plaintext secrets.
  - Notification failure logs are now scrubbed of tokens/secrets before being written.
- Added capture and display of Emby's `TranscodeReasons` — the Stream Info modal now shows a human-readable reason (e.g. "Video codec not supported") whenever a session transcodes, instead of requiring a log dive.

## 0.2.2

- Redesigned the newsletter email into a richer poster-based layout for movies and TV shows.
- Added inline newsletter images so posters render reliably in email clients.
- Grouped recently added TV episodes by show with season and episode summaries.
- Expanded newsletter metadata with runtime, genres, taglines, overviews, and star ratings.
- Kept the newsletter styling aligned with the Empulse dark theme.
