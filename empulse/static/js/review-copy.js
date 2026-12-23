/* Year in review: every text of the video and its pages, in German and English. */
(function () {
    "use strict";

    var KEY = "empulse-review-lang", lang;

    function num(n, digits) { return new Intl.NumberFormat(lang, { maximumFractionDigits: digits || 0 }).format(n); }

    var COPY = {
        de: {
            heading: "Jahresrückblick",
            hint: "So sieht das Video aus. Zum Verschicken erstellst du daraus eine Videodatei.",
            ready: "Die Videodatei ist fertig. Empulse speichert sie nicht: Teile oder speichere sie, bevor du die Seite schließt.",
            your: "dein Jahr", at: function (s) { return "auf " + s; },
            watched: "So lange lief bei dir etwas:", hours: "Stunden", hour: "Stunde",
            days: function (d) { return "Das sind " + d + " Tage nonstop."; },
            active: function (d) { return "An " + num(d) + (d === 1 ? " Tag" : " Tagen"); }, activeTail: "hast du etwas geschaut",
            streak: function (d) { return "Davon " + d + " Tage hintereinander."; },
            race: "Das Rennen um Platz 1", top: "Deine Nummer 1",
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
            dayparts: { night: "Nachteule", dawn: "Frühaufsteher", day: "Tagträumer", dusk: "Abendkino" },
            lines: {
                night: "Wenn andere schlafen, startest du noch eine Folge.",
                dawn: "Der erste Kaffee läuft, der erste Film auch.",
                day: "Draußen scheint die Sonne. Bei dir läuft der Vorspann.",
                dusk: "Feierabend, Licht aus, Film ab."
            },
            movies: ["Film", "Filme"], episodes: ["Folge", "Folgen"], inRow: ["Tag in Folge", "Tage in Folge"],
            months: ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"],
            save: "Bild speichern", share: "Bild teilen", make: "Videodatei erstellen",
            recording: function (p) { return "Video wird erstellt … " + p + " %"; },
            shareVideo: "Video teilen", saveVideo: "Video speichern", replay: "Mit Ton abspielen",
            waiting: "Die Poster laden noch. Das kann bis zu einer Minute dauern.",
            browser: "Am zuverlässigsten entsteht das Video in Chrome am Computer oder auf Android. In diesem Browser kann es länger dauern oder keinen Ton haben.",
            webm: "Dieser Browser hat nur eine WebM-Datei erzeugt. WhatsApp und iPhones spielen sie oft nicht ab, in Chrome entsteht ein MP4.",
            large: function (mb) { return "Das Video ist mit " + mb + " MB zu groß für manche Messenger. In Chrome wird es kleiner."; },
            silent: "Dieses Video hat keinen Ton, weil der Browser ihn nicht erzeugen kann. Mit Chrome, Edge oder Safari klappt es.",
            noVideo: "Dieser Browser kann kein Video erstellen.", failed: "Video fehlgeschlagen. Nochmal versuchen",
            titles: "Titel ausblenden",
            titlesHint: "Titel ohne Haken werden im Video nicht genannt, der nächste rückt nach. Ihre Stunden zählen weiter mit.",
            notSaved: "Das konnte nicht gespeichert werden.", notLoaded: "Der Rückblick konnte nicht geladen werden.",
            batch: "Jahresrückblicke",
            batchHint: "Erstellt Videodateien für mehrere Personen nacheinander. Empulse speichert sie nicht: Teile oder speichere sie, bevor du die Seite schließt. Zum Ansehen oder Ausblenden von Titeln brauchst du keine Datei, dafür reicht „Ansehen“.",
            review: "Rückblick", watch: "Ansehen",
            person: "Person", played: "Geschaut", state: "Videodatei", everyone: "Alle auswählen", makeAll: "Videodateien erstellen",
            queued: "Wartet", done: "Fertig", failedShort: "Fehlgeschlagen", shareShort: "Teilen", saveShort: "Speichern"
        },
        en: {
            heading: "Year in review",
            hint: "This is how the video looks. To send it, turn it into a video file.",
            ready: "The video file is ready. Empulse does not keep it: share or save it before you close the page.",
            your: "your year", at: function (s) { return "on " + s; },
            watched: "This is how long you watched:", hours: "hours", hour: "hour",
            days: function (d) { return "That is " + d + " days nonstop."; },
            active: function (d) { return "On " + num(d) + (d === 1 ? " day" : " days"); }, activeTail: "you watched something",
            streak: function (d) { return d + " of them in a row."; },
            race: "The race for number 1", top: "Your number 1",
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
            dayparts: { night: "Night owl", dawn: "Early bird", day: "Daydreamer", dusk: "Prime-timer" },
            lines: {
                night: "When others sleep, you start one more episode.",
                dawn: "First coffee, first film.",
                day: "The sun is out. Your opening credits are on.",
                dusk: "Work is done, lights off, roll film."
            },
            movies: ["movie", "movies"], episodes: ["episode", "episodes"], inRow: ["day in a row", "days in a row"],
            months: ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
            save: "Save image", share: "Share image", make: "Create video file",
            recording: function (p) { return "Creating video … " + p + "%"; },
            shareVideo: "Share video", saveVideo: "Save video", replay: "Play with sound",
            waiting: "The posters are still loading. This can take up to a minute.",
            browser: "Chrome on a computer or on Android creates the video most reliably. In this browser it can take longer or have no sound.",
            webm: "This browser could only create a WebM file. WhatsApp and iPhones often cannot play it, Chrome creates an MP4.",
            large: function (mb) { return "At " + mb + " MB the video is too large for some messengers. Chrome makes it smaller."; },
            silent: "This video has no sound because the browser cannot encode it. Use Chrome, Edge or Safari instead.",
            noVideo: "This browser cannot create a video.", failed: "Video failed. Try again",
            titles: "Hide titles",
            titlesHint: "Titles without a check mark are not named in the video and the next one moves up. Their hours still count.",
            notSaved: "This could not be saved.", notLoaded: "The review could not be loaded.",
            batch: "Years in review",
            batchHint: "Creates video files for several people one after another. Empulse does not keep them: share or save them before you close the page. To watch a review or hide titles you need no file, just click “Watch”.",
            review: "Review", watch: "Watch",
            person: "Person", played: "Watched", state: "Video file", everyone: "Select all", makeAll: "Create video files",
            queued: "Waiting", done: "Ready", failedShort: "Failed", shareShort: "Share", saveShort: "Save"
        }
    };

    function stored() {
        try { return localStorage.getItem(KEY); } catch (e) { return null; }
    }

    // Fills the language menu, and calls use(copy) now and after every change.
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
