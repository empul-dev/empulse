/* Years in review: creates the videos of the selected users one after another. */
(function () {
    "use strict";

    var page = document.getElementById("reviews"), canvas = document.createElement("canvas");   // drawn on, but not shown
    var everyone = document.getElementById("review-everyone"), start = document.getElementById("review-start");
    var copy = null, running = false;
    canvas.width = 1080;
    canvas.height = 1920;
    var rows = Array.from(page.querySelectorAll("tr[data-user]")).map(function (element) {
        var row = {
            element: element, user: element.dataset.user, box: element.querySelector("input"),
            state: element.querySelector(".review-state"), share: element.querySelector(".review-share"), save: element.querySelector(".review-save"),
            video: null, sent: false, note: null   // note(copy) is the text of the state
        };
        row.box.addEventListener("change", refresh);
        row.share.addEventListener("click", function () { row.sent = true; reviewFiles.deliver(row.video.file); });
        row.save.addEventListener("click", function () { row.sent = true; reviewFiles.save(row.video.file); });
        return row;
    });

    function refresh() {
        var chosen = rows.filter(function (row) { return row.box.checked; }).length;
        start.disabled = running || !chosen;
        everyone.checked = chosen === rows.length;
        everyone.indeterminate = chosen > 0 && chosen < rows.length;
        rows.forEach(function (row) {
            row.state.textContent = row.note ? row.note(copy) : running && row.box.checked ? copy.queued : "";
            row.share.hidden = !row.video || !reviewFiles.canShare(row.video.file);
            row.save.hidden = !row.video;
        });
    }

    async function make(row, context) {
        var film = null;
        function note(text) { row.note = text; refresh(); }
        function waiting() { note(function (c) { return c.waiting; }); }
        row.video = null;
        row.sent = false;
        row.box.disabled = true;
        note(function (c) { return c.recording(0); });
        row.element.scrollIntoView({ block: "nearest" });
        try {
            var data = await loadReviewData(row.user, page.dataset.year, waiting);
            film = createReviewFilm(canvas, data, copy);
            await film.load(waiting);
            row.video = await createReviewVideo(film, canvas, context, data, function (p) { note(function (c) { return c.recording(p); }); });
            row.note = row.video
                ? function (c) { return [c.done, reviewFiles.problems(row.video, c)].filter(Boolean).join(". "); }
                : function (c) { return c.noVideo; };
        } catch (e) {
            console.error("Year in review video:", e);
            row.note = function (c) { return c.failedShort; };
        }
        if (film) film.close();
        row.box.disabled = false;
        row.box.checked = false;
        refresh();
    }

    // Users can still be added or taken out while it runs.
    async function makeAll() {
        var context = new AudioContext(), row;
        running = true;
        setMenus(true);
        rows.forEach(function (r) { if (r.box.checked) r.note = null; });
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

    chooseReviewCopy(document.getElementById("review-lang"), function (next) {
        copy = next;
        page.querySelectorAll("[data-copy]").forEach(function (element) { element.textContent = copy[element.dataset.copy]; });
        everyone.setAttribute("aria-label", copy.everyone);
        reviewFiles.browserHint(document.getElementById("review-browser"), copy);
        page.querySelectorAll("[data-seconds]").forEach(function (cell) {
            cell.textContent = copy.num(reviewHours(Number(cell.dataset.seconds)), 1) + " h";
        });
        refresh();
    });
    document.getElementById("review-year").addEventListener("change", function () { location.search = "?year=" + encodeURIComponent(this.value); });
    everyone.addEventListener("change", function () {
        rows.forEach(function (row) { if (!row.box.disabled) row.box.checked = everyone.checked; });
        refresh();
    });
    start.addEventListener("click", makeAll);
    // The videos only exist in this page.
    window.addEventListener("beforeunload", function (e) {
        if (running || rows.some(function (row) { return row.video && !row.sent; })) e.preventDefault();
    });
})();
