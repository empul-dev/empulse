/* The diary: every title once, as cards. */
(function() {
    var element = diaryParts.element;

    var ORDERS = {
        last: function() { return 0; },  // they are in this order already
        time: function(one, other) { return other.seconds - one.seconds; },
        name: function(one, other) { return one.title.name.localeCompare(other.title.name, "en", { numeric: true }); }
    };

    // Kept for a reload. Browsers can refuse to store anything
    var ORDER_KEY = "empulse-diary-order";

    function readOrder() {
        try {
            var order = sessionStorage.getItem(ORDER_KEY);
            return ORDERS[order] ? order : "last";
        } catch (e) { return "last"; }
    }

    function keepOrder(order) {
        try { sessionStorage.setItem(ORDER_KEY, order); } catch (e) { /* only a reload forgets it */ }
    }

    function lastText(entry, title) {
        var day = diaryParts.dayText(entry.day, "short");
        if (title.type !== "Series") return element("span", "", day);
        var episode = diaryParts.episodeText(entry.episodes[entry.episodes.length - 1]);
        return element("span", "diary-card-last", element("span", "", episode), element("span", "", " · " + day));
    }

    // light(entries) shows in the bar when that was, light(null) nothing. openTitle(number) is called once a card has been chosen
    window.createDiaryTitles = function(root, place, light, openTitle) {
        var list = root.querySelector(".diary-titles"), wall = list.querySelector(".diary-cards"), orders = Array.from(list.querySelectorAll("[data-order]"));
        var isOpen = false, order = readOrder();
        var scrolled = null;  // where the list was left, null if it was not open yet or has other cards now
        var focusedEntries = null;  // those of the card with the focus
        var pointer = {};  // where the mouse was last
        var reachable;  // the only card for the tab key, the arrow keys lead to the others
        var cards = new Map();  // by the number of their title, in the order they are shown

        function clear() {
            light(focusedEntries = null);
            wall.querySelectorAll("img").forEach(diaryParts.cancelImage);
            wall.replaceChildren();
            cards.clear();
        }

        function card(number, entries) {
            var title = place.titles[number], isLazy = number !== place.entry.title;  // this one flies
            var made = element("button", "", diaryParts.blurredPoster(title, "diary-tint", isLazy), diaryParts.poster(title, isLazy),
                element("span", "diary-card-text", element("b", "", title.name), lastText(entries[entries.length - 1], title),
                    element("span", "", diaryParts.titleSumsText(entries, place.titles))));
            made.type = "button";
            made.tabIndex = -1;
            made.title = title.name;
            made.classList.toggle("is-stopped", !entries.some(function(entry) { return entry.finished; }));
            made.addEventListener("mouseenter", function() { if (!focusedEntries) light(entries); });
            made.addEventListener("mousemove", function(e) {
                // The keyboard scrolls the list below a resting mouse, which means nothing
                if (e.screenX !== pointer.x || e.screenY !== pointer.y) light(entries);
                pointer = { x: e.screenX, y: e.screenY };
            });
            made.addEventListener("mouseleave", function() { light(focusedEntries); });
            made.addEventListener("focus", function() {
                makeReachable(made);
                light(focusedEntries = entries);
            });
            made.addEventListener("blur", function() { light(focusedEntries = null); });
            made.addEventListener("click", function() { openTitle(number); });
            return made;
        }

        function makeReachable(card) {
            if (reachable) reachable.tabIndex = -1;
            reachable = card;
            card.tabIndex = 0;
        }

        function draw() {
            clear();
            list.classList.toggle("is-empty", place.position === null);
            if (place.position === null) return wall.append(diaryParts.emptyState("Nothing found."));
            var numbers = Array.from(new Set(place.entries.map(function(entry) { return entry.title; }).reverse()));
            numbers.map(function(number) {
                var entries = place.entriesOf(number);
                return { number: number, title: place.titles[number], entries: entries, seconds: diaryParts.sums(entries, place.titles).seconds };
            }).sort(ORDERS[order]).forEach(function(shown) { cards.set(shown.number, card(shown.number, shown.entries)); });
            wall.append(...cards.values());
            makeReachable(currentCard());
            list.querySelector("h2").textContent = diaryParts.countText(numbers.length, "title");
            list.querySelector(".diary-sums").textContent = diaryParts.sumsText(place.entries, place.titles);
        }

        function redraw() {
            draw();
            wall.scrollTop = 0;
        }

        // From 0 to 1
        function visiblePart(shown) {
            var box = shown.getBoundingClientRect(), frame = wall.getBoundingClientRect();
            return Math.max(0, Math.min(box.bottom, frame.bottom) - Math.max(box.top, frame.top)) / box.height;
        }

        function currentCard() { return place.position === null ? null : cards.get(place.entry.title); }

        orders.forEach(function(button) {
            button.addEventListener("click", function() {
                order = button.dataset.order;
                keepOrder(order);
                diaryParts.choose(button);
                redraw();
            });
        });

        // To the card that is so many further on
        function step(count) {
            var all = Array.from(cards.values()), from = all.indexOf(document.activeElement), to = from < 0 ? currentCard() : all[from + count];
            if (to) to.focus();
        }

        // A row up or down
        wall.addEventListener("keydown", function(e) {
            var direction = { ArrowUp: -1, ArrowDown: 1 }[e.key], all = Array.from(cards.values());
            if (!direction || diaryParts.hasModifier(e)) return;
            e.preventDefault();
            step(direction * all.filter(function(card) { return card.offsetTop === all[0].offsetTop; }).length);
        });

        place.onMove(function(how) {
            if (how !== "filter") return;
            if (isOpen) redraw(); else scrolled = null;
        });
        diaryParts.choose(list.querySelector('[data-order="' + order + '"]'));

        return {
            // At the current title. Where it was left if that shows it, or if they go "back". At the top if it was "filtered"
            open: function(how) {
                isOpen = true;
                list.hidden = false;
                draw();
                wall.scrollTop = scrolled || 0;
                if (how === "filtered" || (how === "back" && scrolled !== null)) return;
                var current = currentCard();
                if (current && !visiblePart(current)) current.scrollIntoView({ block: "center", behavior: "instant" });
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
            step: step,
            posters: function(entry) {
                var shown = cards.get(entry.title), poster = shown && shown.querySelector(".diary-poster");
                return poster && visiblePart(poster) >= 0.5 ? [{ entry: entry, poster: poster }] : [];  // it would fly over what covers it
            }
        };
    };
})();
