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
        // position is where to continue, in seconds. speaker is the AudioContext while sound plays.
        var playing = false, position = 0, sound = false, speaker = null;

        function label() {
            playButton.textContent = playing ? "Pause" : "Play";
            soundButton.textContent = sound ? "Turn sound off" : "Turn sound on";
        }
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
                row.append(box, title.title);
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
            hint.textContent = "This could not be saved.";
        }

        // Resolves to true when the review is ready and shows its card.
        async function open(userId, year, nextCopy) {
            var mine = ++opened;
            function waiting() { if (mine === opened) hint.textContent = "The posters are still loading. This can take up to a minute."; }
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
                if (mine === opened) hint.textContent = "The review could not be loaded.";
                return false;
            }
            canvas.setAttribute("aria-label", "Year in review " + data.year + " of " + data.username + ": " +
                reviewHours(data.seconds) + " hours" + (data.series.length ? ", most watched series " + data.series[0].title : ""));
            if (titles) listTitles(userId, year);
            hint.textContent = "";
            setBusy(false);
            showCard();
            canvas.dataset.ready = "1";
            return true;
        }
        function close() {
            opened++;
            pause();
            if (film) film.close();
            film = null;
            canvas.width = canvas.width;   // clears the last picture
            delete canvas.dataset.ready;
        }

        playButton.addEventListener("click", toggle);
        canvas.addEventListener("click", function () { if (!playButton.disabled) toggle(); });
        soundButton.addEventListener("click", function () {
            sound = !sound;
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
