/* The diary: one entry large, with its poster. */
(function() {
    var element = diaryParts.element, dateText = diaryParts.dateText, timeText = diaryParts.timeText, stoppedText = diaryParts.stoppedText;

    function episodeRow(episode) {
        var number = diaryParts.numberText(episode);
        return element("li", "", number && element("b", "", number), number && " ", episode.name, " ",
            element("span", "", [timeText(episode), stoppedText(episode)].filter(Boolean).join(" · ")));
    }

    // openCalendar() is called when the date is clicked, openTitle(number) to see all days of the title
    window.createDiaryStage = function(root, place, openCalendar, openTitle) {
        var stage = root.querySelector(".diary-stage"), isOpen = false, poster = diaryParts.largePoster();

        function clear() {
            poster.clear();
            stage.replaceChildren();
        }

        function dateLine(day) {
            var button = element("button", "", element("span", "diary-wide", dateText(day, "long")), element("span", "diary-narrow", dateText(day, "short")));
            button.type = "button";
            button.title = t("Show in the calendar");
            button.addEventListener("click", openCalendar);
            return element("p", "diary-date", button);
        }

        function daysButton() {
            var count = place.entriesOf(place.entry.title).length;
            if (count < 2) return null;
            var button = element("button", "settings-btn settings-btn-secondary", tn("Watched on %(num)s day", "Watched on %(num)s days", count));
            button.type = "button";
            button.addEventListener("click", function() { openTitle(place.entry.title); });
            return button;
        }

        function show() {
            var focused = [".diary-date button", "button.settings-btn", "a"].find(function(control) { return document.activeElement === stage.querySelector(control); });
            clear();
            if (place.position === null) return stage.append(diaryParts.emptyState(place.noMatchText));
            var entry = place.entry, title = place.title(), isSeries = title.type === "Series", stopped = stoppedText(entry);
            // The episodes have their own times
            var about = [title.year, !isSeries && timeText(entry), diaryParts.lengthText(entry.seconds)].filter(Boolean).join(" · ");
            stage.append(poster.show(title), element("div", "diary-text",
                dateLine(entry.day),
                diaryParts.heading(title),
                element("p", "", about, stopped && element("span", "diary-stopped", " · " + stopped)),
                isSeries && element("ol", "", ...entry.episodes.map(episodeRow)),
                element("div", "diary-actions", daysButton(), diaryParts.detailsLink(title))));
            var toFocus = focused && stage.querySelector(focused);
            if (toFocus) toFocus.focus({ preventScroll: true });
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
