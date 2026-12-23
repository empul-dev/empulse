/* Year in review of one user: preview, video, image and the choice of titles. */
(function () {
    "use strict";

    var page = document.getElementById("review"), canvas = document.getElementById("review-canvas");
    var titles = document.getElementById("review-titles");   // only there for admins
    var userId = page.dataset.user, year = page.dataset.year;
    var copy = null, data = null, film = null, video = null, player = null;

    function el(name) { return document.getElementById("review-" + name); }

    function stop() {
        if (film) film.stop();
        if (player) { player.close(); player = null; }
    }
    function playSilent() {
        var start = performance.now();
        film.play(function () { return (performance.now() - start) / 1000; });
    }
    async function playWithSound() {
        stop();
        var mine = player = new AudioContext();
        var buffer = await film.audio();
        if (player !== mine) return;
        var source = new AudioBufferSourceNode(mine, { buffer: buffer });
        source.connect(mine.destination);
        source.start();
        var start = mine.currentTime;
        film.play(function () { return mine.currentTime - start; }, stop);
    }

    function shareImage() {
        stop();
        film.draw(film.still);
        canvas.toBlob(function (blob) {
            reviewFiles.deliver(new File([blob], reviewFiles.name(data, "png"), { type: "image/png" }));
        }, "image/png");
    }

    // The file goes out on a second click: sharing needs a fresh one, and rendering takes too long.
    async function makeVideo() {
        if (video) { reviewFiles.deliver(video.file); return; }
        var outcome = null;
        stop();
        var context = player = new AudioContext();
        setBusy(true);
        try {
            video = await createReviewVideo(film, canvas, context, data, function (p) { el("video").textContent = copy.recording(p); });
            if (!video) outcome = copy.noVideo;
        } catch (e) {
            console.error("Year in review video:", e);
            outcome = copy.failed;
        }
        stop();
        setBusy(false);
        film.draw(film.still);
        label();
        if (outcome) el("video").textContent = outcome;
    }

    function setBusy(on) {
        page.querySelectorAll("button, select, input").forEach(function (control) { control.disabled = on; });
    }

    function label() {
        el("heading").textContent = copy.heading;
        el("hint").textContent = video ? [copy.ready, reviewFiles.problems(video, copy)].filter(Boolean).join(" ") : copy.hint;
        reviewFiles.browserHint(el("browser"), copy);
        el("image").textContent = reviewFiles.canShare(new File([""], "a.png", { type: "image/png" })) ? copy.share : copy.save;
        el("replay").textContent = copy.replay;
        el("video").textContent = !video ? copy.make : reviewFiles.canShare(video.file) ? copy.shareVideo : copy.saveVideo;
        // Sharing has no "save to disk" on desktops, so offer that next to it.
        el("save").textContent = copy.saveVideo;
        el("save").hidden = !video || !reviewFiles.canShare(video.file);
        if (titles) {
            el("titles-summary").textContent = copy.titles;
            el("titles-hint").textContent = copy.titlesHint;
        }
        if (data) {
            canvas.setAttribute("aria-label", data.username + ", " + copy.your + " " + data.year + ": " +
                copy.num(reviewHours(data.seconds), 1) + " " + copy.hours + (data.series.length ? ", " + data.series[0].title : ""));
        }
    }

    // Every title the video names or shows, then the hidden ones.
    function listTitles() {
        var shown = data.series.concat(data.record || [], data.movie_wall), seen = {}, list = el("titles-list");
        list.textContent = "";
        function add(title, checked) {
            if (seen[title.play_id]) return;
            seen[title.play_id] = true;
            var row = document.createElement("label"), box = document.createElement("input");
            box.type = "checkbox";
            box.checked = checked;
            box.addEventListener("change", function () { nameTitle(title, box); });
            row.append(box, title.title);
            list.append(row);
        }
        shown.forEach(function (title) { add(title, true); });
        data.hidden.forEach(function (title) { add(title, false); });
        titles.hidden = !list.children.length;
    }
    async function nameTitle(title, box) {
        stop();
        setBusy(true);
        var r = await fetch("/api/users/" + encodeURIComponent(userId) + "/review/hidden/" + title.play_id, { method: box.checked ? "DELETE" : "PUT" })
            .catch(function () { return { ok: false }; });
        if (r.ok) { await open(); return; }
        box.checked = !box.checked;
        setBusy(false);
        el("hint").textContent = copy.notSaved;
    }

    async function open() {
        function waiting() { el("hint").textContent = copy.waiting; }
        setBusy(true);
        try {
            data = await loadReviewData(userId, year, waiting);
            if (film) film.close();
            video = null;
            film = createReviewFilm(canvas, data, copy);
            await film.load(waiting);
        } catch (e) {
            console.error(e);
            el("hint").textContent = copy.notLoaded;
            el("year").disabled = false;
            return false;
        }
        if (titles) listTitles();
        setBusy(false);
        label();
        film.draw(film.still);
        canvas.dataset.ready = "1";
        return true;
    }

    chooseReviewCopy(el("lang"), function (next) {
        copy = next;
        video = null;
        stop();
        label();
        if (!film) return;
        film.translate(copy);
        film.draw(film.still);
    });
    el("year").addEventListener("change", function () { location.search = "?year=" + encodeURIComponent(this.value); });
    el("image").addEventListener("click", shareImage);
    el("video").addEventListener("click", makeVideo);
    el("save").addEventListener("click", function () { reviewFiles.save(video.file); });
    el("replay").addEventListener("click", playWithSound);

    open().then(function (ready) {
        if (ready && !matchMedia("(prefers-reduced-motion: reduce)").matches) playSilent();
    });
})();
