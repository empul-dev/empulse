/* The diary: one title on the stage, with all its dates. While it is open, the place only has its entries. */
(function() {
    var element = diaryParts.element, shortDate = diaryParts.shortDate, monthOf = diaryParts.monthOf;

    function datesLine(entries) {
        var first = entries[0], last = entries[entries.length - 1];
        return entries.length > 1 && element("dl", "", element("dt", "", t("First")), element("dd", "", diaryParts.dayText(first.day, "long")),
            element("dt", "", t("Last")), element("dd", "", diaryParts.dayText(last.day, "long")));
    }

    // openTitles() is called to go back to all of them, openTimeline() once a date has been chosen
    window.createDiaryDates = function(root, place, light, openTitles, openTimeline) {
        var stage = root.querySelector(".diary-title"), poster = diaryParts.largePoster();
        var isOpen = false, dates;
        var rows = new Map();  // by the position of their entry. An entry of a series has one for each episode

        function clear() {
            light(null);
            poster.clear();
            rows.clear();
            stage.replaceChildren();
        }

        // part is an episode, or the entry itself if it has none
        function row(position, part, isFirst) {
            var entry = place.entries[position], isEpisode = part !== entry, stopped = diaryParts.stoppedText(part), time = diaryParts.timeText(part);
            var number = isEpisode && diaryParts.numberText(part), what = isEpisode ? part.name : diaryParts.lengthText(entry.seconds);
            var made = element("button", "", element("span", "", isFirst && shortDate(entry.day, { weekday: "short", day: "numeric" })),
                element("span", "", number && element("b", "", number), number && " ", what, stopped && element("span", "diary-stopped", " · " + stopped)),
                element("time", "", time));
            made.type = "button";
            made.classList.toggle("is-stopped", diaryParts.isStopped(part));
            made.setAttribute("aria-label", diaryParts.dateText(entry.day, "long") + ": " + [[number, what].filter(Boolean).join(" "), time, stopped].filter(Boolean).join(", "));
            made.addEventListener("click", function() {
                place.moveTo(position, "jump");
                openTimeline();
            });
            return made;
        }

        // The newest first, also within a day
        function drawDates() {
            var month;
            dates = element("div", "diary-dates");
            dates.tabIndex = -1;  // Firefox would make it a stop of the tab key, because it scrolls
            for (var position = place.entries.length - 1; position >= 0; position--) {
                var entry = place.entries[position], parts = entry.episodes.length ? entry.episodes.slice().reverse() : [entry];
                if (monthOf(entry) !== month) dates.append(element("h3", "", shortDate(entry.day, { month: "long", year: "numeric" })));
                month = monthOf(entry);
                rows.set(position, parts.map(function(part, number) { return row(position, part, !number); }));
                dates.append(...rows.get(position));
            }
            dates.addEventListener("keydown", function(e) {
                var step = { ArrowUp: 1, ArrowDown: -1 }[e.key];
                if (!step || diaryParts.hasModifier(e)) return;
                e.preventDefault();
                place.moveTo(place.position + step, "jump");
            });
            return dates;
        }

        function show() {
            clear();
            var title = place.title(), back = element("button", "", "‹ " + t("All titles"));
            back.type = "button";
            back.addEventListener("click", openTitles);
            stage.append(poster.show(title), element("div", "diary-text",
                element("p", "diary-date", back),
                diaryParts.heading(title),
                element("p", "", [title.year, diaryParts.titleSumsText(place.entries, place.titles)].filter(Boolean).join(" · ")),
                title.isSeen ? element("p", "", t("Time unknown")) : datesLine(place.entries),
                diaryParts.detailsLink(title)), drawDates());
            light(place.entries);
            markEntry();
        }

        // Only this one can be reached with the tab key, the arrow keys lead to the others
        function markEntry() {
            if (place.position === null) return;  // it has no dates
            rows.forEach(function(ofEntry, position) {
                ofEntry.forEach(function(button, number) {
                    var isCurrent = position === place.position;
                    diaryParts.markCurrent(button, isCurrent);
                    button.tabIndex = isCurrent && !number ? 0 : -1;
                });
            });
            var first = rows.get(place.position)[0], top = first.offsetTop;
            if (top < dates.scrollTop || top + first.offsetHeight > dates.scrollTop + dates.clientHeight) dates.scrollTop = top - dates.clientHeight / 3;
        }

        function focusEntry() {
            var first = place.position === null ? stage.querySelector(".diary-date button") : rows.get(place.position)[0];
            first.focus({ preventScroll: true });
        }

        place.onMove(function(how) {
            if (!isOpen) return;
            var hadFocus = dates.contains(document.activeElement);
            if (how === "title") show(); else markEntry();
            if (hadFocus) focusEntry();
        });

        return {
            open: function() {
                isOpen = true;
                stage.hidden = false;
                show();
            },
            close: function() {
                isOpen = false;
                stage.hidden = true;
                clear();
            },
            focus: focusEntry,
            // It stands for any entry of the title, or for the one that is current while a title without entries is open
            posters: function(entry, title) {
                return [{ entry: title === place.titleNumber() ? entry : place.entry, poster: stage.querySelector(".diary-poster") }];
            }
        };
    };
})();
