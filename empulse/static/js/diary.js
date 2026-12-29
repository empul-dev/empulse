/* The page of the diary, see web/diary.py. The rules about entries are in db/diary.py, when a title is finished in finished.py. */
(function() {
    var root = document.getElementById("diary"), controls = root.querySelector(".diary-controls"), search = controls.querySelector("input");
    var SEEN_TRIES = 6;  // of 10 seconds each, see SEEN_WAIT_SECONDS in web/diary.py
    var isFiltered = false;  // since the titles were open
    var weeks = root.querySelector(".diary-weeks");
    var place, address, type = "", restTimer;
    var askedPosters = new Set();  // the titles whose posters have been loaded ahead
    var views, titlesPart;  // the parts of each view, and the one of them with the cards
    var seen = null;  // the open title if it has no entries, because only Emby has marked it as played
    var awaited = null;  // the ID of such a title, while the address leads to it and they are not there yet
    var view, openView;  // the chosen one, and the one that is shown until the browser is ready for its flight

    function showBackdrop() {
        var old = root.querySelector(".diary-backdrop"), title = place.title();
        if (old && old.dataset.title === String(place.titleNumber())) return;
        if (old) old.remove();
        var made = title && diaryParts.blurred(diaryParts.poster(title), "diary-backdrop", 14);  // there is none without entries
        if (!made) return;
        made.dataset.title = place.titleNumber();
        root.prepend(made);
    }

    // Of the month (0), or of the one before (-1) or after it (1). The page stands still if the calendar has to wait for them
    function loadPostersOfMonth(step) {
        place.entriesOfMonth(step).forEach(function(entry) {
            var title = place.titles[entry.title];
            if (!askedPosters.has(title)) diaryParts.poster(title);
            askedPosters.add(title);
        });
    }

    function loadPicturesSoon() {
        clearTimeout(restTimer);
        restTimer = setTimeout(function() {
            showBackdrop();
            loadPostersOfMonth(0);
            if (openView === "calendar") loadMonthsBeside();
        }, diaryParts.REST_DELAY);
    }

    function loadMonthsBeside() {
        if (document.documentElement.matches(".is-diary-flight")) {  // which needs the computer for itself
            restTimer = setTimeout(loadMonthsBeside, diaryParts.REST_DELAY);
            return;
        }
        loadPostersOfMonth(-1);
        loadPostersOfMonth(1);
    }

    // Someone who points at it opens it before that
    ["pointerenter", "focus"].forEach(function(event) {
        controls.querySelector('[data-view="calendar"]').addEventListener(event, function() { if (place) loadPostersOfMonth(0); });
    });

    function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }

    function matches(title) {
        return (!type || (title.type === "Movie") === (type === "Movie")) && plain(title.name).includes(plain(search.value.trim()));
    }

    function filter() {
        if (openView !== "titles") isFiltered = true;
        stopWaiting();
        place.filter(matches);
        if (view === "dates") changeView("titles");  // it is about other titles than the open one
    }

    function matchAll() {
        search.value = type = "";
        diaryParts.choose(controls.querySelector('[data-type=""]'));
        place.filter(matches);
    }

    search.addEventListener("input", filter);
    controls.addEventListener("click", function(e) {
        var chosen = e.target.closest(".filter-btn");
        if (!chosen) return;
        if (chosen.dataset.view) return changeView(chosen.dataset.view);
        if (chosen.dataset.type === type) return;
        type = chosen.dataset.type;
        diaryParts.choose(chosen);
        filter();
    });

    function here() {
        return awaited ? { view: "dates", entry: place.entry, seen: { id: awaited } } : { view: view, entry: place.entry, seen: seen };
    }

    // The list stays, which has been shown in the meantime
    function stopWaiting() {
        if (!awaited) return;
        awaited = null;
        address.replaceSoon(here());
    }
    // What they do there is not interrupted
    ["pointerdown", "wheel", "keydown"].forEach(function(event) { root.addEventListener(event, stopWaiting, { passive: true }); });

    // change() opens another view at an entry. The poster of a title without entries flies between its card and its stage only
    function fly(change, entry, seenBefore) {
        var flying = seenBefore || seen, title = flying ? place.titles.indexOf(flying) : entry.title;
        flyDiaryPosters(function() { change(title); }, function(entry) {
            if (flying && openView !== "titles" && openView !== "dates") return [];
            return views[openView].flatMap(function(part) { return part.posters(entry, title); });
        }, entry);
    }

    // Opens the chosen view at an entry, and the list at a title. isBack if the browser history leads there
    function showView(entry, title, isBack) {
        var isOther = view !== openView, focused = document.activeElement.closest(".diary-stage, .diary-calendar, .diary-titles, .diary-title");
        if (isOther) Object.keys(views).forEach(function(name) {
            if (name !== view) views[name].forEach(function(part) { part.close(); });
        });
        place.goTo(entry, view === "dates" ? (seen ? place.titles.indexOf(seen) : entry.title) : null);
        if (!isOther) return;
        openView = view;
        views[view].forEach(function(part) { part.open(isBack ? "back" : isFiltered ? "filtered" : "", title); });
        if (view === "titles" || view === "dates") isFiltered = false;
        diaryParts.choose(controls.querySelector('[data-view="' + (view === "dates" ? "titles" : view) + '"]'));
        if (focused) views[view][0].focus();
    }

    // seenTitle is the one to open if it has no entries
    function changeView(name, seenTitle) {
        if (name === view) return;
        stopWaiting();
        var before = here();
        view = name;
        seen = seenTitle || null;
        address.step(before, here());
        fly(function(title) { showView(place.entry, title); }, place.entry, before.seen);
    }

    // At the entry it is at, or the last one of the title
    function openTitle(number) {
        if (place.titles[number].isSeen) return changeView("dates", place.titles[number]);
        var entry = place.entry.title === number ? place.entry : place.entriesOf(number).at(-1);
        place.moveTo(place.entries.indexOf(entry), "jump");
        changeView("dates");
    }

    function readAddress() {
        var id = address.seenId();
        view = address.view();
        seen = view === "dates" && id && place.titles.find(function(title) { return title.isSeen && title.id === id; }) || null;
        awaited = view === "dates" && !seen && id || null;
        if (awaited) view = "titles";
    }

    // What the address leads to
    function showAsked(entry, title) {
        showView(entry, title, true);
        if (view === "dates" && !matches(place.title())) matchAll();  // once the list is closed, which has other cards then
    }

    function followHistory(e) {
        var entry = address.entry(), seenBefore = seen;
        function change(title) {
            showAsked(entry, title);
            if (place.entry !== entry) address.replaceSoon(here());  // the filter leaves it out
        }
        readAddress();
        // Safari has already animated a swipe
        if (view === openView || e.hasUAVisualTransition) change(seenBefore ? place.titles.indexOf(seenBefore) : entry.title);
        else fly(change, entry, seenBefore);
    }

    // Loaded after the diary, which does not wait for Emby. Calls add(titles, isLast) again while a server is late, about a minute long
    function loadSeen(add, tries, known) {
        return fetch(diaryUrl + "/seen").then(function(answer) { return answer.ok ? answer.json() : { titles: [] }; }).catch(function() {
            return { titles: [] };
        }).then(function(answer) {
            var isLast = !answer.is_late || tries === 1;
            // Not by the ID: with the answer of another server, that can be the one the title has there
            var added = answer.titles.filter(function(title) { return !known.has(nameOf(title)); });
            added.forEach(function(title) { known.add(nameOf(title)); });
            add(added, isLast);
            if (!isLast) loadSeen(add, tries - 1, known);
        });
    }

    function nameOf(title) { return JSON.stringify([title.type, title.name, title.year]); }

    function addSeen(titles, isLast) {
        place.addSeen(titles, matches);
        titlesPart.showAdded();
        if (!awaited) return;
        seen = titles.find(function(title) { return title.id === awaited; }) || null;
        if (!seen) return isLast && stopWaiting();  // it is gone, or in the diary by now
        awaited = null;
        view = "dates";
        fly(function(title) { showAsked(place.entry, title); }, place.entry, null);
    }

    // The bar leads to a time, which the titles do not show
    function openCalendarFromTitles() { if (openView === "titles" && place.position !== null) changeView("calendar"); }
    weeks.addEventListener("click", openCalendarFromTitles);
    weeks.addEventListener("keydown", function(e) { if (e.key === "Enter") openCalendarFromTitles(); });

    document.addEventListener("keydown", function(e) {
        var step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
        if (!step || !place || diaryParts.hasModifier(e) || e.target.closest("input, textarea, select")) return;
        var isInList = openView === "titles" && e.target !== weeks;
        if (!isInList && place.position === null) return;
        e.preventDefault();
        if (isInList) titlesPart.step(step); else place.moveTo(place.position + step, "glide");
    });

    function say(text) { root.querySelector(".diary-stage").append(diaryParts.emptyState(text)); }

    function open(answer) {
        address = createDiaryAddress(answer.titles, answer.entries);
        place = createDiaryPlace(answer.titles, answer.entries, address.entry());
        root.classList.add("is-open");
        var light = createDiaryWeeks(root, place).light;
        titlesPart = createDiaryTitles(root, place, light, openTitle);
        views = {
            timeline: [createDiaryStage(root, place, function() { changeView("calendar"); }, openTitle), createDiaryStrip(root, place)],
            calendar: [createDiaryCalendar(root, place, function() { changeView("timeline"); })],
            titles: [titlesPart],
            dates: [createDiaryDates(root, place, light, function() { changeView("titles"); }, function() { changeView("timeline"); })]
        };
        place.onMove(function(how, isOtherEntry) {
            if (isOtherEntry) address.replaceSoon(here());
            loadPicturesSoon();
        });
        address.onStep(followHistory);
        readAddress();
        showView(place.entry, place.entry.title);
        loadPicturesSoon();
    }

    var diaryUrl = "/api/users/" + encodeURIComponent(root.dataset.user) + "/diary";
    fetch(diaryUrl).then(function(answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
    }).then(function(answer) {
        if (answer.entries.length) {
            open(answer);
            loadSeen(addSeen, SEEN_TRIES, new Set());
            return;
        }
        say(diaryParts.NOTHING_WATCHED);
        loadSeen(function(titles, isLast) {
            if (!place && !titles.length) return;
            if (!place) open(answer);
            addSeen(titles, isLast);
        }, SEEN_TRIES, new Set());
    }).catch(function(error) {
        say(t("The diary could not be loaded."));
        console.error("Diary:", error);
    });
})();
