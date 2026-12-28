/* The page of the diary, see web/diary.py. The rules about entries and what is finished are in db/diary.py. */
(function() {
    var root = document.getElementById("diary"), controls = root.querySelector(".diary-controls"), search = controls.querySelector("input");
    var isFiltered = false;  // since the titles were open
    var weeks = root.querySelector(".diary-weeks");
    var place, address, type = "", restTimer;
    var views, titlesPart;  // the parts of each view, and the one of them with the cards
    var view, openView;  // the chosen one, and the one that is shown until the browser is ready for its flight

    function showBackdrop() {
        var old = root.querySelector(".diary-backdrop"), title = place.title();
        if (old && old.dataset.title === String(place.entry.title)) return;
        if (old) old.remove();
        var made = diaryParts.blurredPoster(title, "diary-backdrop");
        if (!made) return;
        made.dataset.title = place.entry.title;
        root.prepend(made);
    }

    function showBackdropSoon() {
        clearTimeout(restTimer);
        if (place.position !== null) restTimer = setTimeout(showBackdrop, diaryParts.REST_DELAY);
    }

    function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }

    function matches(title) {
        return (!type || (title.type === "Movie") === (type === "Movie")) && plain(title.name).includes(plain(search.value.trim()));
    }

    function filter() {
        if (openView !== "titles") isFiltered = true;
        place.filter(matches);
        if (view === "title") changeView("titles");  // it is about other titles than the open one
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

    function posters(entry) { return views[openView].flatMap(function(part) { return part.posters(entry); }); }

    // Opens the chosen view at an entry. isBack if the browser history leads there
    function showView(entry, isBack) {
        var isOther = view !== openView, focused = document.activeElement.closest(".diary-stage, .diary-calendar, .diary-titles, .diary-title");
        if (isOther) Object.keys(views).forEach(function(name) {
            if (name !== view) views[name].forEach(function(part) { part.close(); });
        });
        place.goTo(entry, view === "title" ? entry.title : null);
        if (!isOther) return;
        openView = view;
        views[view].forEach(function(part) { part.open(isBack ? "back" : isFiltered ? "filtered" : ""); });
        if (view === "titles" || view === "title") isFiltered = false;
        diaryParts.choose(controls.querySelector('[data-view="' + (view === "title" ? "titles" : view) + '"]'));
        if (focused) views[view][0].focus();
    }

    function changeView(name) {
        if (name === view) return;
        address.step(view, name, place.entry);
        view = name;
        flyDiaryPosters(function() { showView(place.entry); }, posters, place.entry);
    }

    // At the entry it is at, or the last one of the title
    function openTitle(number) {
        var entry = place.entry.title === number ? place.entry : place.entriesOf(number).at(-1);
        place.moveTo(place.entries.indexOf(entry), "jump");
        changeView("title");
    }

    function followHistory(e) {
        var entry = address.entry();
        function change() {
            showView(entry, true);
            if (view === "title" && !matches(place.title())) matchAll();  // once the list is closed, which has other cards then
            if (place.entry !== entry) address.replaceSoon(view, place.entry);  // the filter leaves it out
        }
        view = address.view();
        // Safari has already animated a swipe
        if (view === openView || e.hasUAVisualTransition) change(); else flyDiaryPosters(change, posters, entry);
    }

    // The bar leads to a time, which the titles do not show
    function openCalendarFromTitles() { if (openView === "titles" && place.position !== null) changeView("calendar"); }
    weeks.addEventListener("click", openCalendarFromTitles);
    weeks.addEventListener("keydown", function(e) { if (e.key === "Enter") openCalendarFromTitles(); });

    document.addEventListener("keydown", function(e) {
        var step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
        if (!step || !place || place.position === null || diaryParts.hasModifier(e) || e.target.closest("input, textarea, select")) return;
        e.preventDefault();
        if (openView === "titles" && e.target !== weeks) titlesPart.step(step); else place.moveTo(place.position + step, "glide");
    });

    function say(text) { root.querySelector(".diary-stage").append(diaryParts.emptyState(text)); }

    fetch("/api/users/" + encodeURIComponent(root.dataset.user) + "/diary").then(function(answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
    }).then(function(answer) {
        if (!answer.entries.length) return say("Nothing watched yet.");
        address = createDiaryAddress(answer.titles, answer.entries);
        place = createDiaryPlace(answer.titles, answer.entries, address.entry());
        root.classList.add("is-open");
        var light = createDiaryWeeks(root, place).light;
        titlesPart = createDiaryTitles(root, place, light, openTitle);
        views = {
            timeline: [createDiaryStage(root, place, function() { changeView("calendar"); }, openTitle), createDiaryStrip(root, place)],
            calendar: [createDiaryCalendar(root, place, function() { changeView("timeline"); })],
            titles: [titlesPart],
            title: [createDiaryTitle(root, place, light, function() { changeView("titles"); }, function() { changeView("timeline"); })]
        };
        place.onMove(function(how, isOtherEntry) {
            if (isOtherEntry) address.replaceSoon(view, place.entry);
            showBackdropSoon();
        });
        address.onStep(followHistory);
        view = address.view();
        showView(place.entry);
        showBackdropSoon();
    }).catch(function(error) {
        say("The diary could not be loaded.");
        console.error("Diary:", error);
    });
})();
