/* The page of the diary, see web/diary.py. The rules about what counts are in db/diary.py. */
(function() {
    var root = document.getElementById("diary"), controls = root.querySelector(".diary-controls"), search = controls.querySelector("input");
    var place, type = "", restTimer;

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
        type = chosen.dataset.type;
        choose(chosen);
        filter();
    });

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
        place = createDiaryPlace(answer.titles, answer.entries, diaryAddress.read(answer.entries));
        root.classList.add("is-open");
        createDiaryStage(root, place);
        createDiaryStrip(root, place);
        createDiaryWeeks(root, place);
        diaryAddress.follow(place);
        place.onMove(showBackdropSoon);
        showBackdropSoon();
    }).catch(function(error) {
        say("The diary could not be loaded.");
        console.error("Diary:", error);
    });
})();
