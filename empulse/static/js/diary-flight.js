/* The diary: posters that fly from one view to the other. */
(function() {
    var MOST_WAIT = 80;  // milliseconds for posters that are not loaded, while the page stands still
    var MANY_FRAMES = 45;  // a second, which look smooth on every screen
    var SHORTEST_COUNT = 200;  // milliseconds. A flight that was interrupted earlier says nothing about the computer
    // What this computer can do: all posters fly, only that of the entry, or none. Kept for the tab, because it can be busy just now
    var ALL = 0, ONE = 1, NONE = 2, EFFORT_KEY = "empulse-diary-flight";
    var effort = readEffort(), wasSlow = false;
    var latest, named = [];  // the posters with a name for the flight

    function readEffort() {
        try { return Math.min(NONE, +sessionStorage.getItem(EFFORT_KEY) || ALL); } catch (e) { return ALL; }
    }

    // Gives stop(), which returns the frames per second until then, or null after too short a time
    function countFrames() {
        var start = performance.now(), count = 0, request = requestAnimationFrame(function next() {
            count++;
            request = requestAnimationFrame(next);
        });
        return function stop() {
            var time = performance.now() - start;
            cancelAnimationFrame(request);
            return time < SHORTEST_COUNT ? null : count / time * 1000;
        };
    }

    // frames is what countFrames() gave for a flight. The second slow one in a row makes the next ones simpler
    function judge(frames, flight) {
        if (frames === null) return;
        if (frames >= MANY_FRAMES) return wasSlow = false;
        // Safari always shows 30 while it saves power, which is no reason. So compare with the page at rest
        var stop = countFrames();
        setTimeout(function() {
            var atRest = stop();
            if (flight !== latest) return;
            var isSlow = frames * 1.5 < atRest;
            if (isSlow && wasSlow) {
                effort++;
                try { sessionStorage.setItem(EFFORT_KEY, effort); } catch (e) { /* only a reload forgets it */ }
            }
            wasSlow = isSlow && !wasSlow;
        }, SHORTEST_COUNT);
    }

    // Those of the month, which is what the calendar shows, or only that of the entry. It flies above the others
    function nameForFlight(posters, entry) {
        clearNames();
        posters.forEach(function(other) {
            if (other.poster.matches(".is-late")) return;  // if it is missing in the end, its removal would stop the flight of all
            if (effort === ONE ? other.entry !== entry : diaryParts.monthOf(other.entry) !== diaryParts.monthOf(entry)) return;
            other.poster.style.viewTransitionName = other.entry === entry ? "diary-entry" : "diary-" + other.entry.day + "-" + other.entry.title;
            named.push(other.poster);
        });
    }

    function clearNames() {
        named.forEach(function(poster) { poster.style.viewTransitionName = ""; });
        named = [];
    }

    // Until they can be drawn, but a slow one does not hold up the view. It fades in later
    function waitForPosters(posters) {
        var images = posters.map(function(other) { return other.poster; }).filter(function(poster) { return poster.matches("img"); });
        return Promise.race([
            Promise.allSettled(images.map(function(image) { return image.decode(); })),
            new Promise(function(done) { setTimeout(done, MOST_WAIT); })
        ]).then(function() {
            images.filter(function(image) { return !image.complete; }).forEach(function(image) {
                image.classList.add("is-late");
                image.addEventListener("load", function() { image.classList.remove("is-late"); }, { once: true });
            });
        });
    }

    // change() changes the view, which can happen a moment later. posters(entry) are those of the view that is open,
    // as { entry, poster }, and entry is the one that both views show
    window.flyDiaryPosters = function(change, posters, entry) {
        if (effort === NONE || !document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
        var html = document.documentElement;
        nameForFlight(posters(entry), entry);
        html.classList.add("is-diary-flight");
        var flight = latest = document.startViewTransition(async function() {
            clearNames();
            change();
            await waitForPosters(posters(entry));
            if (flight === latest) nameForFlight(posters(entry), entry);  // asked again: a missing poster has been replaced
        });
        var stopCounting;
        flight.ready.then(function() { stopCounting = countFrames(); }, function() {});  // skipped, such as by the next one
        flight.finished.finally(function() {
            var frames = stopCounting && stopCounting();  // also of one that was interrupted, or it would count for ever
            if (flight !== latest) return;
            if (stopCounting) judge(frames, flight);
            clearNames();
            html.classList.remove("is-diary-flight");
        });
    };
})();
