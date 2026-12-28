/* The diary: the entry it is at, which all of its parts read, set and follow. */
(function() {
    var monthOf = diaryParts.monthOf;

    // titles and diary are those of web/diary.py, entry is where to begin
    window.createDiaryPlace = function(titles, diary, entry) {
        var listeners = [], positionInDiary = new Map(diary.map(function(entry, position) { return [entry, position]; }));

        // The position of an entry in place.entries, or of the closest earlier one if it does not match, or of the first
        // one if there is no earlier one. Null if nothing matches
        function closest(entry) {
            if (!place.entries.length) return null;
            return Math.max(0, place.entries.findLastIndex(function(other) { return positionInDiary.get(other) <= positionInDiary.get(entry); }));
        }

        function set(position, how) {
            var before = place.entry;
            place.position = position;
            if (position !== null) place.entry = place.entries[position];
            listeners.forEach(function(listener) { listener(how, place.entry !== before); });
        }

        var place = {
            titles: titles,
            diary: diary,  // all entries, oldest first
            entries: diary,  // those that match the search and the filter
            position: positionInDiary.get(entry),  // of the entry in entries, null if nothing matches
            entry: entry,  // stays the place in time while nothing matches

            title: function() { return titles[place.entry.title]; },

            // Calls listener(how, isOtherEntry) after every move. how is "glide", "jump", "scroll" if the strip
            // has been scrolled there, or "filter" if the entries are others
            onMove: function(listener) { listeners.push(listener); },

            // Does nothing at the ends, so that callers can ask for the entry after the last one
            moveTo: function(position, how) { if (place.entries[position]) set(position, how); },

            filter: function(matches) {
                var matching = titles.map(matches);  // once per title, there are many more entries
                place.entries = diary.filter(function(entry) { return matching[entry.title]; });
                set(closest(place.entry), "filter");
            },

            goTo: function(entry) {
                var position = closest(entry);
                if (position === null) place.entry = entry;
                set(position, "jump");
            },

            // The position of the closest entry in an earlier (-1) or later (1) month, -1 if there is none
            inOtherMonth: function(step) {
                var month = monthOf(place.entry);
                if (step < 0) return place.entries.findLastIndex(function(entry) { return monthOf(entry) < month; });
                return place.entries.findIndex(function(entry) { return monthOf(entry) > month; });
            }
        };
        return place;
    };
})();
