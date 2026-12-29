/* Year in review: plays a review on the page, with pause, sound and the choice of titles.
   The markup is a canvas plus partials/review_controls.html and partials/review_titles.html. */
(function () {
    "use strict";

    // root holds the controls to lock while a review loads. titlesChanged(userId) is called after
    // an admin has hidden a title or brought one back.
    window.createReviewPlayer = function (root, titlesChanged) {
        var canvas = document.getElementById("review-canvas"), hint = document.getElementById("review-hint");
        var playButton = document.getElementById("review-play"), soundButton = document.getElementById("review-sound");
        var titles = document.getElementById("review-titles");   // only there for admins
        var film = null, data = null, copy = null, opened = 0;
        // position is where to continue, in seconds; turn changes with every play and pause.
        var playing = false, position = 0, sound = false, turn = 0;
        // Made in the click that turns the sound on and then kept: Safari blocks one made later.
        var speaker = null, source = null;

        function label() {
            playButton.textContent = playing ? t("Pause") : t("Play");
            soundButton.textContent = sound ? t("Turn sound off") : t("Turn sound on");
        }
        function pause() {
            turn++;
            playing = false;
            if (film) film.stop();
            if (source) { source.stop(); source = null; speaker.suspend(); }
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
            var mine = turn, from = position, since = performance.now();
            var clock = function () { return from + (performance.now() - since) / 1000; };
            film.play(function () { return (position = clock()); }, function () {
                position = 0;
                pause();
            });
            if (!sound) return;
            // Rendering the music can take seconds. The picture goes on and the music joins in.
            soundButton.textContent = t("Loading sound");
            var buffer = await film.audio();
            if (mine === turn) await speaker.resume();
            if (mine !== turn) return;   // paused or closed in the meantime
            source = new AudioBufferSourceNode(speaker, { buffer: buffer });
            source.connect(speaker.destination);
            var joined = position, heard = speaker.currentTime;
            source.start(0, joined);
            clock = function () { return joined + speaker.currentTime - heard; };
            label();
        }
        function toggle() {
            if (playing) pause();
            else play();
        }

        function setBusy(on) {
            root.querySelectorAll("button:not(.review-close), select, input").forEach(function (control) { control.disabled = on; });
        }

        // Every title in the video, then the hidden ones.
        function listTitles(userId, year) {
            var seen = {}, list = document.getElementById("review-titles-list");
            list.textContent = "";
            function add(title, checked) {
                if (seen[title.play_id]) return;
                seen[title.play_id] = true;
                var row = document.createElement("label"), box = document.createElement("input");
                box.type = "checkbox";
                box.checked = checked;
                box.addEventListener("change", function () { nameTitle(userId, year, title, box); });
                row.append(box, title.title || t("Unknown"));
                list.append(row);
            }
            film.titles.forEach(function (title) { add(title, true); });
            data.hidden.forEach(function (title) { add(title, false); });
            titles.hidden = !list.children.length;
        }
        async function nameTitle(userId, year, title, box) {
            var mine = opened;
            pause();
            setBusy(true);
            var r = await fetch("/api/users/" + encodeURIComponent(userId) + "/review/hidden/" + title.play_id, { method: box.checked ? "DELETE" : "PUT" })
                .catch(function () { return { ok: false }; });
            if (r.ok) titlesChanged(userId);
            if (mine !== opened) return;   // closed in the meantime
            if (r.ok) { await open(userId, year, copy); return; }
            box.checked = !box.checked;
            setBusy(false);
            hint.textContent = t("This could not be saved.");
        }

        // Resolves to true when the review is ready and shows its card.
        async function open(userId, year, nextCopy) {
            var mine = ++opened;
            function waiting() { if (mine === opened) hint.textContent = t("The posters are still loading. This can take up to a minute."); }
            copy = nextCopy;
            setBusy(true);
            try {
                var nextData = await loadReviewData(userId, year, waiting);
                if (mine !== opened) return false;
                if (film) film.close();
                data = nextData;
                film = createReviewFilm(canvas, data, copy);
                await film.load(waiting);
                if (mine !== opened) return false;
            } catch (e) {
                console.error(e);
                if (mine === opened) hint.textContent = t("The review could not be loaded. Reload the page to try again.");
                return false;
            }
            canvas.setAttribute("aria-label", t("Year in review %(year)s of %(name)s", { year: data.year, name: data.username || t("Unknown") }) + ": " +
                tn("%(num)s hour", "%(num)s hours", reviewHours(data.seconds)) +
                (data.series.length ? ", " + t("most watched series %(name)s", { name: data.series[0].title }) : ""));
            if (titles) listTitles(userId, year);
            hint.textContent = "";
            setBusy(false);
            showCard();
            return true;
        }
        function close() {
            opened++;
            pause();
            if (film) film.close();
            film = null;
            canvas.width = canvas.width;   // clears the last picture
            hint.textContent = "";
            if (titles) titles.hidden = true;
        }

        playButton.addEventListener("click", toggle);
        canvas.addEventListener("click", function () { if (!playButton.disabled) toggle(); });
        soundButton.addEventListener("click", function () {
            sound = !sound;
            speaker = speaker || new AudioContext();
            if (playing || sound) play();
            else label();
        });
        label();

        return {
            canvas: canvas, open: open, close: close, pause: pause, showCard: showCard, setBusy: setBusy,
            translate: function (nextCopy) {
                copy = nextCopy;
                film.translate(copy);
                showCard();
            },
            // Starts by itself, unless the user prefers less motion.
            autoplay: function () { if (!matchMedia("(prefers-reduced-motion: reduce)").matches) play(); },
            film: function () { return film; },
            data: function () { return data; }
        };
    };
})();
