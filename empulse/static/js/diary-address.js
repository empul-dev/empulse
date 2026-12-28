/* The diary: the entry in the address, as the day and which entry of it, such as 2026-03-01.2 */
(function() {
    window.diaryAddress = {
        // Where the address leads, or to the last entry before it if this one is gone
        read: function(diary) {
            var asked = (new URL(location.href).searchParams.get("entry") || "").split("."), day = asked[0], last = diary.length - 1;
            if (!day) return diary[last];
            var first = diary.findIndex(function(entry) { return entry.day >= day; });
            if (first < 0) return diary[last];
            if (diary[first].day !== day) return diary[Math.max(first - 1, 0)];
            var position = first;
            while (position - first + 1 < +asked[1] && diary[position + 1] && diary[position + 1].day === day) position++;
            return diary[position];
        },

        follow: function(place) {
            var writtenAt = 0, writeTimer;

            function url() {
                var url = new URL(location.href), day = place.entry.day;
                var ofDay = place.diary.filter(function(entry) { return entry.day === day; });
                url.searchParams.set("entry", day + "." + (ofDay.indexOf(place.entry) + 1));
                return url;
            }

            // Browsers refuse more than about 100 changes in 30 seconds
            place.onMove(function(how, isOtherEntry) {
                if (!isOtherEntry) return;
                clearTimeout(writeTimer);
                writeTimer = setTimeout(function() {
                    writtenAt = Date.now();
                    history.replaceState(history.state, "", url());
                }, Math.max(0, writtenAt + 400 - Date.now()));
            });
        }
    };
})();
