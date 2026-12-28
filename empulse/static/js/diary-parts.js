/* The diary: what its parts draw with. */
(function() {
    var display = window.EMPULSE_DISPLAY || {};

    function element(tag, className) {
        var made = document.createElement(tag);
        if (className) made.className = className;
        made.append.apply(made, Array.prototype.slice.call(arguments, 2).filter(Boolean));
        return made;
    }

    function emptyState(text) { return element("p", "empty-state", text); }

    function noon(day) { return new Date(day + "T12:00:00"); }

    function dateText(day, length) {
        return noon(day).toLocaleDateString(display.date_format === "MM/DD/YYYY" ? "en-US" : "en-GB", {
            weekday: length, day: "numeric", month: length, year: "numeric"
        });
    }

    // Without the year or the day, for which the display settings have no order
    function shortDate(day, shown) { return noon(day).toLocaleDateString("en-GB", shown); }

    function daysInMonth(day) { return new Date(+day.slice(0, 4), +day.slice(5, 7), 0).getDate(); }

    // 0 for the day a week starts with
    function dayOfWeek(day) { return (noon(day).getDay() - (display.week_start === "sunday" ? 0 : 1) + 7) % 7; }

    function monthOf(entry) { return entry.day.slice(0, 7); }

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

    // S2 E3–E5, or how many if there are gaps
    function episodesText(entry) {
        if (entry.episodes.length === 1) return numberText(entry.episodes[0]);
        var numbers = entry.episodes.map(function(episode) { return episode.number; });
        var first = Math.min.apply(null, numbers), last = Math.max.apply(null, numbers), season = entry.episodes[0].season;
        var isRange = !numbers.includes(null) && last - first === numbers.length - 1 && entry.episodes.every(function(episode) { return episode.season === season; });
        return isRange ? numberText({ season: season, number: first }) + "–E" + last : entry.episodes.length + " episodes";
    }

    function image(title, width) {
        var made = new Image();
        made.src = "/api/img/" + encodeURIComponent(title.id) + "?placeholder=0&w=" + width;
        made.alt = "";
        return made;
    }

    // Small, which the browser mostly has already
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

    // The colours of a poster behind something. Null if there is none
    function blurredPoster(title, className) {
        if (!title.id || title.hasNoPoster) return null;
        var made = image(title, 150);
        made.className = className;
        made.addEventListener("error", function() { made.remove(); });
        return made;
    }

    // Of what is about to be removed. Otherwise the visible ones wait for it
    function cancelImage(made) {
        if (made) made.removeAttribute("src");
    }

    window.diaryParts = {
        REST_DELAY: 120,  // milliseconds on an entry before its larger pictures are loaded
        element: element, emptyState: emptyState, dateText: dateText, shortDate: shortDate, daysInMonth: daysInMonth, dayOfWeek: dayOfWeek, monthOf: monthOf, timeText: timeText, lengthText: lengthText,
        stoppedText: stoppedText, numberText: numberText, episodesText: episodesText,
        image: image, poster: poster, blurredPoster: blurredPoster, cancelImage: cancelImage
    };
})();
