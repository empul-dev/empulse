/* The page of the diary, see web/diary.py. The rules about what counts are in db/diary.py. */
(function() {
    var root = document.getElementById("diary"), controls = root.querySelector(".diary-controls"), search = controls.querySelector("input");
    var place, address, type = "", restTimer;
    var views, view;  // the parts of each view, and the name of the open one

    function showBackdrop() {
        var old = root.querySelector(".diary-backdrop"), title = place.title();
        if (old && old.dataset.title === String(place.entry.title)) return;
        if (old) old.remove();
        if (!title.id || title.hasNoPoster) return;
        var made = diaryParts.image(title, 150);
        made.className = "diary-backdrop";
        made.dataset.title = place.entry.title;
        made.addEventListener("error", function() { made.remove(); });
        root.prepend(made);
    }

    function showBackdropSoon() {
        clearTimeout(restTimer);
        if (place.position !== null) restTimer = setTimeout(showBackdrop, 120);
    }

    function plain(text) { return text.normalize("NFD").replace(/\p{M}/gu, "").toLowerCase(); }

    function filter() {
        var words = plain(search.value.trim());
        place.filter(function(title) { return (!type || (title.type === "Movie") === (type === "Movie")) && plain(title.name).includes(words); });
    }

    function choose(button) {
        button.parentElement.querySelectorAll(".filter-btn").forEach(function(other) {
            other.classList.toggle("active", other === button);
            other.setAttribute("aria-pressed", String(other === button));
        });
    }

    search.addEventListener("input", filter);
    controls.addEventListener("click", function(e) {
        var chosen = e.target.closest(".filter-btn");
        if (!chosen) return;
        if (chosen.dataset.view) return changeView(chosen.dataset.view);
        type = chosen.dataset.type;
        choose(chosen);
        filter();
    });

    function posters() { return views[view].flatMap(function(part) { return part.posters(); }); }

    function open(name) {
        view = name;
        choose(controls.querySelector('[data-view="' + name + '"]'));
        Object.keys(views).forEach(function(other) {
            if (other !== name) views[other].forEach(function(part) { part.close(); });
        });
        views[name].forEach(function(part) { part.open(); });
    }

    function changeView(name) {
        if (name === view) return;
        address.step(view, name, place.entry);
        var hadFocus = root.contains(document.activeElement) && !controls.contains(document.activeElement);
        flyDiaryPosters(function() {
            open(name);
            if (hadFocus) views[name][0].focus();
        }, posters, place.entry);
    }

    function followHistory(e) {
        var name = address.view(), entry = address.entry();
        function change() {
            if (name !== view) open(name);
            place.goTo(entry);
        }
        // Safari has already animated a swipe
        if (name === view || e.hasUAVisualTransition) change(); else flyDiaryPosters(change, posters, entry);
    }

    document.addEventListener("keydown", function(e) {
        var step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
        if (!step || !place || place.position === null || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest("input, textarea, select")) return;
        e.preventDefault();
        place.moveTo(place.position + step, "glide");
    });

    function say(text) { root.querySelector(".diary-stage").append(diaryParts.element("p", "empty-state", text)); }

    fetch("/api/users/" + encodeURIComponent(root.dataset.user) + "/diary").then(function(answer) {
        if (!answer.ok) throw new Error(answer.status);
        return answer.json();
    }).then(function(answer) {
        if (!answer.entries.length) return say("Nothing watched yet.");
        address = createDiaryAddress(answer.entries);
        place = createDiaryPlace(answer.titles, answer.entries, address.entry());
        root.classList.add("is-open");
        views = {
            timeline: [createDiaryStage(root, place, function() { changeView("calendar"); }), createDiaryStrip(root, place)],
            calendar: [createDiaryCalendar(root, place, function() { changeView("timeline"); })]
        };
        createDiaryWeeks(root, place);
        place.onMove(function(how, isOtherEntry) {
            if (isOtherEntry) address.replaceSoon(view, place.entry);
            showBackdropSoon();
        });
        address.onStep(followHistory);
        open(address.view());
        showBackdropSoon();
    }).catch(function(error) {
        say("The diary could not be loaded.");
        console.error("Diary:", error);
    });
})();
