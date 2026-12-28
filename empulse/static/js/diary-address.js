/* The diary: view and entry in the address, and the name of an open title. The entry is the day and which entry of it, such as 2026-03-01.2 */
(function() {
    // The entry the address leads to, or the last one before it if this one is gone
    function readEntry(diary) {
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
        if (!name || titles[entry.title].name === name) return entry;
        var own = diary.filter(function(other) { return titles[other.title].name === name; });
        return own.length ? own.findLast(function(other) { return other.day <= entry.day; }) || own[0] : entry;
    }

    window.createDiaryAddress = function(titles, diary) {
        var writtenAt = 0, writeTimer;

        function url(view, entry) {
            var address = new URL(location.href), ofDay = diary.filter(function(other) { return other.day === entry.day; });
            address.searchParams.set("entry", entry.day + "." + (ofDay.indexOf(entry) + 1));
            if (view === "title") address.searchParams.set("title", titles[entry.title].name); else address.searchParams.delete("title");
            if (view === "timeline") address.searchParams.delete("view"); else address.searchParams.set("view", view);
            return address;
        }

        function replace(view, entry) {
            clearTimeout(writeTimer);
            writtenAt = Date.now();
            history.replaceState(history.state, "", url(view, entry));
        }

        return {
            entry: function() { return readTitleEntry(diary, titles); },
            view: function() {
                var asked = new URL(location.href).searchParams.get("view");
                return ["calendar", "titles", "title"].includes(asked) ? asked : "timeline";
            },

            // Moving along is no step in the browser history. Browsers refuse more than about 100 changes in 30 seconds
            replaceSoon: function(view, entry) {
                clearTimeout(writeTimer);
                writeTimer = setTimeout(replace, Math.max(0, writtenAt + 400 - Date.now()), view, entry);
            },

            // From one view to another. Back leads to the entry both share
            step: function(from, to, entry) {
                replace(from, entry);
                history.pushState(null, "", url(to, entry));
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
