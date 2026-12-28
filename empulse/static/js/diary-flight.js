/* The diary: posters that fly from one view to the other. */
(function() {
    var latest;

    // Those of the month, which is what the calendar shows. That of the entry flies above the others
    function name(posters, entry) {
        posters.forEach(function(pair) {
            var other = pair[0];
            if (diaryParts.monthOf(other) !== diaryParts.monthOf(entry)) return;
            pair[1].style.viewTransitionName = other === entry ? "diary-entry" : "diary-" + other.day + "-" + other.title;
        });
    }

    // Until they can be drawn, but a slow one does not hold up the view
    function loaded(posters) {
        var images = posters.map(function(pair) { return pair[1]; }).filter(function(poster) { return poster.matches("img"); });
        return Promise.race([
            Promise.allSettled(images.map(function(image) { return image.decode(); })),
            new Promise(function(done) { setTimeout(done, 400); })
        ]);
    }

    // change() changes the view, posters() are pairs of an entry and its poster in the view that is open,
    // entry is the one that both views show
    window.flyDiaryPosters = function(change, posters, entry) {
        if (!document.startViewTransition || matchMedia("(prefers-reduced-motion: reduce)").matches) return change();
        var html = document.documentElement, before = posters();
        name(before, entry);
        html.classList.add("is-diary-flight");
        var flight = latest = document.startViewTransition(async function() {
            before.forEach(function(pair) { pair[1].style.viewTransitionName = ""; });
            change();
            await loaded(posters());
            if (flight === latest) name(posters(), entry);  // asked again: a missing poster has been replaced
        });
        flight.ready.catch(function() {});  // skipped, such as by the next one
        flight.finished.finally(function() {
            if (flight !== latest) return;
            posters().forEach(function(pair) { pair[1].style.viewTransitionName = ""; });
            html.classList.remove("is-diary-flight");
        });
    };
})();
