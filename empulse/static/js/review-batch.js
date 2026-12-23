/* Years in review: plays the review of any user in a dialog and creates the videos of the
   selected users one after another. */
(function () {
    "use strict";

    var page = document.getElementById("reviews"), canvas = document.createElement("canvas");   // drawn on, but not shown
    var everyone = document.getElementById("review-everyone"), start = document.getElementById("review-start");
    var dialog = document.getElementById("review-dialog");
    var copy = null, running = false;
    canvas.width = 1080;
    canvas.height = 1920;
    var rows = Array.from(page.querySelectorAll("tr[data-user]")).map(function (element) {
        var row = {
            element: element, user: element.dataset.user, box: element.querySelector("input"),
            state: element.querySelector(".review-state"), share: element.querySelector(".review-share"), save: element.querySelector(".review-save"),
            video: null, sent: false, note: "",
            outdated: false   // its titles changed while the video was being created
        };
        row.box.addEventListener("change", refresh);
        row.share.addEventListener("click", async function () {
            var video = row.video, sent = await reviewFiles.deliver(video.file);
            if (sent && row.video === video) row.sent = true;
        });
        element.querySelector(".review-watch").addEventListener("click", function () { watch(row); });
        row.save.addEventListener("click", function () { row.sent = true; reviewFiles.save(row.video.file); });
        return row;
    });

    function refresh() {
        var chosen = rows.filter(function (row) { return row.box.checked; }).length;
        start.disabled = running || !chosen;
        everyone.checked = chosen === rows.length;
        everyone.indeterminate = chosen > 0 && chosen < rows.length;
        rows.forEach(function (row) {
            row.state.textContent = running && row.box.checked && !row.box.disabled ? "Waiting" : row.note;
            row.share.hidden = !row.video || !reviewFiles.canShare(row.video.file);
            row.save.hidden = !row.video;
        });
    }

    async function make(row, context) {
        var film = null;
        function note(text) { row.note = text; refresh(); }
        function waiting() { note("Posters are loading. This can take up to a minute."); }
        row.video = null;
        row.sent = row.outdated = false;
        row.box.disabled = true;
        note("Creating video, 0%");
        row.element.scrollIntoView({ block: "nearest" });
        try {
            var data = await loadReviewData(row.user, page.dataset.year, waiting);
            film = createReviewFilm(canvas, data, copy);
            await film.load(waiting);
            row.video = await createReviewVideo(film, canvas, context, data, function (p) { note("Creating video, " + p + "%"); });
            row.note = row.video
                ? ["Ready.", reviewFiles.problems(row.video)].filter(Boolean).join(" ")
                : "This browser cannot create a video.";
        } catch (e) {
            console.error("Year in review video:", e);
            row.note = "Failed. Select this user to try again.";
        }
        if (film) film.close();
        row.box.disabled = false;
        if (row.outdated) discard(row);
        else row.box.checked = false;
        refresh();
    }

    // A video shows the titles it was made with. After a change it is created again.
    function discard(row) {
        row.video = null;
        row.note = "Outdated, because you changed its titles.";
        row.box.checked = true;
    }

    var player = createReviewPlayer(dialog, function (userId) {
        var row = rows.find(function (r) { return r.user === userId; });
        if (row.box.disabled) row.outdated = true;
        else if (row.video) discard(row);
        refresh();
    });
    async function watch(row) {
        document.getElementById("review-name").textContent = row.element.querySelector(".review-user").textContent;
        dialog.showModal();
        dialog.scrollTop = 0;   // it keeps the position of the last review
        if (await player.open(row.user, page.dataset.year, copy)) player.autoplay();
    }

    // Users can still be added or taken out while it runs.
    async function makeAll() {
        var context = new AudioContext(), row;
        running = true;
        setMenus(true);
        refresh();
        while ((row = rows.find(function (r) { return r.box.checked; }))) await make(row, context);
        context.close();
        running = false;
        setMenus(false);
        refresh();
    }
    function setMenus(on) {
        page.querySelectorAll("select").forEach(function (menu) { menu.disabled = on; });
    }

    chooseReviewCopy(document.getElementById("review-lang"), function (next) { copy = next; });
    reviewFiles.showBrowserHints();
    refresh();
    document.getElementById("review-year").addEventListener("change", function () { location.search = "?year=" + encodeURIComponent(this.value); });
    everyone.addEventListener("change", function () {
        rows.forEach(function (row) { if (!row.box.disabled) row.box.checked = everyone.checked; });
        refresh();
    });
    start.addEventListener("click", makeAll);
    dialog.addEventListener("close", player.close);
    dialog.addEventListener("click", function (e) {
        if (e.target === dialog || e.target.closest(".review-close")) dialog.close();
    });
    // The videos only exist in this page.
    window.addEventListener("beforeunload", function (e) {
        if (running || rows.some(function (row) { return row.video && !row.sent; })) e.preventDefault();
    });
})();
