// The diary, see web/diary.py. The rules about what counts are in db/diary.py.
(function() {
    var root = document.getElementById("diary");
    var display = window.EMPULSE_DISPLAY || {};
    var stage = root.querySelector(".diary-stage"), titles, resting;
    var large;  // the poster of the stage that small ones wait for
    var diary = [];  // all entries, oldest first
    var entries = [];  // those that match the search and the filter
    var current;  // position of the shown one in entries, null if nothing matches
    var at;  // the entry shown last, which stays the place in time while nothing matches

    function element(tag, className) {
        var made = document.createElement(tag);
        if (className) made.className = className;
        made.append.apply(made, Array.prototype.slice.call(arguments, 2).filter(Boolean));
        return made;
    }

    function noon(day) { return new Date(day + "T12:00:00"); }

    function dateText(day, length) {
        return noon(day).toLocaleDateString(display.date_format === "MM/DD/YYYY" ? "en-US" : "en-GB", {
            weekday: length, day: "numeric", month: length, year: "numeric"
        });
    }

    // Of an entry or an episode. One that was continued on a later day only has the time of its end
    function timeText(part) {
        var time = part.time, hour = +time.slice(0, 2);
        if (display.time_format === "12h") time = (hour % 12 || 12) + time.slice(2) + (hour < 12 ? " AM" : " PM");
        return (part.time_is_end ? "until " : "") + time;
    }

    function lengthText(seconds) {
        var minutes = Math.max(1, Math.round(seconds / 60)), rest = minutes % 60;
        if (minutes < 60) return minutes + " min";
        return Math.floor(minutes / 60) + " h" + (rest ? " " + rest + " min" : "");
    }

    // Of an entry or an episode. Empty if it was not stopped anywhere
    function stoppedText(part) {
        if (part.stopped_at === null) return "";
        var percent = Math.round(part.stopped_at);
        // Someone who skipped to the end has not finished it either
        return percent && percent < 100 ? "Stopped at " + percent + "%" : "Not finished";
    }

    function numberText(episode) {
        return [episode.season !== null && "S" + episode.season, episode.number !== null && "E" + episode.number].filter(Boolean).join(" ");
    }

    function image(title, width) {
        var made = new Image();
        made.src = "/api/img/" + encodeURIComponent(title.id) + "?placeholder=0&w=" + width;
        made.alt = "";
        return made;
    }

    // Small at first, which the browser mostly has from the strip already. loadLarge() follows once the stage rests
    function poster(title) {
        var missing = element("div", "diary-poster diary-no-poster", element("b", "", title.name), element("span", "", title.year && String(title.year)));
        if (!title.id || title.hasNoPoster) return missing;
        var made = image(title, 150);
        made.className = "diary-poster";
        made.addEventListener("error", function() {
            title.hasNoPoster = true;
            made.replaceWith(missing);
        });
        return made;
    }

    // Of what is about to be removed. Otherwise the visible ones wait for it
    function cancelImage(made) {
        if (made) made.removeAttribute("src");
    }

    function clearStage() {
        clearTimeout(resting);
        cancelImage(stage.querySelector("img"));
        cancelImage(large);
        large = null;
        stage.replaceChildren();
    }

    function loadLarge(title) {
        var small = stage.querySelector("img.diary-poster");
        if (!small) return;
        large = image(title, 600);
        large.className = "diary-poster";
        large.addEventListener("load", function() { small.replaceWith(large); });
    }

    function showBackdrop(title) {
        var old = root.querySelector(".diary-backdrop");
        if (old && old.dataset.title === String(titles.indexOf(title))) return;
        if (old) old.remove();
        if (!title.id || title.hasNoPoster) return;
        var made = image(title, 150);
        made.className = "diary-backdrop";
        made.dataset.title = titles.indexOf(title);
        made.addEventListener("error", function() { made.remove(); });
        root.prepend(made);
    }

    function episodeRow(episode) {
        var number = numberText(episode);
        return element("li", "", number && element("b", "", number), number && " ", episode.name, " ",
            element("span", "", [timeText(episode), stoppedText(episode)].filter(Boolean).join(" · ")));
    }

    function detailsLink(title) {
        var link = element("a", "settings-btn settings-btn-secondary", "Details");
        link.href = "/item/" + encodeURIComponent(title.id) + (title.type === "Series" ? "?type=series&name=" + encodeURIComponent(title.name) : "");
        return link;
    }

    function dateLine(day) {
        return element("p", "diary-date", element("span", "diary-wide", dateText(day, "long")), element("span", "diary-narrow", dateText(day, "short")));
    }

    function show(position) {
        current = position;
        if (entries[position] !== at) keepInAddress();
        var entry = at = entries[position], title = titles[entry.title], isSeries = title.type === "Series", stopped = stoppedText(entry);
        // The episodes have their own times
        var about = [title.year, !isSeries && timeText(entry), lengthText(entry.seconds)].filter(Boolean).join(" · ");
        clearStage();
        stage.append(poster(title), element("div", "diary-text",
            dateLine(entry.day),
            element("h2", "", title.name),
            element("p", "", about, stopped && element("span", "diary-stopped", " · " + stopped)),
            isSeries && element("ol", "", ...entry.episodes.map(episodeRow)),
            title.id && detailsLink(title)));
        point();
        resting = setTimeout(function() {
            loadLarge(title);
            showBackdrop(title);
        }, 120);
    }

    // --- The film strip. Only the frames near its visible part exist
    var NEXT_FRAME = 5, NEXT_DAY = 14, NEXT_MONTH = 40;
    var strip = root.querySelector(".diary-strip"), film = strip.querySelector(".diary-film");
    var FRAME = parseFloat(getComputedStyle(strip).getPropertyValue("--frame"));
    var middles;  // of the frames, from the middle of the first one. An entry is in the middle when the strip is scrolled by this
    var frames = new Map();
    var target = null;  // where the strip is on its way to, while the stage already shows it
    var isHeld = false, settling;
    var wheel = null;  // which way it turns and the entry it started from, until the strip rests

    function layOut() {
        var x = 0;
        middles = entries.map(function(entry, position) {
            var before = entries[position - 1];
            if (before) x += FRAME + (before.day === entry.day ? NEXT_FRAME : isSameMonth(before, entry) ? NEXT_DAY : NEXT_MONTH);
            return x;
        });
        film.style.width = x + "px";
        frames.forEach(function(made) { made.remove(); });
        frames.clear();
    }

    function isSameMonth(one, other) { return one.day.slice(0, 7) === other.day.slice(0, 7); }

    // S2 E3–E5, or how many if there are gaps
    function episodesText(entry) {
        if (entry.episodes.length === 1) return numberText(entry.episodes[0]);
        var numbers = entry.episodes.map(function(episode) { return episode.number; });
        var first = Math.min.apply(null, numbers), last = Math.max.apply(null, numbers), season = entry.episodes[0].season;
        var isRange = !numbers.includes(null) && last - first === numbers.length - 1 && entry.episodes.every(function(episode) { return episode.season === season; });
        return isRange ? numberText({ season: season, number: first }) + "–E" + last : entry.episodes.length + " episodes";
    }

    function frame(position) {
        var entry = entries[position], before = entries[position - 1], title = titles[entry.title];
        var episodes = title.type === "Series" && episodesText(entry), isNewMonth = !before || !isSameMonth(before, entry);
        var made = element("button", "diary-frame", poster(title), episodes && element("i", "", episodes),
            (isNewMonth || before.day !== entry.day) && element("span", "",
                isNewMonth && element("b", "", noon(entry.day).toLocaleDateString("en-GB", { month: "short" }) + " "),
                noon(entry.day).toLocaleDateString("en-GB", { weekday: "short", day: "numeric" })));
        made.type = "button";
        made.tabIndex = -1;  // the arrow keys lead here
        made.setAttribute("aria-label", title.name + (episodes ? ", " + episodes : ""));
        made.classList.toggle("is-stopped", !entry.finished);
        made.style.left = middles[position] - FRAME / 2 + "px";
        made.addEventListener("click", function() { goTo(position, true); });
        return made;
    }

    // The first position whose middle is not before x
    function positionFrom(x) {
        var low = 0, high = middles.length;
        while (low < high) {
            var between = (low + high) >> 1;
            if (middles[between] < x) low = between + 1; else high = between;
        }
        return low;
    }

    function nearest(x) {
        var after = Math.min(positionFrom(x), middles.length - 1);
        return after && x - middles[after - 1] < middles[after] - x ? after - 1 : after;
    }

    function drawStrip() {
        var x = strip.scrollLeft, reach = strip.clientWidth;  // half a width more than visible on both sides
        var from = positionFrom(x - reach), to = positionFrom(x + reach);
        frames.forEach(function(made, position) {
            if (position >= from && position < to) return;
            cancelImage(made.querySelector("img"));
            made.remove();
            frames.delete(position);
        });
        for (var position = from; position < to; position++) {
            if (!frames.has(position)) {
                frames.set(position, frame(position));
                film.append(frames.get(position));
            }
            if (position === current) frames.get(position).setAttribute("aria-current", "true");
            else frames.get(position).removeAttribute("aria-current");
        }
    }

    function goTo(position, isSmooth) {
        var isMoving = isSmooth && !matchMedia("(prefers-reduced-motion: reduce)").matches;
        target = position;
        wheel = null;
        if (position !== current) show(position);
        strip.scrollTo({ left: middles[position], behavior: isMoving ? "smooth" : "instant" });
        drawStrip();
        settleSoon();
    }

    // At rest, the entry of the stage is exactly in the middle
    function settleSoon() {
        clearTimeout(settling);
        settling = setTimeout(function() {
            var turned = wheel;
            target = wheel = null;
            if (current === null) return;
            // A slow turn does not get halfway to the next entry, but still means it. Not one there and back
            var isSlow = turned && entries[current] === turned.from && (strip.scrollLeft - middles[current]) * turned.step > 1;
            if (isSlow && entries[current + turned.step]) goTo(current + turned.step, true);
            else if (!isHeld && Math.abs(strip.scrollLeft - middles[current]) > 1) goTo(current, true);
        }, 180);
    }

    strip.addEventListener("scroll", function() {
        if (current === null) return;
        var position = nearest(strip.scrollLeft);
        if (target === null && position !== current) show(position);
        drawStrip();
        settleSoon();
    });

    strip.addEventListener("wheel", function(e) {
        if (e.ctrlKey || current === null) return;
        var isSideways = Math.abs(e.deltaX) > Math.abs(e.deltaY);
        target = null;
        wheel = { step: Math.sign(isSideways ? e.deltaX : e.deltaY), from: wheel ? wheel.from : at };
        settleSoon();
        if (isSideways) return;
        e.preventDefault();
        strip.scrollLeft += e.deltaY * (e.deltaMode === WheelEvent.DOM_DELTA_LINE ? 30 : 1);
    }, { passive: false });

    strip.addEventListener("touchstart", function(e) {
        target = wheel = null;
        isHeld = true;
        // On the frame itself: it can be gone from the strip when the finger leaves it
        ["touchend", "touchcancel"].forEach(function(end) {
            e.target.addEventListener(end, function() {
                isHeld = false;
                settleSoon();
            }, { once: true });
        });
    }, { passive: true });

    strip.addEventListener("pointerdown", function(e) {
        if (e.pointerType !== "mouse" || e.button) return;
        strip.scrollTo({ left: strip.scrollLeft, behavior: "instant" });  // it can still be on its way
        var startX = e.clientX, startLeft, isDragged = false;
        isHeld = true;
        wheel = null;
        function move(e) {
            if (!isDragged && Math.abs(e.clientX - startX) < 5) return;
            if (!isDragged) {
                isDragged = true;
                startLeft = strip.scrollLeft;  // only now, a stopped glide can report its place late
            }
            target = null;
            strip.scrollLeft = startLeft - (e.clientX - startX);
        }
        function end() {
            window.removeEventListener("pointermove", move);
            window.removeEventListener("pointerup", end);
            window.removeEventListener("pointercancel", end);
            isHeld = false;
            settleSoon();
            if (!isDragged) return;
            // The click that follows is not meant for a frame
            window.addEventListener("click", stop, true);
            setTimeout(function() { window.removeEventListener("click", stop, true); });
        }
        function stop(e) { e.stopPropagation(); }
        window.addEventListener("pointermove", move);
        window.addEventListener("pointerup", end);
        window.addEventListener("pointercancel", end);
    });

    new ResizeObserver(function() {
        if (!diary.length) return;
        drawStrip();
        nameMonths();
    }).observe(strip);

    document.addEventListener("keydown", function(e) {
        if (current === null || !entries.length || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest("input, textarea, select")) return;
        var steps = { ArrowLeft: current - 1, ArrowRight: current + 1 }, next = steps[e.key];
        if (e.target === bar && next === undefined) next = positionOfBarKey(e.key);
        if (next === undefined) return;
        e.preventDefault();
        if (next !== current && entries[next]) goTo(next, true);
    });

    // --- The bar of weeks, always over the whole diary
    var DAY = 864e5, bar = root.querySelector(".diary-weeks"), marks = bar.querySelector(".diary-marks"), pointer = bar.querySelector(".diary-pointer");
    var firstDay, dayCount;

    function dayNumber(day) { return Date.parse(day) / DAY; }

    function drawWeeks() {
        var first = dayNumber(diary[0].day), startOfWeek = display.week_start === "sunday" ? 0 : 1;
        firstDay = first - (new Date(first * DAY).getUTCDay() - startOfWeek + 7) % 7;
        var weeks = [];
        diary.forEach(function(entry) {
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
            var name = element("span", isYear ? "is-year" : "", isYear ? String(month / 12) : new Date(start).toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" }));
            name.style.left = left + "px";
            names.push(name);
        }
        marks.replaceChildren.apply(marks, names);
    }

    function point() {
        var part = (dayNumber(at.day) + 0.5 - firstDay) / dayCount, name = pointer.firstElementChild;
        name.textContent = noon(at.day).toLocaleDateString("en-GB", { month: "short", year: "numeric" });
        pointer.style.left = part * 100 + "%";
        name.style.translate = -part * 100 + "%";  // within the bar at both ends
        bar.setAttribute("aria-valuenow", Math.round(part * 100));
        bar.setAttribute("aria-valuetext", dateText(at.day, "long") + ", " + titles[at.title].name);
    }

    // What the keys of a slider lead to: the next entry, the next month with entries, or an end
    function positionOfBarKey(key) {
        var month = at.day.slice(0, 7);
        if (key === "ArrowDown") return current - 1;
        if (key === "ArrowUp") return current + 1;
        if (key === "PageDown") return entries.findLastIndex(function(entry) { return entry.day.slice(0, 7) < month; });
        if (key === "PageUp") return entries.findIndex(function(entry) { return entry.day.slice(0, 7) > month; });
        if (key === "Home") return 0;
        if (key === "End") return entries.length - 1;
    }

    // To the closest entry, the last one of its day
    function seek(e) {
        if (current === null) return;
        var box = bar.getBoundingClientRect(), part = Math.min(1, Math.max(0, (e.clientX - box.left) / box.width));
        var day = Math.floor(firstDay + part * dayCount), after = entries.findIndex(function(entry) { return dayNumber(entry.day) > day; });
        var before = after < 0 ? entries.length - 1 : after - 1;
        goTo(before < 0 || (after > 0 && dayNumber(entries[after].day) - day < day - dayNumber(entries[before].day)) ? after : before);
    }

    bar.addEventListener("pointerdown", function(e) {
        if (e.button) return;
        bar.setPointerCapture(e.pointerId);
        seek(e);
    });
    bar.addEventListener("pointermove", function(e) { if (bar.hasPointerCapture(e.pointerId)) seek(e); });

    // --- The address: the day and which entry of it, such as 2026-03-01.2
    var written = 0, writing;

    function address() {
        var position = diary.indexOf(at), first = position;
        while (first && diary[first - 1].day === at.day) first--;
        return at.day + "." + (position - first + 1);
    }

    // Browsers refuse more than about 100 changes in 30 seconds
    function keepInAddress() {
        clearTimeout(writing);
        writing = setTimeout(function() {
            written = Date.now();
            var url = new URL(location.href);
            url.searchParams.set("entry", address());
            history.replaceState(history.state, "", url);
        }, Math.max(0, written + 400 - Date.now()));
    }

    // Where the address leads, or to the last entry before it if this one is gone
    function positionInAddress() {
        var asked = (new URL(location.href).searchParams.get("entry") || "").split("."), day = asked[0];
        if (!day) return diary.length - 1;
        var first = diary.findIndex(function(entry) { return entry.day >= day; });
        if (first < 0) return diary.length - 1;
        if (diary[first].day !== day) return Math.max(first - 1, 0);
        var position = first;
        while (position - first + 1 < +asked[1] && diary[position + 1] && diary[position + 1].day === day) position++;
        return position;
    }

    // --- Search and filter
    var controls = root.querySelector(".diary-controls"), search = controls.querySelector("input"), type = "";

    function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }

    function filter() {
        var words = plain(search.value.trim());
        var matches = titles.map(function(title) {
            return (!type || (title.type === "Movie") === (type === "Movie")) && plain(title.name).includes(words);
        });
        entries = diary.filter(function(entry) { return matches[entry.title]; });
        layOut();
        if (!entries.length) {
            current = null;
            clearStage();
            say("Nothing found.");
            return;
        }
        // Stay, or go to the closest earlier one
        var place = diary.indexOf(at), later = new Set(diary.slice(place + 1));
        var after = entries.findIndex(function(entry) { return later.has(entry); });
        var position = after < 0 ? entries.length - 1 : Math.max(after - 1, 0);
        show(position);  // also if the position is the same, which can be another entry now
        goTo(position);
    }

    search.addEventListener("input", filter);
    controls.addEventListener("click", function(e) {
        var chosen = e.target.closest(".filter-btn");
        if (!chosen) return;
        type = chosen.dataset.type;
        controls.querySelectorAll(".filter-btn").forEach(function(button) {
            button.classList.toggle("active", button === chosen);
            button.setAttribute("aria-pressed", String(button === chosen));
        });
        filter();
    });

    function say(text) { stage.append(element("p", "empty-state", text)); }

    fetch("/api/users/" + encodeURIComponent(root.dataset.user) + "/diary").then(function(answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
    }).then(function(answer) {
        titles = answer.titles;
        diary = answer.entries;
        if (!diary.length) return say("Nothing watched yet.");
        root.classList.add("is-open");
        drawWeeks();
        at = diary[positionInAddress()];
        filter();
    }).catch(function() { say("The diary could not be loaded."); });
})();
