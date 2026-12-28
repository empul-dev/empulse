/* The diary: the bar of weeks, always over the whole diary. */
(function() {
    var DAY = 864e5, shortDate = diaryParts.shortDate;

    function dayNumber(day) { return Date.parse(day) / DAY; }

    window.createDiaryWeeks = function(root, place) {
        var bar = root.querySelector(".diary-weeks"), marks = bar.querySelector(".diary-marks"), pointer = bar.querySelector(".diary-pointer");
        var firstDay, dayCount;

        function drawWeeks() {
            var first = dayNumber(place.diary[0].day), startOfWeek = diaryParts.display.week_start === "sunday" ? 0 : 1;
            firstDay = first - (new Date(first * DAY).getUTCDay() - startOfWeek + 7) % 7;
            var weeks = [];
            place.diary.forEach(function(entry) {
                var week = Math.floor((dayNumber(entry.day) - firstDay) / 7);
                weeks[week] = (weeks[week] || 0) + entry.seconds;
            });
            dayCount = weeks.length * 7;
            var most = weeks.reduce(function(most, seconds) { return Math.max(most, seconds); }, 1);
            var path = "";
            weeks.forEach(function(seconds, week) {
                var height = Math.max(6, seconds / most * 100);
                path += "M" + (week + 0.1) + " 100v-" + height.toFixed(1) + "h.8v" + height.toFixed(1) + "z";
            });
            bar.querySelector("svg").setAttribute("viewBox", "0 0 " + weeks.length + " 100");
            bar.querySelector("path").setAttribute("d", path);
            nameMonths();
        }

        // Every month, quarter or year, whatever has room
        function nameMonths() {
            var width = bar.clientWidth, monthWidth = width / dayCount * 30.4, room = 36;
            var step = [1, 3, 12, 24, 60, 120].find(function(months) { return months * monthWidth >= room; }) || 240;
            var day = new Date(firstDay * DAY), month = day.getUTCFullYear() * 12 + day.getUTCMonth() + 1, names = [];
            for (month += (step - month % step) % step;; month += step) {
                var start = Date.UTC(2000, month - 2000 * 12), left = (start / DAY - firstDay) / dayCount * width;
                if (left > width - room) break;
                var isYear = month % 12 === 0;
                var name = diaryParts.element("span", isYear ? "is-year" : "", isYear ? String(month / 12) : shortDate(new Date(start).toISOString().slice(0, 10), { month: "short" }));
                name.style.left = left + "px";
                names.push(name);
            }
            marks.replaceChildren.apply(marks, names);
        }

        function showPlace() {
            var part = (dayNumber(place.entry.day) + 0.5 - firstDay) / dayCount, name = pointer.firstElementChild;
            name.textContent = shortDate(place.entry.day, { month: "short", year: "numeric" });
            pointer.style.left = part * 100 + "%";
            name.style.translate = -part * 100 + "%";  // within the bar at both ends
            bar.setAttribute("aria-valuenow", Math.round(part * 100));
            bar.setAttribute("aria-valuetext", diaryParts.dateText(place.entry.day, "long") + ", " + place.title().name);
        }

        // The keys of a slider, besides left and right, which work everywhere on the page
        bar.addEventListener("keydown", function(e) {
            if (place.position === null || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
            var position = {
                ArrowDown: place.position - 1, ArrowUp: place.position + 1, Home: 0, End: place.entries.length - 1,
                PageDown: place.inOtherMonth(-1), PageUp: place.inOtherMonth(1)
            }[e.key];
            if (position === undefined) return;
            e.preventDefault();
            if (position !== place.position) place.moveTo(position, "glide");
        });

        // To the closest entry, the last one of its day
        function seek(e) {
            if (place.position === null) return;
            var box = bar.getBoundingClientRect(), part = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
            var day = Math.floor(firstDay + part * dayCount), entries = place.entries, after = entries.findIndex(function(entry) { return dayNumber(entry.day) > day; });
            var before = after < 0 ? entries.length - 1 : after - 1;
            place.moveTo(before < 0 || (after > 0 && dayNumber(entries[after].day) - day < day - dayNumber(entries[before].day)) ? after : before, "jump");
        }

        bar.addEventListener("pointerdown", function(e) {
            if (e.button) return;
            bar.setPointerCapture(e.pointerId);
            seek(e);
        });
        bar.addEventListener("pointermove", function(e) { if (bar.hasPointerCapture(e.pointerId)) seek(e); });

        new ResizeObserver(nameMonths).observe(bar);
        place.onMove(showPlace);
        drawWeeks();
        showPlace();
    };
})();
