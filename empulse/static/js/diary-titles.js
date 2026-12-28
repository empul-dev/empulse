/* The diary: every title once, as cards. */
(function() {
    var element = diaryParts.element;

    var ORDERS = {
        last: function() { return 0; },  // they are in this order already
        time: function(one, other) { return other.seconds - one.seconds; },
        name: function(one, other) { return one.title.name.localeCompare(other.title.name, "en", { numeric: true }); }
    };

    // Kept for a reload. Browsers can refuse to store anything
    function readOrder() {
        try { return ORDERS[sessionStorage.getItem("empulse-diary-order")] ? sessionStorage.getItem("empulse-diary-order") : "last"; } catch (e) { return "last"; }
    }

    function keepOrder(order) {
        try { sessionStorage.setItem("empulse-diary-order", order); } catch (e) { /* only a reload forgets it */ }
    }

    // light(entries) shows in the bar when that was, light(null) nothing. openTitle(number) is called once a card has been chosen
    window.createDiaryTitles = function(root, place, light, openTitle) {
        var list = root.querySelector(".diary-titles"), wall = list.querySelector(".diary-cards"), orders = Array.from(list.querySelectorAll("[data-order]"));
        var isOpen = false, order = readOrder();
        var scrolled = null;  // where the list was left, null if it was not open yet
        var reachable;  // the only card for the tab key, the arrow keys lead to the others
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
            made.tabIndex = -1;
            made.title = title.name;
            made.classList.toggle("is-stopped", !entries.some(function(entry) { return entry.finished; }));
            made.addEventListener("mouseenter", function() { light(entries); });
            made.addEventListener("mouseleave", lightFocused);
            made.addEventListener("focus", function() {
                makeReachable(made);
                light(entries);
            });
            made.addEventListener("blur", function() { light(null); });
            made.addEventListener("click", function() { openTitle(number); });
            return made;
        }

        function makeReachable(card) {
            if (reachable) reachable.tabIndex = -1;
            reachable = card;
            card.tabIndex = 0;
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

        function isVisible(card) {
            var box = card.getBoundingClientRect(), frame = wall.getBoundingClientRect();
            return box.bottom > frame.top && box.top < frame.bottom;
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
            if (isOpen) redraw(); else scrolled = 0;
        });
        diaryParts.choose(list.querySelector('[data-order="' + order + '"]'));

        return {
            // Where it was left, but at the current title unless they go back
            open: function(isBack) {
                isOpen = true;
                list.hidden = false;
                draw();
                wall.scrollTop = scrolled;
                if (isBack && scrolled !== null) return;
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
            step: step,
            posters: function(entry) {
                var shown = cards.get(entry.title);
                return shown && isVisible(shown) ? [{ entry: entry, poster: shown.querySelector(".diary-poster") }] : [];
            }
        };
    };
})();
