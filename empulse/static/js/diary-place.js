/* The diary: the entry it is at, which all of its parts read, set and follow. */
(function() {
    var monthOf = diaryParts.monthOf;

    // titles and diary are those of web/diary.py, entry is where to begin, or NO_ENTRY if the diary has none
    window.createDiaryPlace = function(titles, diary, entry) {
        var listeners = [], byTitle = titles.map(function() { return []; }), positionInDiary = new Map(diary.map(function(entry, position) { return [entry, position]; }));

        var onlyTitle = null;  // its number, while there is only one
        var matching = titles.map(function() { return true; });
        diary.forEach(function(entry) { byTitle[entry.title].push(entry); });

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

        function titleNumber() { return onlyTitle === null ? place.entry.title : onlyTitle; }

        // The entries that match, or all of a single title. entry is where to be then
        function choose(entry, how) {
            place.entries = onlyTitle === null ? diary.filter(function(other) { return matching[other.title]; }) : byTitle[onlyTitle];
            goToClosest(entry, how);
        }

        function goToClosest(entry, how) {
            var position = closest(entry);
            if (position === null) place.entry = entry;
            set(position, how);
        }

        var place = {
            titles: titles,  // with those that have no entries, see addSeen()
            diary: diary,  // all entries, oldest first
            entries: diary,  // those that match the search and the filter, or all of a single title
            position: diary.length ? positionInDiary.get(entry) : null,  // of the entry in entries, null if nothing matches
            entry: entry,  // stays the place in time while nothing matches
            noMatchText: diary.length ? "Nothing found." : diaryParts.NOTHING_WATCHED,  // for the views of entries

            // Of the open title, which can be one without entries, or else that of the entry
            titleNumber: titleNumber,
            title: function() { return titles[titleNumber()]; },

            // Those that match, the one watched last first and those without entries at the end
            matchingTitles: function() {
                var numbers = new Set(place.entries.map(function(entry) { return entry.title; }).reverse());
                byTitle.forEach(function(entries, number) { if (!entries.length && matching[number]) numbers.add(number); });
                return Array.from(numbers);
            },

            // Titles that are seen according to Emby, so without entries. This is no move
            addSeen: function(seen, matches) {
                seen.forEach(function(title) {
                    title.isSeen = true;
                    titles.push(title);
                    byTitle.push([]);
                    matching.push(matches(title));
                });
            },

            // All entries of a title, oldest first, whether they match or not
            entriesOf: function(title) { return byTitle[title]; },

            // Calls listener(how, isOtherEntry) after every move. how is "glide", "jump", "scroll" if the strip
            // has been scrolled there, "filter" if the search or the filter has changed, or "title" if they are now those of one title, or of all again
            onMove: function(listener) { listeners.push(listener); },

            // Does nothing at the ends, so that callers can ask for the entry after the last one
            moveTo: function(position, how) { if (place.entries[position]) set(position, how); },

            // A single title keeps its entries, and what matches is used once it is left
            filter: function(matches) {
                matching = titles.map(matches);  // once per title, there are many more entries
                if (onlyTitle === null) choose(place.entry, "filter"); else set(place.position, "filter");
            },

            // Among the entries of one title, or with null among all that match. A title without entries leaves the entry as it is
            goTo: function(entry, title) {
                if (title === onlyTitle) return goToClosest(entry, "jump");
                onlyTitle = title;
                choose(entry, "title");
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
