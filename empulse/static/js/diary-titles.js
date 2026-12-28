/* The diary: every title once, as cards. */
(function() {
    var element = diaryParts.element;

    var ORDERS = {
        last: function() { return 0; },  // they are in this order already
        time: function(one, other) { return other.seconds - one.seconds; },
        name: function(one, other) { return one.title.name.localeCompare(other.title.name, "en", { numeric: true }); }
    };

    // light(entries) shows in the bar when that was, light(null) nothing. openTitle(number) is called once a card has been chosen
    window.createDiaryTitles = function(root, place, light, openTitle) {
        var list = root.querySelector(".diary-titles"), wall = list.querySelector(".diary-cards"), orders = Array.from(list.querySelectorAll("[data-order]"));
        var isOpen = false, order = "last", scrolled = 0;
        var cards = new Map();  // by the number of their title, in the order they are shown

        function clear() {
            light(null);
            wall.querySelectorAll("img").forEach(diaryParts.cancelImage);
            wall.replaceChildren();
            cards.clear();
        }

        function lastText(entry, title) {
            var day = element("span", "", diaryParts.dayText(entry.day, "short"));
            if (title.type !== "Series") return element("span", "", day);
            var episode = entry.episodes[entry.episodes.length - 1];
            return element("span", "", element("span", "", diaryParts.episodeText(episode)), " · ", day);
        }

        function card(number, entries) {
            var title = place.titles[number], isLazy = number !== place.entry.title;  // this one flies
            var made = element("button", "", diaryParts.blurredPoster(title, "diary-tint", isLazy), diaryParts.poster(title, isLazy),
                element("span", "diary-card-text", element("b", "", title.name), lastText(entries[entries.length - 1], title),
                    element("span", "", diaryParts.titleSumsText(entries, place.titles))));
            made.type = "button";
            made.title = title.name;
            made.classList.toggle("is-stopped", !entries.some(function(entry) { return entry.finished; }));
            made.addEventListener("mouseenter", function() { light(entries); });
            made.addEventListener("mouseleave", lightFocused);
            made.addEventListener("focus", function() { light(entries); });
            made.addEventListener("blur", function() { light(null); });
            made.addEventListener("click", function() { openTitle(number); });
            return made;
        }

        function lightFocused() {
            var focused = Array.from(cards.keys()).find(function(number) { return cards.get(number) === document.activeElement; });
            light(focused === undefined ? null : place.entriesOf(focused));
        }

        function draw() {
            clear();
            list.classList.toggle("is-empty", place.position === null);
            if (place.position === null) return wall.append(diaryParts.emptyState("Nothing found."));
            var numbers = Array.from(new Set(place.entries.map(function(entry) { return entry.title; }).reverse()));
            numbers.map(function(number) {
                var entries = place.entriesOf(number);
                return { number: number, title: place.titles[number], entries: entries, seconds: entries.reduce(function(sum, entry) { return sum + entry.seconds; }, 0) };
            }).sort(ORDERS[order]).forEach(function(shown) { cards.set(shown.number, card(shown.number, shown.entries)); });
            wall.append(...cards.values());
            list.querySelector("h2").textContent = diaryParts.countText(numbers.length, "title");
            list.querySelector(".diary-sums").textContent = diaryParts.sumsText(place.entries, place.titles);
        }

        function redraw() {
            draw();
            wall.scrollTop = 0;
        }

        function isVisible(card) {
            var box = card.getBoundingClientRect(), frame = wall.getBoundingClientRect();
            return box.bottom > frame.top && box.top < frame.bottom;
        }

        function currentCard() { return place.position === null ? null : cards.get(place.entry.title); }

        orders.forEach(function(button) {
            button.addEventListener("click", function() {
                order = button.dataset.order;
                diaryParts.choose(button);
                redraw();
            });
        });

        place.onMove(function(how) { if (isOpen && how === "filter") redraw(); });

        return {
            // Where it was left, unless the current title is somewhere else
            open: function() {
                isOpen = true;
                list.hidden = false;
                draw();
                wall.scrollTop = scrolled;
                var current = currentCard();
                if (current && !isVisible(current)) current.scrollIntoView({ block: "center", behavior: "instant" });
            },
            close: function() {
                if (isOpen) scrolled = wall.scrollTop;
                isOpen = false;
                list.hidden = true;
                clear();
            },
            focus: function() {
                var current = currentCard();
                if (current) current.focus({ preventScroll: true });
            },
            // To the next or the previous card
            step: function(step) {
                var all = Array.from(cards.values()), from = all.indexOf(document.activeElement);
                var to = from < 0 ? currentCard() : all[from + step];
                if (to) to.focus();
            },
            posters: function(entry) {
                var shown = cards.get(entry.title);
                return shown && isVisible(shown) ? [{ entry: entry, poster: shown.querySelector(".diary-poster") }] : [];
            }
        };
    };
})();
