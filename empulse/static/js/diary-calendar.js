/* The diary: a month in which every day shows the posters of what was watched. */
(function() {
    var element = diaryParts.element, shortDate = diaryParts.shortDate, monthOf = diaryParts.monthOf;

    var MOST_ON_PHONE = 3;  // posters of a day, beside the number of the others

    function countText(count, word) { return count && count + " " + word + (count === 1 ? "" : "s"); }

    // Counts what was finished, but the time of everything
    function sumsText(entries, titles) {
        var movies = 0, episodes = 0, seconds = 0;
        entries.forEach(function(entry) {
            var type = titles[entry.title].type;
            seconds += entry.seconds;
            if (type === "Movie") movies += entry.finished;
            else if (type === "Episode") episodes += entry.finished;
            else episodes += entry.episodes.filter(function(episode) { return episode.finished; }).length;
        });
        return [countText(movies, "movie"), countText(episodes, "episode"),
            seconds < 3600 ? diaryParts.lengthText(seconds) : Math.round(seconds / 3600) + " h"].filter(Boolean).join(" · ");
    }

    // openTimeline() is called once a poster has been chosen
    window.createDiaryCalendar = function(root, place, openTimeline) {
        var calendar = root.querySelector(".diary-calendar"), days = calendar.querySelector(".diary-days");
        var steps = Array.from(calendar.querySelectorAll("[data-step]"));
        var isOpen = false, month;  // the drawn one
        var buttons = new Map();  // the posters of the month by the position of their entry
        var crowded = [];  // the positions of each day that has more than fit on a phone

        function clear() {
            days.querySelectorAll("img").forEach(diaryParts.cancelImage);
            days.replaceChildren();
            buttons.clear();
            crowded = [];
        }

        function posterButton(position) {
            var entry = place.entries[position], title = place.titles[entry.title], made = element("button", "", diaryParts.poster(title));
            made.type = "button";
            made.title = [title.name, title.type === "Series" && diaryParts.episodesText(entry), diaryParts.timeText(entry)].filter(Boolean).join(", ");
            made.setAttribute("aria-label", diaryParts.dateText(entry.day, "long") + ": " + made.title);
            made.classList.toggle("is-stopped", !entry.finished);
            made.addEventListener("click", function() {
                place.moveTo(position, "jump");
                openTimeline();
            });
            buttons.set(position, made);
            return made;
        }

        function isExtra(position) { return buttons.get(position).classList.contains("is-extra"); }

        // Only shown on a phone, where the extra posters are not
        function moreButton(positions) {
            var made = element("button", "diary-more", "+" + (positions.length - MOST_ON_PHONE));
            made.type = "button";
            made.tabIndex = -1;  // the arrow keys lead to all of them
            made.setAttribute("aria-label", diaryParts.dateText(place.entries[positions[0]].day, "long") + ": " + (positions.length - MOST_ON_PHONE) + " more");
            made.addEventListener("click", function() {
                place.moveTo(positions.find(isExtra), "jump");
                openTimeline();
            });
            crowded.push(positions);
            return made;
        }

        function drawDay(number, positions) {
            var made = element("div", "diary-day", positions.length && diaryParts.blurredPoster(place.titles[place.entries[positions[0]].title], "diary-tint"),
                element("div", "diary-posters", ...positions.map(posterButton)), element("time", "", String(number)),
                positions.length > MOST_ON_PHONE && moreButton(positions));
            made.querySelector("time").dateTime = month + "-" + String(number).padStart(2, "0");
            made.style.setProperty("--count", positions.length);
            made.classList.toggle("is-empty", !positions.length);
            return made;
        }

        function draw() {
            clear();
            calendar.classList.toggle("is-empty", place.position === null);
            if (place.position === null) {
                month = null;
                return days.append(diaryParts.emptyState("Nothing found."));
            }
            month = monthOf(place.entry);
            var from = place.inOtherMonth(-1) + 1, to = place.inOtherMonth(1), firstDay = month + "-01";
            if (to < 0) to = place.entries.length;
            var positions = {};  // by day of the month
            for (var position = from; position < to; position++) {
                var dayOfMonth = +place.entries[position].day.slice(8);
                (positions[dayOfMonth] = positions[dayOfMonth] || []).push(position);
            }
            calendar.querySelector("h2").replaceChildren(shortDate(firstDay, { month: "long" }), " ", element("span", "", month.slice(0, 4)));
            calendar.querySelector(".diary-sums").textContent = sumsText(place.entries.slice(from, to), place.titles);
            // Not really disabled, or they would lose the focus
            steps.forEach(function(button) { button.setAttribute("aria-disabled", String(place.inOtherMonth(+button.dataset.step) < 0)); });
            var count = diaryParts.daysInMonth(firstDay), blankDays = diaryParts.dayOfWeek(firstDay);
            for (var day = 1; day <= count; day++) days.append(drawDay(day, positions[day] || []));
            days.firstChild.style.gridColumnStart = blankDays + 1;
            days.style.setProperty("--rows", Math.ceil((blankDays + count) / 7));
        }

        // Only this one can be reached with the tab key, the arrow keys lead to the others
        function markEntry() {
            buttons.forEach(function(button, position) {
                var isCurrent = position === place.position;
                if (isCurrent) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
                button.tabIndex = isCurrent ? 0 : -1;
            });
            // The first ones, but always the current one
            crowded.forEach(function(positions) {
                var last = Math.max(MOST_ON_PHONE - 1, positions.indexOf(place.position));
                positions.forEach(function(position, number) {
                    buttons.get(position).classList.toggle("is-extra", number >= MOST_ON_PHONE - 1 && number !== last);
                });
            });
        }

        function focusEntry() {
            if (place.position !== null) buttons.get(place.position).focus({ preventScroll: true });
        }

        function nameWeekdays() {
            var names = [];
            ["2026-03-01", "2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06", "2026-03-07"].forEach(function(day) {
                names[diaryParts.dayOfWeek(day)] = element("span", "", shortDate(day, { weekday: "short" }));
            });
            calendar.querySelector(".diary-weekdays").append(...names);
        }

        steps.forEach(function(button) {
            button.addEventListener("click", function() { place.moveTo(place.inOtherMonth(+button.dataset.step), "jump"); });
        });

        place.onMove(function(how) {
            if (!isOpen) return;
            var hadFocus = days.contains(document.activeElement);
            if (how === "filter" || monthOf(place.entry) !== month) draw();
            markEntry();
            if (hadFocus) focusEntry();
        });
        nameWeekdays();

        return {
            open: function() {
                isOpen = true;
                calendar.hidden = false;
                draw();
                markEntry();
            },
            close: function() {
                isOpen = false;
                calendar.hidden = true;
                clear();
            },
            focus: focusEntry,
            posters: function() {
                var posters = [];
                buttons.forEach(function(button, position) { posters.push({ entry: place.entries[position], poster: button.querySelector(".diary-poster") }); });
                return posters;
            }
        };
    };
})();
