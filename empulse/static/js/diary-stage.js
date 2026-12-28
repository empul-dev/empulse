/* The diary: one entry large, with its poster. */
(function() {
    var element = diaryParts.element, dateText = diaryParts.dateText, timeText = diaryParts.timeText, stoppedText = diaryParts.stoppedText;

    function episodeRow(episode) {
        var number = diaryParts.numberText(episode);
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

    window.createDiaryStage = function(root, place) {
        var stage = root.querySelector(".diary-stage"), restTimer;
        var large;  // the poster that the small one waits for

        function clear() {
            clearTimeout(restTimer);
            diaryParts.cancelImage(stage.querySelector("img"));
            diaryParts.cancelImage(large);
            large = null;
            stage.replaceChildren();
        }

        function loadLarge() {
            var small = stage.querySelector("img.diary-poster");
            if (!small) return;
            large = diaryParts.image(place.title(), 600);
            large.className = "diary-poster";
            large.addEventListener("load", function() { small.replaceWith(large); });
        }

        function show() {
            clear();
            if (place.position === null) return stage.append(element("p", "empty-state", "Nothing found."));
            var entry = place.entry, title = place.title(), isSeries = title.type === "Series", stopped = stoppedText(entry);
            // The episodes have their own times
            var about = [title.year, !isSeries && timeText(entry), diaryParts.lengthText(entry.seconds)].filter(Boolean).join(" · ");
            stage.append(diaryParts.poster(title), element("div", "diary-text",
                dateLine(entry.day),
                element("h2", "", title.name),
                element("p", "", about, stopped && element("span", "diary-stopped", " · " + stopped)),
                isSeries && element("ol", "", ...entry.episodes.map(episodeRow)),
                title.id && detailsLink(title)));
            restTimer = setTimeout(loadLarge, 120);
        }

        place.onMove(function(how, isOtherEntry) { if (isOtherEntry || how === "filter") show(); });
        show();
    };
})();
