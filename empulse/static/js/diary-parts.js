/* The diary: what its parts draw with. */
(function() {
    var display = window.EMPULSE_DISPLAY || {}, LANGUAGE = document.documentElement.lang;
    // English has two orders for a date with a written month. The other languages have one
    var LOCALE = LANGUAGE !== "en" ? LANGUAGE : display.date_format === "MM/DD/YYYY" ? "en-US" : "en-GB";
    var REST_DELAY = 120;  // milliseconds on an entry before the pictures are loaded that are not needed to pass it

    // The place in time of a diary without entries: no title and no day, so in no month either
    var NO_ENTRY = { title: null, day: "" };
    var NOTHING_WATCHED = t("Nothing watched yet."), NOTHING_FOUND = t("Nothing found.");

    function element(tag, className) {
        var made = document.createElement(tag);
        if (className) made.className = className;
        made.append.apply(made, Array.prototype.slice.call(arguments, 2).filter(Boolean));
        return made;
    }

    function emptyState(text) { return element("p", "empty-state", text); }

    function noon(day) { return new Date(day + "T12:00:00"); }

    function dateText(day, length) {
        return noon(day).toLocaleDateString(LOCALE, {
            weekday: length, day: "numeric", month: length, year: "numeric"
        });
    }

    // Without the weekday
    function dayText(day, month) {
        return noon(day).toLocaleDateString(LOCALE, { day: "numeric", month: month, year: "numeric" });
    }

    // Without the year or the day, for which the display settings have no order
    function shortDate(day, shown) { return noon(day).toLocaleDateString(LANGUAGE === "en" ? "en-GB" : LANGUAGE, shown); }

    function daysInMonth(day) { return new Date(+day.slice(0, 4), +day.slice(5, 7), 0).getDate(); }

    // 0 for the day a week starts with
    function dayOfWeek(day) { return (noon(day).getDay() - (display.week_start === "sunday" ? 0 : 1) + 7) % 7; }

    function monthOf(entry) { return entry.day.slice(0, 7); }

    // Of an entry or an episode. One that was continued on a later day only has the time of its end
    function timeText(part) {
        var time = part.time, hour = +time.slice(0, 2);
        if (display.time_format === "12h") time = (hour % 12 || 12) + time.slice(2) + (hour < 12 ? " AM" : " PM");
        return part.time_is_end ? t("until %(time)s", { time: time }) : time;
    }

    function lengthText(seconds) {
        var minutes = Math.max(1, Math.round(seconds / 60)), rest = minutes % 60;
        if (minutes < 60) return minutes + " min";
        return empulseFormat.number(Math.floor(minutes / 60)) + " h" + (rest ? " " + rest + " min" : "");
    }

    // Of an entry or an episode. Empty if it was not stopped anywhere
    function stoppedText(part) {
        if (part.stopped_at === null) return "";
        var percent = Math.round(part.stopped_at);
        // Someone who skipped to the end has not finished it either
        return percent && percent < 100 ? t("Stopped at %(percent)s%", { percent: percent }) : t("Not finished");
    }

    // Stopped before it was finished. Playing only the credits on the next day is neither
    function isStopped(part) {
        if (part.finished) return false;
        return part.episodes && part.episodes.length ? part.episodes.some(isStopped) : part.stopped_at !== null;
    }

    function numberText(episode) {
        return [episode.season !== null && "S" + episode.season, episode.number !== null && "E" + episode.number].filter(Boolean).join(" ");
    }

    // With its name if it has no number
    function episodeText(episode) {
        return episode.number === null ? [numberText(episode), episode.name].filter(Boolean).join(" ") : numberText(episode);
    }

    // S2 E3–E5, or how many if there are gaps
    function episodesText(entry) {
        if (entry.episodes.length === 1) return numberText(entry.episodes[0]);
        var numbers = entry.episodes.map(function(episode) { return episode.number; });
        var first = Math.min.apply(null, numbers), last = Math.max.apply(null, numbers), season = entry.episodes[0].season;
        var isRange = !numbers.includes(null) && last - first === numbers.length - 1 && entry.episodes.every(function(episode) { return episode.season === season; });
        return isRange ? numberText({ season: season, number: first }) + "–E" + last : episodeCount(entry.episodes.length);
    }

    function episodeCount(count) { return tn("%(num)s episode", "%(num)s episodes", count); }

    // Counts what was finished, but the time of everything
    function sums(entries, titles) {
        var movies = 0, episodes = 0, seconds = 0;
        entries.forEach(function(entry) {
            var type = titles[entry.title].type;
            seconds += entry.seconds;
            if (type === "Movie") movies += entry.finished;
            else if (type === "Episode") episodes += entry.finished;
            else episodes += entry.episodes.filter(function(episode) { return episode.finished; }).length;
        });
        return { movies: movies, episodes: episodes, seconds: seconds };
    }

    function sumsText(entries, titles) {
        var sum = sums(entries, titles);
        return [sum.movies && tn("%(num)s movie", "%(num)s movies", sum.movies), sum.episodes && episodeCount(sum.episodes),
            sum.seconds < 3600 ? lengthText(sum.seconds) : empulseFormat.number(Math.round(sum.seconds / 3600)) + " h"].filter(Boolean).join(" · ");
    }

    var SEEN = t("Seen according to Emby");

    function finishedText(count) {
        return [t("Finished once"), t("Finished twice")][count - 1] || t("Finished %(count)s times", { count: empulseFormat.number(count) });
    }

    // How much of one title was watched. entries are all of it
    function titleSumsText(entries, titles) {
        if (!entries.length) return SEEN;
        var sum = sums(entries, titles), count = sum.movies + sum.episodes, last = entries[entries.length - 1], text;
        if (titles[last.title].type === "Series") text = count ? episodeCount(count) : t("Not finished");
        else text = count ? finishedText(count) : stoppedText(last) || t("Not finished");
        return text + " · " + lengthText(sum.seconds);
    }

    function imageUrl(title, width) { return "/api/img/" + encodeURIComponent(title.id) + "?placeholder=0&w=" + width; }

    // A lazy one is loaded when it is almost visible
    function image(title, width, isLazy) {
        var made = new Image();
        if (isLazy) made.loading = "lazy";
        made.src = imageUrl(title, width);
        made.alt = "";
        return made;
    }

    // Small, which the browser mostly has already
    function poster(title, isLazy) {
        var missing = element("div", "diary-poster diary-no-poster", element("b", "", title.name), element("span", "", title.year && String(title.year)));
        if (!title.id || title.hasNoPoster) return missing;
        var made = image(title, 150, isLazy);
        made.className = "diary-poster";
        made.addEventListener("error", function() {
            title.hasNoPoster = true;
            made.replaceWith(missing);
        });
        return made;
    }

    // The colours of a poster behind something, once it is loaded. Null if there is none. Blurred by drawing it with only
    // so many pixels in a row: a blur in CSS is calculated again for every frame of a flight, which only fast computers can do.
    // The same is true for the brightness of many of them, so that can be given here
    function blurred(poster, className, pixels, brightness) {
        if (!poster.matches("img")) return null;
        var made = element("canvas", className);
        poster.addEventListener("load", function() {
            var small = document.createElement("canvas");
            small.width = pixels;
            small.height = Math.round(pixels * poster.naturalHeight / poster.naturalWidth) || 1;
            made.width = small.width * 4;
            made.height = small.height * 4;
            // Enlarged a first time here, which is smoother than what the browser does with the rest
            [[small, poster], [made, small]].forEach(function(step) {
                var pen = step[0].getContext("2d");
                pen.imageSmoothingQuality = "high";
                pen.drawImage(step[1], 0, 0, step[0].width, step[0].height);
            });
            if (!brightness) return;
            var shade = made.getContext("2d");
            shade.globalAlpha = 1 - brightness;
            shade.fillRect(0, 0, made.width, made.height);
        }, { once: true });
        poster.addEventListener("error", function() { made.remove(); });
        return made;
    }

    // For a day or a card, behind everything on it. brightness is from 0 to 1
    function tint(poster, brightness) { return blurred(poster, "diary-tint", 7, brightness); }

    // Of what is about to be removed. Otherwise the visible ones wait for it
    function cancelImage(made) {
        if (made) made.removeAttribute("src");
    }

    // A poster for the stage: show(title) gives it, small until the large one is loaded, and clear() stops that
    function largePoster() {
        var restTimer, small, large;

        function clear() {
            clearTimeout(restTimer);
            cancelImage(small);
            cancelImage(large);
            small = large = null;
        }

        return {
            clear: clear,
            show: function(title) {
                clear();
                var shown = poster(title);
                if (!shown.matches("img")) return shown;
                small = shown;
                if (title.hasLargePoster) small.src = imageUrl(title, 600);  // the browser has it already
                else restTimer = setTimeout(function() {
                    if (title.hasNoPoster) return;
                    large = image(title, 600);
                    // Shown by the small one, which can be on its flight from another view
                    large.addEventListener("load", function() {
                        title.hasLargePoster = true;
                        shown.src = this.src;
                    });
                }, REST_DELAY);
                return shown;
            }
        };
    }

    // Null if they may not open it
    function detailsLink(title) {
        if (!title.id) return null;
        var link = element("a", "settings-btn settings-btn-secondary", t("Details"));
        link.href = "/item/" + encodeURIComponent(title.id) + (title.type === "Series" ? "?type=series&name=" + encodeURIComponent(title.name) : "");
        return link;
    }

    // The name of a title on the stage. A long one is smaller, so that there is room for the rest
    function heading(title) { return element("h2", title.name.length > 24 ? "is-long" : "", title.name); }

    function markCurrent(button, isCurrent) {
        if (isCurrent) button.setAttribute("aria-current", "true"); else button.removeAttribute("aria-current");
    }

    // One of several buttons beside each other
    function choose(button) {
        button.parentElement.querySelectorAll(".filter-btn").forEach(function(other) {
            other.classList.toggle("active", other === button);
            other.setAttribute("aria-pressed", String(other === button));
        });
    }

    function hasModifier(e) { return e.altKey || e.ctrlKey || e.metaKey || e.shiftKey; }

    window.diaryParts = {
        REST_DELAY: REST_DELAY, NO_ENTRY: NO_ENTRY, NOTHING_WATCHED: NOTHING_WATCHED, NOTHING_FOUND: NOTHING_FOUND,
        element: element, emptyState: emptyState, dateText: dateText, dayText: dayText, shortDate: shortDate, daysInMonth: daysInMonth,
        dayOfWeek: dayOfWeek, monthOf: monthOf, timeText: timeText, lengthText: lengthText,
        stoppedText: stoppedText, isStopped: isStopped, numberText: numberText, episodeText: episodeText, episodesText: episodesText,
        sums: sums, sumsText: sumsText, titleSumsText: titleSumsText,
        poster: poster, blurred: blurred, tint: tint, cancelImage: cancelImage, largePoster: largePoster, detailsLink: detailsLink, heading: heading,
        markCurrent: markCurrent, choose: choose, hasModifier: hasModifier
    };
})();
