/* Year in review: every text of the video, in German and English.
   The texts of the pages around it are in empulse/locales. */
(function () {
    "use strict";

    var KEY = "empulse-review-lang", lang;

    function num(n, digits) { return new Intl.NumberFormat(lang, { maximumFractionDigits: digits || 0 }).format(n); }

    function clock(hour) { return (hour % 12 || 12) + (hour < 12 ? " am" : " pm"); }

    var COPY = {
        de: {
            unknown: "Unbekannt",   // a user or movie without a name
            your: "dein Jahr", at: function (s) { return "auf " + s; },
            watched: "So lange lief bei dir etwas:", hours: "Stunden", hour: "Stunde",
            days: function (d) { return "Das sind " + d + " Tage nonstop."; },
            active: function (d) { return "An " + num(d) + (d === 1 ? " Tag" : " Tagen"); }, activeTail: "hast du etwas geschaut",
            streak: function (d) { return "Davon " + d + " Tage hintereinander."; },
            series: "Deine Serien", first: "Und Platz 1?", top: "Deine Nummer 1",
            watchedEpisodes: function (n, h) { return num(n) + (n === 1 ? " Folge" : " Folgen") + " in " + h; },
            record: function (n, other) { return "Dein Rekord: " + n + " Folgen " + (other && "„" + other + "“ ") + "an einem Tag"; },
            seen: "hast du geschaut",
            facts: {
                again: function (n) { return n + "× geschaut"; },
                best: function (n) { return "Dein bestbewerteter Film: " + num(n, 1) + " von 10"; },
                longest: function (n) { return "Dein längster Film: " + Math.floor(n / 60) + " Std. " + n % 60 + " Min."; }
            },
            inHours: function (n, one) { return n + (one ? " Stunde" : " Stunden"); },
            type: "Dein Typ",
            share: function (part) { return part.share + " % deiner Zeit zwischen " + part.start + " und " + part.end + " Uhr"; },
            dayparts: { night: "Nachteule", dawn: "Frühaufsteher", day: "Tagträumer", dusk: "Abendkino" },
            lines: {
                night: "Wenn andere schlafen, startest du noch eine Folge.",
                dawn: "Der erste Kaffee läuft, der erste Film auch.",
                day: "Draußen scheint die Sonne. Bei dir läuft der Vorspann.",
                dusk: "Feierabend, Licht aus, Film ab."
            },
            movies: ["Film", "Filme"], episodes: ["Folge", "Folgen"], inRow: ["Tag in Folge", "Tage in Folge"],
            months: ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]
        },
        en: {
            unknown: "Unknown",
            your: "your year", at: function (s) { return "on " + s; },
            watched: "This is how long you watched:", hours: "hours", hour: "hour",
            days: function (d) { return "That is " + d + " days nonstop."; },
            active: function (d) { return "On " + num(d) + (d === 1 ? " day" : " days"); }, activeTail: "you watched something",
            streak: function (d) { return d + " of them in a row."; },
            series: "Your series", first: "And number 1?", top: "Your number 1",
            watchedEpisodes: function (n, h) { return num(n) + (n === 1 ? " episode" : " episodes") + " in " + h; },
            record: function (n, other) { return "Your record: " + n + " episodes " + (other && "of “" + other + "” ") + "in one day"; },
            seen: "is what you watched",
            facts: {
                again: function (n) { return "Watched " + n + " times"; },
                best: function (n) { return "Your top-rated movie: " + num(n, 1) + " out of 10"; },
                longest: function (n) { return "Your longest movie: " + Math.floor(n / 60) + " h " + n % 60 + " min"; }
            },
            inHours: function (n, one) { return n + (one ? " hour" : " hours"); },
            type: "Your type",
            share: function (part) { return part.share + "% of your time between " + clock(part.start) + " and " + clock(part.end); },
            dayparts: { night: "Night owl", dawn: "Early bird", day: "Daydreamer", dusk: "Prime-timer" },
            lines: {
                night: "When others sleep, you start one more episode.",
                dawn: "First coffee, first film.",
                day: "The sun is out. Your opening credits are on.",
                dusk: "Work is done, lights off, roll film."
            },
            movies: ["movie", "movies"], episodes: ["episode", "episodes"], inRow: ["day in a row", "days in a row"],
            months: ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
        }
    };

    function stored() {
        try { return localStorage.getItem(KEY); } catch (e) { return null; }
    }

    // Sets the menu for the language of the video, and calls use(copy) now and after every change.
    window.chooseReviewCopy = function (menu, use) {
        function set(next) {
            lang = next;
            use(Object.assign({ num: num }, COPY[lang]));
        }
        menu.addEventListener("change", function () {
            try { localStorage.setItem(KEY, menu.value); } catch (e) { /* stays per page */ }
            set(menu.value);
        });
        menu.value = COPY[stored()] ? stored() : /^de/i.test(navigator.language) ? "de" : "en";
        set(menu.value);
    };
})();
