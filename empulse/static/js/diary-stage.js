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

    // openCalendar() is called when the date is clicked
    window.createDiaryStage = function(root, place, openCalendar) {
        var stage = root.querySelector(".diary-stage"), isOpen = false, restTimer;
        var large;  // the poster that the small one waits for

        function clear() {
            clearTimeout(restTimer);
            diaryParts.cancelImage(stage.querySelector("img"));
            diaryParts.cancelImage(large);
            large = null;
            stage.replaceChildren();
        }

        function dateLine(day) {
            var button = element("button", "", element("span", "diary-wide", dateText(day, "long")), element("span", "diary-narrow", dateText(day, "short")));
            button.type = "button";
            button.title = "Show in the calendar";
            button.addEventListener("click", openCalendar);
            return element("p", "diary-date", button);
        }

        function loadLarge() {
            var small = stage.querySelector("img.diary-poster");
            if (!small) return;
            large = diaryParts.image(place.title(), 600);
            // Shown by the small one, which can be on its flight from the calendar
            large.addEventListener("load", function() { small.src = this.src; });
        }

        function show() {
            var focused = [".diary-date button", "a"].find(function(control) { return document.activeElement === stage.querySelector(control); });
            clear();
            if (place.position === null) return stage.append(diaryParts.emptyState("Nothing found."));
            var entry = place.entry, title = place.title(), isSeries = title.type === "Series", stopped = stoppedText(entry);
            // The episodes have their own times
            var about = [title.year, !isSeries && timeText(entry), diaryParts.lengthText(entry.seconds)].filter(Boolean).join(" · ");
            stage.append(diaryParts.poster(title), element("div", "diary-text",
                dateLine(entry.day),
                element("h2", "", title.name),
                element("p", "", about, stopped && element("span", "diary-stopped", " · " + stopped)),
                isSeries && element("ol", "", ...entry.episodes.map(episodeRow)),
                title.id && detailsLink(title)));
            var toFocus = focused && stage.querySelector(focused);
            if (toFocus) toFocus.focus({ preventScroll: true });
            restTimer = setTimeout(loadLarge, diaryParts.REST_DELAY);
        }

        place.onMove(function(how, isOtherEntry) { if (isOpen && (isOtherEntry || how === "filter")) show(); });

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
            focus: function() {
                var date = stage.querySelector(".diary-date button");
                if (date) date.focus({ preventScroll: true });
            },
            // The posters that fly to the other view, with their entries
            posters: function() { return place.position === null ? [] : [{ entry: place.entry, poster: stage.querySelector(".diary-poster") }]; }
        };
    };
})();
