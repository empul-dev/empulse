/* The diary: a month in which every day shows the posters of what was watched. */
(function() {
    var element = diaryParts.element, shortDate = diaryParts.shortDate, monthOf = diaryParts.monthOf;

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

    // openStage() is called once a poster has been chosen
    window.createDiaryCalendar = function(root, place, openStage) {
        var calendar = root.querySelector(".diary-calendar"), days = calendar.querySelector(".diary-days");
        var steps = Array.from(calendar.querySelectorAll("[data-step]"));
        var isOpen = false, month;  // the drawn one
        var buttons = new Map();  // the posters of the month by the position of their entry

        function clear() {
            days.querySelectorAll("img").forEach(diaryParts.cancelImage);
            days.replaceChildren();
            buttons.clear();
        }

        function posterButton(position) {
            var entry = place.entries[position], title = place.titles[entry.title], made = element("button", "", diaryParts.poster(title));
            made.type = "button";
            made.title = [title.name, title.type === "Series" && diaryParts.episodesText(entry), diaryParts.timeText(entry)].filter(Boolean).join(", ");
            made.setAttribute("aria-label", diaryParts.dateText(entry.day, "long") + ": " + made.title);
            made.classList.toggle("is-stopped", !entry.finished);
            made.addEventListener("click", function() {
                place.moveTo(position, "jump");
                openStage();
            });
            buttons.set(position, made);
            return made;
        }

        // The colours of its first poster
        function tint(title) {
            if (!title.id || title.hasNoPoster) return null;
            var made = diaryParts.image(title, 150);
            made.className = "diary-tint";
            made.addEventListener("error", function() { made.remove(); });
            return made;
        }

        function drawDay(number, positions) {
            var made = element("div", "diary-day", positions.length && tint(place.titles[place.entries[positions[0]].title]),
                element("div", "diary-posters", ...positions.map(posterButton)), element("time", "", String(number)));
            made.lastChild.dateTime = month + "-" + String(number).padStart(2, "0");
            made.style.setProperty("--count", positions.length);
            made.classList.toggle("is-empty", !positions.length);
            return made;
        }

        function draw() {
            clear();
            calendar.classList.toggle("is-empty", place.position === null);
            if (place.position === null) {
                month = null;
                return days.append(element("p", "empty-state", "Nothing found."));
            }
            month = monthOf(place.entry);
            var from = place.inOtherMonth(-1) + 1, to = place.inOtherMonth(1), first = new Date(month + "-01T12:00:00");
            if (to < 0) to = place.entries.length;
            var positions = {};  // by day of the month
            for (var position = from; position < to; position++) {
                var ofEntry = +place.entries[position].day.slice(8);
                (positions[ofEntry] = positions[ofEntry] || []).push(position);
            }
            calendar.querySelector("h2").replaceChildren(shortDate(month + "-01", { month: "long" }), " ", element("span", "", month.slice(0, 4)));
            calendar.querySelector(".diary-sums").textContent = sumsText(place.entries.slice(from, to), place.titles);
            steps.forEach(function(button) { button.disabled = place.inOtherMonth(+button.dataset.step) < 0; });
            var count = new Date(first.getFullYear(), first.getMonth() + 1, 0).getDate();
            for (var day = 1; day <= count; day++) days.append(drawDay(day, positions[day] || []));
            var startOfWeek = diaryParts.display.week_start === "sunday" ? 0 : 1, before = (first.getDay() - startOfWeek + 7) % 7;
            days.firstChild.style.gridColumnStart = before + 1;
            days.style.setProperty("--rows", Math.ceil((before + count) / 7));
        }

        // Only this one can be reached with the tab key, the arrow keys lead to the others
        function markEntry() {
            buttons.forEach(function(button, position) {
                var isCurrent = position === place.position;
                if (isCurrent) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
                button.tabIndex = isCurrent ? 0 : -1;
            });
        }

        function focusEntry() {
            if (place.position !== null) buttons.get(place.position).focus({ preventScroll: true });
        }

        function nameWeekdays() {
            var sunday = "2026-03-01", names = [0, 1, 2, 3, 4, 5, 6].map(function(day) {
                return element("span", "", shortDate(sunday.slice(0, 9) + (day + 1), { weekday: "short" }));
            });
            if (diaryParts.display.week_start !== "sunday") names.push(names.shift());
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
            // Pairs of an entry and its poster
            posters: function() {
                return Array.from(buttons, function(pair) { return [place.entries[pair[0]], pair[1].querySelector(".diary-poster")]; });
            }
        };
    };
})();
