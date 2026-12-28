/* The diary: view and entry in the address, and the name of an open title or the ID of one without entries. The entry is the day and which entry of it, such as 2026-03-01.2 */
(function() {
    // The entry the address leads to, or the last one before it if this one is gone
    function readEntry(diary) {
        if (!diary.length) return diaryParts.NO_ENTRY;
        var asked = (new URL(location.href).searchParams.get("entry") || "").split("."), day = asked[0], last = diary.length - 1;
        if (!day) return diary[last];
        var first = diary.findIndex(function(entry) { return entry.day >= day; });
        if (first < 0) return diary[last];
        if (diary[first].day !== day) return diary[Math.max(first - 1, 0)];
        var position = first;
        while (position - first + 1 < +asked[1] && diary[position + 1] && diary[position + 1].day === day) position++;
        return diary[position];
    }

    // That of the entry, unless other entries have come before it or it is gone
    function readTitleEntry(diary, titles) {
        var name = new URL(location.href).searchParams.get("title"), entry = readEntry(diary);
        if (!name || !diary.length || titles[entry.title].name === name) return entry;
        var own = diary.filter(function(other) { return titles[other.title].name === name; });
        return own.length ? own.findLast(function(other) { return other.day <= entry.day; }) || own[0] : entry;
    }

    // Takes places as { view, entry, seen }. seen is the open title if it has no entries, else null
    window.createDiaryAddress = function(titles, diary) {
        var writtenAt = 0, writeTimer;
        var firstView = diary.length ? "timeline" : "titles";  // without one in the address

        function url(at) {
            var entry = at.entry, address = new URL(location.href), ofDay = diary.filter(function(other) { return other.day === entry.day; });
            set(address, "entry", entry.day && entry.day + "." + (ofDay.indexOf(entry) + 1));
            set(address, "title", at.view === "title" && !at.seen && titles[entry.title].name);
            set(address, "seen", at.seen && at.seen.id);
            set(address, "view", at.view !== firstView && at.view);
            return address;
        }

        function seenId() { return new URL(location.href).searchParams.get("seen"); }

        function set(address, name, value) {
            if (value) address.searchParams.set(name, value); else address.searchParams.delete(name);
        }

        function replace(at) {
            clearTimeout(writeTimer);
            writtenAt = Date.now();
            history.replaceState(history.state, "", url(at));
        }

        return {
            entry: function() { return readTitleEntry(diary, titles); },
            seenId: seenId,
            view: function() {
                var asked = new URL(location.href).searchParams.get("view");
                if (asked === "title" && !diary.length && !seenId()) return firstView;  // that title had entries
                return ["timeline", "calendar", "titles", "title"].includes(asked) ? asked : firstView;
            },

            // Moving along is no step in the browser history. Browsers refuse more than about 100 changes in 30 seconds
            replaceSoon: function(at) {
                clearTimeout(writeTimer);
                writeTimer = setTimeout(replace, Math.max(0, writtenAt + 400 - Date.now()), at);
            },

            // From one view to another. Back leads to the entry both share
            step: function(from, to) {
                replace(from);
                history.pushState(null, "", url(to));
            },

            // open() after back and forward. What was about to be written belonged to the page they left
            onStep: function(open) {
                window.addEventListener("popstate", function(e) {
                    clearTimeout(writeTimer);
                    open(e);
                });
            }
        };
    };
})();
