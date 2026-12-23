/* Year in review of one user: player, video file, image and the choice of titles. */
(function () {
    "use strict";

    var page = document.getElementById("review"), canvas = document.getElementById("review-canvas");
    var titles = document.getElementById("review-titles");   // only there for admins
    var userId = page.dataset.user, year = page.dataset.year;
    var copy = null, data = null, film = null, video = null;
    // position is where to continue, in seconds. speaker is the AudioContext while sound plays.
    var playing = false, position = 0, sound = false, speaker = null;

    function el(name) { return document.getElementById("review-" + name); }

    // ---- Player -------------------------------------------------------------------------

    function pause() {
        playing = false;
        if (film) film.stop();
        if (speaker) { speaker.close(); speaker = null; }
        label();
    }
    // Shows the card at the end; the next play starts from the beginning.
    function showCard() {
        pause();
        position = 0;
        film.draw(film.still);
    }
    async function play() {
        pause();
        playing = true;
        label();
        var from = position, clock;
        if (sound) {
            var mine = speaker = new AudioContext();
            var buffer = await film.audio();
            if (speaker !== mine) return;   // paused in the meantime
            var source = new AudioBufferSourceNode(mine, { buffer: buffer });
            source.connect(mine.destination);
            source.start(0, from);
            var heard = mine.currentTime;
            clock = function () { return mine.currentTime - heard; };
        } else {
            var start = performance.now();
            clock = function () { return (performance.now() - start) / 1000; };
        }
        film.play(function () { return (position = from + clock()); }, function () {
            position = 0;
            pause();
        });
    }
    function toggle() {
        if (playing) pause();
        else play();
    }
    function toggleSound() {
        sound = !sound;
        if (playing || sound) play();
        else label();
    }

    // ---- Files --------------------------------------------------------------------------

    function shareImage() {
        showCard();
        canvas.toBlob(function (blob) {
            reviewFiles.deliver(new File([blob], reviewFiles.name(data, "png"), { type: "image/png" }));
        }, "image/png");
    }

    // The file goes out on a second click: sharing needs a fresh one, and rendering takes too long.
    async function makeVideo() {
        if (video) { reviewFiles.deliver(video.file); return; }
        var outcome = null;
        pause();
        var context = new AudioContext();
        setBusy(true);
        try {
            video = await createReviewVideo(film, canvas, context, data, function (p) { el("video").textContent = "Creating video, " + p + "%"; });
            if (!video) outcome = "This browser cannot create a video";
        } catch (e) {
            console.error("Year in review video:", e);
            outcome = "Video failed. Try again";
        }
        context.close();
        setBusy(false);
        showCard();
        if (outcome) el("video").textContent = outcome;
    }

    // ---- Page ---------------------------------------------------------------------------

    function setBusy(on) {
        page.querySelectorAll("button, select, input").forEach(function (control) { control.disabled = on; });
    }

    function label() {
        var sharing = video && reviewFiles.canShare(video.file);
        el("hint").textContent = video
            ? ["The video file is ready. Empulse does not store it, so share or save it before you close this page.", reviewFiles.problems(video)].join(" ").trim()
            : "This is what the video looks like. Create a video file to send it.";
        el("play").textContent = playing ? "Pause" : "Play";
        el("sound").textContent = sound ? "Turn sound off" : "Turn sound on";
        el("image").textContent = reviewFiles.canShare(new File([""], "a.png", { type: "image/png" })) ? "Share image" : "Save image";
        el("video").textContent = !video ? "Create video file" : sharing ? "Share video" : "Save video";
        // Sharing has no "save to disk" on desktops, so offer that next to it.
        el("save").hidden = !sharing;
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
        pause();
        setBusy(true);
        var r = await fetch("/api/users/" + encodeURIComponent(userId) + "/review/hidden/" + title.play_id, { method: box.checked ? "DELETE" : "PUT" })
            .catch(function () { return { ok: false }; });
        if (r.ok) { await open(); return; }
        box.checked = !box.checked;
        setBusy(false);
        el("hint").textContent = "This could not be saved.";
    }

    async function open() {
        function waiting() { el("hint").textContent = "The posters are still loading. This can take up to a minute."; }
        setBusy(true);
        try {
            data = await loadReviewData(userId, year, waiting);
            if (film) film.close();
            video = null;
            film = createReviewFilm(canvas, data, copy);
            await film.load(waiting);
        } catch (e) {
            console.error(e);
            el("hint").textContent = "The review could not be loaded.";
            el("year").disabled = false;
            return false;
        }
        canvas.setAttribute("aria-label", "Year in review " + data.year + " of " + data.username + ": " +
            reviewHours(data.seconds) + " hours" + (data.series.length ? ", most watched series " + data.series[0].title : ""));
        if (titles) listTitles();
        setBusy(false);
        showCard();
        canvas.dataset.ready = "1";
        return true;
    }

    chooseReviewCopy(el("lang"), function (next) {
        copy = next;
        if (!film) return;
        video = null;
        film.translate(copy);
        showCard();
    });
    el("year").addEventListener("change", function () { location.search = "?year=" + encodeURIComponent(this.value); });
    el("play").addEventListener("click", toggle);
    canvas.addEventListener("click", function () { if (!el("play").disabled) toggle(); });
    el("sound").addEventListener("click", toggleSound);
    el("image").addEventListener("click", shareImage);
    el("video").addEventListener("click", makeVideo);
    el("save").addEventListener("click", function () { reviewFiles.save(video.file); });
    reviewFiles.showBrowserHint();
    label();

    open().then(function (ready) {
        if (ready && !matchMedia("(prefers-reduced-motion: reduce)").matches) play();
    });
})();
