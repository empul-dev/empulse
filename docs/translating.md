# Translating

English is the text in the code. Every other language is one file in `empulse/locales/`, such as `de.po`. What it does not translate stays English.

A request gets the language that the user has chosen under "Language & formats" in the user menu, or else the one of the browser. `empulse/web/display.py` decides this, also for the formats of dates and times. The cookie `empulse_language` is only for the login page.

## Texts in the code

| Where | How |
|---|---|
| Template | `{{ _("Paused") }}`, `{{ _("Ends at %(time)s", time=...) }}`, `{{ ngettext("%(num)s play", "%(num)s plays", count) }}` |
| Python | `t("Unknown")`, `tn("%(num)s play", "%(num)s plays", count)` from `empulse/i18n.py` |
| Script in `static/js` | the same `t()` and `tn()`, from `app.js` |
| Script in a template | `{{ _("Unknown") \| tojson }}` |
| Constant | `mark("Direct Play")`, translated when it is shown: `t(value)`, or `{{ value \| translate }}` in a template |
| Constant with a value | `mark("Emby answered with status %(status)s.", status=503)`: English in the log, `t(value)` still translates it |
| Same word, different meaning | `{{ pgettext("before a number of days", "Last") }}` |

- Translate whole sentences with placeholders. Do not put them together from parts or add an "s": the order and the plural differ in other languages. The only exception is a sentence around an input field, such as "Last [30] days".
- `_()` in a template trusts its text as HTML, so it only takes a text written there. A value goes through `| translate`.
- In a template, a percent sign inside `_()` is written `%%`.
- The pages are compiled once per language with their texts in them (`empulse/translated_templates.py`), so a text without values costs no time. The texts of the static scripts are a file of their own that browsers keep, `/static/texts-de.js`.
- Do not write `t()` inside an f-string: before Python 3.12, `make translations` does not find it there.
- Texts of the log, and names from Emby, stay as they are.
- `@cached` remembers results for every language, so texts inside it stay English. Translate after it. What a script uses as a key or for a colour stays English too, and the translated text goes beside it.
- Numbers go through `number()`, or `| number` in a template, dates through `formatting.py`. In a script, that is `empulseFormat.number()`. `exact_number()` keeps all decimal places. The formats are in `display` in a template and in `EMPULSE_DISPLAY` in a script. Do not derive them from the language, because everyone can choose them on their own.

After a change, run `make translations`. It adds new texts to the files and removes unused ones. Then fill in the empty `msgstr`. `tests/test_languages.py` fails while one is missing, or if a template has a text outside `_()`. Texts in the scripts of a template and in Python are not checked, so look at the page with `look.py --language de`.

## Another language

1. Add it to `LANGUAGES` in `empulse/i18n.py`, with its own name: `"fr": "Français"`.
2. `make translations` creates the file. Translate it.
3. `look.py / /graphs --language fr` takes pictures of the pages, with `--user Jonas` as a user who is not an admin. It reports what is cut off, except for texts shortened with "…", placeholders, dropdowns and texts in charts: look at those yourself.

## Words in German

People are addressed with "du". Play: Wiedergabe. Watch time: Wiedergabezeit. Diary: Tagebuch. History: Verlauf. Graphs: Diagramme. Cleanup: Aufräumen. Transcode: Transkodierung. TV Shows: Serien. Watched: gesehen. Unwatched: ungesehen. Unused: ungenutzt. Title or item: Titel. Library: Bibliothek. Episode: Folge. Runtime: Laufzeit. Count and duration, as a choice: Anzahl, Dauer. Direct Play: Direktwiedergabe. Direct Stream: Direktstream. To convert: umwandeln. Reason, from Emby: Grund. Cause, on the page Transcoding: Ursache. Remote: extern. Unknown: Unbekannt. Device: Gerät. Minutes and days beside a number: min, T. Year in review: Jahresrückblick. Settings: Einstellungen. Timeline: Zeitleiste. Finished, of a title: zu Ende gesehen. Linked users: verknüpfte Benutzer, and unlink: trennen. Backup: Sicherung. Restore: wiederherstellen. Repair: Reparatur.
