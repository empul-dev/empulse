// The diary, see web/diary.py. The rules about what counts are in db/diary.py.
(function() {
    var root = document.getElementById("diary");
    var display = window.EMPULSE_DISPLAY || {};
    var titles, entries, current;

    function element(tag, className) {
        var made = document.createElement(tag);
        if (className) made.className = className;
        made.append.apply(made, Array.prototype.slice.call(arguments, 2).filter(Boolean));
        return made;
    }

    function dateText(day) {
        return new Date(day + "T12:00:00").toLocaleDateString(display.date_format === "MM/DD/YYYY" ? "en-US" : "en-GB", {
            weekday: "long", day: "numeric", month: "long", year: "numeric"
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

    function poster(title) {
        var missing = element("div", "diary-poster diary-no-poster", element("b", "", title.name), element("span", "", title.year && String(title.year)));
        if (!title.id) return missing;
        var made = image(title, 600);
        made.className = "diary-poster";
        made.addEventListener("error", function() { made.replaceWith(missing); });
        return made;
    }

    function backdrop(title) {
        if (!title.id) return null;
        var made = image(title, 150);
        made.className = "diary-backdrop";
        made.addEventListener("error", function() { made.remove(); });
        return made;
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

    function show(position) {
        current = position;
        var entry = entries[position], title = titles[entry.title], isSeries = title.type === "Series", stopped = stoppedText(entry);
        // The episodes have their own times
        var about = [title.year, !isSeries && timeText(entry), lengthText(entry.seconds)].filter(Boolean).join(" · ");
        var stage = element("div", "diary-stage", poster(title), element("div", "diary-text",
            element("p", "diary-date", dateText(entry.day)),
            element("h2", "", title.name),
            element("p", "", about, stopped && element("span", "diary-stopped", " · " + stopped)),
            isSeries && element("ol", "", ...entry.episodes.map(episodeRow)),
            title.id && detailsLink(title)));
        root.querySelectorAll(".diary-stage, .diary-backdrop").forEach(function(old) { old.remove(); });
        root.append.apply(root, [backdrop(title), stage].filter(Boolean));
    }

    document.addEventListener("keydown", function(e) {
        if (!entries || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest("input, textarea, select")) return;
        var next = current + ({ ArrowLeft: -1, ArrowRight: 1 }[e.key] || 0);
        if (next !== current && entries[next]) {
            e.preventDefault();
            show(next);
        }
    });

    function say(text) { root.append(element("p", "empty-state", text)); }

    fetch("/api/users/" + encodeURIComponent(root.dataset.user) + "/diary").then(function(answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
    }).then(function(diary) {
        titles = diary.titles;
        entries = diary.entries;
        if (entries.length) show(entries.length - 1);
        else say("Nothing watched yet.");
    }).catch(function() { say("The diary could not be loaded."); });
})();
