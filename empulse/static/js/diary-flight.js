/* The diary: posters that fly from one view to the other. */
(function() {
    var latest;

    // Those of the month, which is what the calendar shows. That of the entry flies above the others
    function nameForFlight(posters, entry) {
        posters.forEach(function(other) {
            if (diaryParts.monthOf(other.entry) !== diaryParts.monthOf(entry)) return;
            other.poster.style.viewTransitionName = other.entry === entry ? "diary-entry" : "diary-" + other.entry.day + "-" + other.entry.title;
        });
    }

    function clearNames(posters) {
        posters.forEach(function(other) { other.poster.style.viewTransitionName = ""; });
    }

    // Until they can be drawn, but a slow one does not hold up the view
    function loaded(posters) {
        var images = posters.map(function(other) { return other.poster; }).filter(function(poster) { return poster.matches("img"); });
        return Promise.race([
            Promise.allSettled(images.map(function(image) { return image.decode(); })),
            new Promise(function(done) { setTimeout(done, 400); })
        ]);
    }

    // change() changes the view, which can happen a moment later. posters(entry) are those of the view that is open,
    // as { entry, poster }, and entry is the one that both views show
    window.flyDiaryPosters = function(change, posters, entry) {
        if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
        var html = document.documentElement, before = posters(entry);
        nameForFlight(before, entry);
        html.classList.add("is-diary-flight");
        var flight = latest = document.startViewTransition(async function() {
            clearNames(before);
            change();
            await loaded(posters(entry));
            if (flight === latest) nameForFlight(posters(entry), entry);  // asked again: a missing poster has been replaced
        });
        flight.ready.catch(function() {});  // skipped, such as by the next one
        flight.finished.finally(function() {
            if (flight !== latest) return;
            clearNames(posters(entry));
            html.classList.remove("is-diary-flight");
        });
    };
})();
