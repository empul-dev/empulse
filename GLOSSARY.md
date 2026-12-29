# Empulse

Activity monitoring for one or more Emby media servers: who watched what, when, and how.

## Servers

**Server**:
One Emby installation that Empulse watches. Users, item IDs and libraries belong to exactly one server, so the same ID on two servers means two different things.
_Avoid_: instance (ambiguous with an Empulse installation), source

**First server**:
The server whose Emby admins are also the admins of Empulse. Admins of any other server are ordinary viewers, who need to be enabled like one.
_Avoid_: main server, primary server

**Disconnected server**:
A server that Empulse no longer watches but whose plays it still holds and counts. A server that is only unreachable right now is not disconnected.
_Avoid_: removed server (its data is still here), offline server

**All servers**:
The view that adds up the plays of every server. A movie or series that is on several servers counts as one title there.
_Avoid_: global, combined, merged

**Chosen server**:
The single server that someone limited the pages to in the navigation. It narrows what they may see and never widens it. The pages of a single user or title and the year in review ignore it, but the dashboard banner that leads there shows titles of that server.
_Avoid_: active server, current server

## Time

**Display timezone**:
The single timezone, chosen in settings, in which every date, hour and weekday is shown and grouped.
_Avoid_: server timezone, local time (ambiguous), tz offset

**Local day**:
A calendar date in the display timezone, running from local midnight to local midnight; its length varies across DST changes.
_Avoid_: day bucket, 24 hours

**Period**:
The last N local days, today included, that a statistic or chart covers. "Last 7 days" is today plus the six local days before it.
_Avoid_: time range, window, rolling N×24h, days

**Previous period**:
The period of the same length that ends where a period begins, used for comparison.
_Avoid_: last period, prior window

**Review year**:
A calendar year in the display timezone, shown in the year in review. A running year ends today.
_Avoid_: period (always ends today), last 365 days

**Daypart**:
The part of the day that describes a user's habit: night, dawn, day or dusk. It is the one with the most play time, except that a third of the time at night already counts as night, because nearly everyone peaks in the evening.
_Avoid_: viewer type (a viewer is a role)

**Hidden title**:
A series or movie that an admin keeps out of one person's year in review. It is not named or shown, but its plays still count in the totals. The dashboard banner of admins, which covers everyone's plays, leaves out what is hidden for any user.
_Avoid_: excluded, deleted

## Display

**Display default**:
The date format, time format and start of the week that an admin sets for everyone without an own display choice. Each is either fixed or automatic, which means that it fits the language and region of whoever is looking. The display timezone is not part of it, because it applies to everyone.
_Avoid_: display settings (does not say whose), global format

**Own display choice**:
The language and the formats that a user has chosen for themselves. It belongs to the user, not to the person, so linked users can have different ones.
_Avoid_: preferences, profile, locale

## Plays

**Imported play**:
A play that Empulse did not record itself but took over from the Emby plugin Playback Reporting. Its progress is estimated from its play time, or unknown without a runtime, and it counts in statistics like any other play.
_Avoid_: old play, external play

**Import boundary**:
The start of the earliest play Empulse recorded itself, also if that play was deleted. Only what was played before it is imported, so no play is counted twice.
_Avoid_: cutoff, import date

**Unused since**:
The date from which nobody has used a movie or series, by which "Cleanup" filters. It is the last play by any user, also a short one, an imported one, or one by a removed user. What Emby knows counts too, for every user and also for titles that were only started; of two dates, the later one applies. A title that is playing right now was just used. Without any play, it is when the title was added: for a movie the newest version, for a series the newest episode. If a title was played but nobody knows when, it is unknown. A series has one date for all its seasons. With all servers shown, a play on any of them counts for the title; with a chosen server, only that server's plays and files do.
_Avoid_: unwatched since (a play that was stopped early counts), last watched

## Streams

**Stream kind**:
What Emby did to a stream, by its most expensive part: video transcode, audio transcode, remux, direct stream or direct play. A play that changes its kind keeps the most expensive one. If Emby calls a stream a transcode but gave no details, it stays "Transcode".
_Avoid_: play method (what Emby calls it)

**Video transcode**:
The picture is converted, whatever happens to the sound.

**Audio transcode**:
Only the sound is converted; the picture is passed on as it is.

**Remux**:
Picture and sound are passed on as they are, in another container, by what Emby calls a transcode. If Emby itself calls it a direct stream, it is one.

**Transcode cause**:
One combination of reasons for video transcodes, on one device or on several with the same app.
_Avoid_: problem, issue

## Users

**User**:
An account on one server. Someone with accounts on two servers is two users.
_Avoid_: account

**Person**:
One or more users that an admin has linked because they are the same human being. The link can be undone, and equal names alone never make a person.
_Avoid_: merged user, identity (used for movies and series)

**Linked user**:
A user who belongs to a person with other users. Whichever of them someone signs in to, they see the plays of all and the servers these users are still on.
_Avoid_: connected user (servers are connected)

**Main user**:
The user of a person whose name and picture stand for the person: the one on the first of the servers.
_Avoid_: primary account, owner

**Removed user**:
A user who no longer exists on their server while Empulse still holds their data. Only that server can say so, and only while it is connected. A user who is disabled in Emby is not removed, someone created again under the same name is a new user, and a user of another server is not removed either.
_Avoid_: deleted user (their data is still here), inactive user, orphan

**User of another server**:
A user whose server is disconnected: it was taken out of the config, or its address now leads to a different one, so that everyone known from it is gone at once. Whether they were removed there is unknown, also if they were a removed user before. While a server is only unreachable, its users stay what they were.
_Avoid_: removed user

**Play scope**:
Whose plays someone may see: everyone's for admins, only their own for everyone else, which includes those of the users they are linked to. It covers every number, title and active stream. Libraries and their titles are visible to everyone who has a user on their server, and to admins.
_Avoid_: user filter (a choice of admins in the history, which can only narrow the scope, like the chosen server)

## Diary

**Diary**:
What one person watched and when: movies and series, no music, by the local day on which they started. A play that was continued after a break of hours, such as on the next evening, is a single one and belongs to the day of its last sitting. But once it got to 80 %, it stays on that day, also if the credits follow after such a break. It holds the plays Empulse recorded or imported, also of titles that are no longer in Emby. It ignores the chosen server and leaves out what is still playing.
_Avoid_: history (every single play, with device and stream), watched list (it has unfinished titles too)

**Diary entry**:
One title on one local day: a movie, or all episodes of a series watched that day. A play under 10 minutes makes no entry, unless it finished the title.
_Avoid_: play (an entry can consist of several)

**Finished**:
A movie or episode that was played to at least 80 %, with at least half of its runtime played since it was last finished, also over several days. It counts in the diary entry of the play that finished it. An entry that is not finished stays in the diary and its time counts.
_Avoid_: watched (says only that 80 % was reached), completed

**Seen according to Emby**:
A title that only Emby has marked as played. It is among the titles of the diary without a date, because Emby's date can be the day someone marked it.
_Avoid_: imported (these are plays with a known time)

## Movies

**Version**:
One Emby item of a movie, such as its 4K or 1080p file. Every version has its own item ID, and a file that is imported again gets a new one.
_Avoid_: duplicate, copy

**Movie key**:
What all versions of one movie share, and what statistics group by. A version that could not be identified has a movie key of its own.
_Avoid_: movie ID (ambiguous with item ID)
