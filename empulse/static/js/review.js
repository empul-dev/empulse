/* Year in review: one draw(t) renders the live animation, the image and every video frame.
   Scenes start on the bars of the soundtrack in review-audio.js. */
(function () {
    "use strict";

    var W = 1080, H = 1920, M = 84, FPS = 30;
    // Scenes and beats are timed at 120 bpm; PACE stretches picture and sound together.
    var PACE = 1.2, BEAT = 0.5, BAR = 4 * BEAT;
    var DISPLAY = '"Big Shoulders Display", Impact, sans-serif';
    var TEXT = '"Hanken Grotesk", system-ui, sans-serif';
    // Loaded only when a video is made. The version and hash belong together.
    var MUXER = "https://cdn.jsdelivr.net/npm/mediabunny@1.66.6/dist/bundles/mediabunny.min.mjs";
    var MUXER_HASH = "sha384-THuRcKeDNTDLuOMgu6YBAozxncK5Pd2qj229bbbPxMi77LR7A+AtxA6Jntvkn6iy";

    // The colours follow the part of the day with the most play time: dark, two lights, highlight.
    var PALETTES = {
        night: ["#07061f", "#3a36ff", "#ff3f86", "#d2ff52"],
        dawn: ["#200a1c", "#ff4f64", "#ffae45", "#ffe7a3"],
        day: ["#02191f", "#0aa39a", "#ffc53a", "#eaffd9"],
        dusk: ["#1c060d", "#e02440", "#ff8a1c", "#ffd3de"]
    };
    var INK = "#ffffff", SOFT = "rgba(255,255,255,0.72)";

    var COPY = {
        de: {
            heading: "Jahresrückblick",
            hint: "Erstelle das Video und verschicke es zum Beispiel per WhatsApp, Signal oder Telegram.",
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
            save: "Bild speichern", share: "Bild teilen", make: "Video erstellen",
            recording: function (p) { return "Video wird erstellt … " + p + " %"; },
            shareVideo: "Video teilen", saveVideo: "Video speichern", replay: "Mit Ton abspielen",
            waiting: "Die Poster laden noch. Das kann bis zu einer Minute dauern.",
            browser: "Am zuverlässigsten entsteht das Video in Chrome am Computer oder auf Android. In diesem Browser kann es länger dauern oder keinen Ton haben.",
            webm: "Dieser Browser hat nur eine WebM-Datei erzeugt. WhatsApp und iPhones spielen sie oft nicht ab, in Chrome entsteht ein MP4.",
            large: function (mb) { return "Das Video ist mit " + mb + " MB zu groß für manche Messenger. In Chrome wird es kleiner."; },
            silent: "Dieses Video hat keinen Ton, weil der Browser ihn nicht erzeugen kann. Mit Chrome, Edge oder Safari klappt es.",
            noVideo: "Dieser Browser kann kein Video erstellen.", failed: "Video fehlgeschlagen. Nochmal versuchen"
        },
        en: {
            heading: "Year in review",
            hint: "Create the video and send it with WhatsApp, Signal or Telegram, for example.",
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
            save: "Save image", share: "Share image", make: "Create video",
            recording: function (p) { return "Creating video … " + p + "%"; },
            shareVideo: "Share video", saveVideo: "Save video", replay: "Play with sound",
            waiting: "The posters are still loading. This can take up to a minute.",
            browser: "Chrome on a computer or on Android creates the video most reliably. In this browser it can take longer or have no sound.",
            webm: "This browser could only create a WebM file. WhatsApp and iPhones often cannot play it, Chrome creates an MP4.",
            large: function (mb) { return "At " + mb + " MB the video is too large for some messengers. Chrome makes it smaller."; },
            silent: "This video has no sound because the browser cannot encode it. Use Chrome, Edge or Safari instead.",
            noVideo: "This browser cannot create a video.", failed: "Video failed. Try again"
        }
    };

    var data = JSON.parse(document.getElementById("review-data").textContent);
    var canvas = document.getElementById("review-canvas");
    var ctx = canvas.getContext("2d", { alpha: false });
    var C = PALETTES[data.daypart];
    var series = data.series, movies = data.movie_wall;
    var hasCinema = movies.length >= 3, fact = hasCinema && data.movie_fact;
    var daysInYear = new Date(data.year, 1, 29).getMonth() === 1 ? 366 : 365;
    var gl = null;
    try { gl = createReviewGL(W, H, C, data.daily, data.hourly, daysInYear); } catch (e) { console.warn("Year in review without WebGL:", e); }
    var seriesArt = [], movieArt = [];   // { image, texture } for each title
    var lang = storedLang() || (/^de/i.test(navigator.language) ? "de" : "en");
    var copy = COPY[lang];
    var videoFile = null, silent = false, frame = 0, soundtrack = null, player = null;

    function storedLang() {
        try { return COPY[localStorage.getItem("empulse-review-lang")] && localStorage.getItem("empulse-review-lang"); }
        catch (e) { return null; }
    }

    // ---- Timing and text ----------------------------------------------------------------

    function clamp(x) { return Math.max(0, Math.min(1, x)); }
    function span(t, from, to) { return clamp((t - from) / (to - from)); }
    function ease(x) { return 1 - Math.pow(1 - clamp(x), 4); }
    function smooth(x) { x = clamp(x); return x * x * (3 - 2 * x); }
    function mix(a, b, x) { return a + (b - a) * x; }
    function num(n, digits) { return new Intl.NumberFormat(lang, { maximumFractionDigits: digits || 0 }).format(n); }
    function round(seconds) { var h = seconds / 3600; return h < 10 ? Math.round(h * 10) / 10 : Math.round(h); }
    function plural(n, forms) { return forms[n === 1 ? 0 : 1]; }
    function pulse(t) {
        var bar = t / BAR, drums = (bar >= plan.hits[0] && bar < plan.calm) || (bar >= plan.finale && bar < plan.bars - 1);
        return drums ? Math.exp(-5 * (t / BEAT % 1)) : 0;
    }

    function font(size, opts) {
        ctx.font = (opts.body ? (opts.weight || 700) : 900) + " " + size + "px " + (opts.body ? TEXT : DISPLAY);
    }
    // Draws one line, shrunk and if need be shortened to opts.max. opts.rise slides it out of its baseline.
    function text(str, x, y, size, opts) {
        opts = opts || {};
        var max = opts.max || W - 2 * M;
        font(size, opts);
        var width = ctx.measureText(str).width;
        if (width > max) {
            size = Math.max(size * max / width, size * (opts.min || 0.4));
            font(size, opts);
            // Browsers round text widths, so a line that was just fitted may measure slightly wider.
            while (ctx.measureText(str).width > max * 1.03 && str.length > 2) str = str.slice(0, -2).trimEnd() + "…";
        }
        ctx.textAlign = opts.align || "left";
        ctx.fillStyle = opts.color || INK;
        if (opts.rise === undefined || opts.rise >= 1) { ctx.fillText(str, x, y); return size; }
        if (opts.rise <= 0) return size;
        ctx.save();
        ctx.beginPath();
        ctx.rect(0, y - size * 1.05, W, size * 1.32);
        ctx.clip();
        ctx.fillText(str, x, y + (1 - ease(opts.rise)) * size * 1.3);
        ctx.restore();
        return size;
    }
    // The size at which a line is exactly as wide as asked, within a height limit.
    function fit(str, width, limit) {
        font(100, {});
        return Math.min(limit, 100 * width / ctx.measureText(str).width);
    }
    // A centred title; a long one takes two lines instead of becoming tiny. y is the last baseline.
    function title(str, y, size, rise) {
        var max = W - 2 * M, cuts = [], one = fit(str, max, size);
        str.replace(/ /g, function (_, at) { cuts.push(at); });
        if (one >= size * 0.5 || !cuts.length) { text(str, W / 2, y, size, { align: "center", rise: rise }); return; }
        var lines = cuts.map(function (at) { return [str.slice(0, at), str.slice(at + 1)]; }).reduce(function (best, pair) {
            function width(p) { return Math.max(ctx.measureText(p[0]).width, ctx.measureText(p[1]).width); }
            return width(pair) < width(best) ? pair : best;
        });
        var both = Math.min(fit(lines[0], max, size * 0.65), fit(lines[1], max, size * 0.65));
        lines.forEach(function (line, i) { text(line, W / 2, y - (1 - i) * both * 1.02, both, { align: "center", rise: rise, min: 0.5 }); });
    }
    function wrap(str, max, size) {
        font(size, { body: true });
        return str.split(" ").reduce(function (lines, word) {
            var next = lines[lines.length - 1] + (lines[lines.length - 1] ? " " : "") + word;
            if (ctx.measureText(next).width > max && lines[lines.length - 1]) lines.push(word);
            else lines[lines.length - 1] = next;
            return lines;
        }, [""]);
    }
    // As few lines as possible, then as narrow as possible: no single word left over.
    function balanced(str, max, size) {
        var lines = wrap(str, max, size);
        for (var width = max - 20, next; width > 200 && (next = wrap(str, width, size)).length === lines.length; width -= 20) lines = next;
        return lines;
    }

    function field(name, t, beat, progress, extra) {
        if (!gl) {
            var g = ctx.createLinearGradient(0, 0, W * 0.4, H);
            g.addColorStop(0, C[0]);
            g.addColorStop(1, C[1]);
            ctx.fillStyle = g;
            ctx.fillRect(0, 0, W, H);
            return;
        }
        gl.field(gl[name], t, beat, progress);
        var result = extra && extra();
        ctx.drawImage(gl.canvas, 0, 0, W, H);
        return result;
    }
    function fade(from, to, y, height) {
        var g = ctx.createLinearGradient(0, y, 0, y + height);
        g.addColorStop(0, C[0] + from);
        g.addColorStop(1, C[0] + to);
        ctx.fillStyle = g;
        ctx.fillRect(0, y, W, height);
    }
    function shadeTop(height) { fade("e6", "00", 0, height); }
    function shadeBottom(y, height) { fade("00", "e6", y, height); }
    function image(img, x, y, w, h) {
        var scale = Math.max(w / img.width, h / img.height), sw = w / scale, sh = h / scale;
        ctx.drawImage(img, (img.width - sw) / 2, (img.height - sh) / 2, sw, sh, x, y, w, h);
    }

    // ---- Scenes: t is the time inside the scene ----------------------------------------

    // The year counts in like the leader of a film reel.
    function countIn(t) {
        var k = Math.min(3, Math.floor(t / BEAT)), p = t / BEAT - k;
        var colors = [[C[3], C[0]], [C[1], INK], [C[2], C[0]], [C[0], C[3]]][k];
        ctx.fillStyle = colors[0];
        ctx.fillRect(0, 0, W, H);
        ctx.fillStyle = colors[1];
        ctx.globalAlpha = 0.16;
        ctx.beginPath();
        ctx.moveTo(W / 2, H / 2);
        ctx.arc(W / 2, H / 2, H, -Math.PI / 2, -Math.PI / 2 + p * Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = 0.5;
        ctx.strokeStyle = colors[1];
        ctx.lineWidth = 5;
        [430, 470].forEach(function (r) { ctx.beginPath(); ctx.arc(W / 2, H / 2, r, 0, Math.PI * 2); ctx.stroke(); });
        ctx.fillRect(0, H / 2 - 2, W, 4);
        ctx.fillRect(W / 2 - 2, 0, 4, H);
        ctx.globalAlpha = 1;
        ctx.save();
        ctx.translate(W / 2, H / 2);
        ctx.scale(1.12 - 0.12 * ease(p * 2), 1.12 - 0.12 * ease(p * 2));
        text(String(data.year)[k], 0, 345, 960, { align: "center", color: colors[1] });
        ctx.restore();
    }

    function opening(t) {
        field("BEAMS", t + 2, 0, ease(t / 2.5));
        var name = data.username, size = fit(name, W - 2 * M, 420), year = fit(String(data.year), W - 2 * M, 900);
        var base = H - 250;
        text(name, M, base - year * 0.8 - 230, size, { rise: span(t, 0.1, 0.8) });
        text(copy.your, M, base - year * 0.8 - 40, 170, { rise: span(t, 0.5, 1.2), color: C[3] });
        text(String(data.year), M, base, year, { rise: span(t, 1, 1.8) });
        if (data.server_name) text(copy.at(data.server_name), M, base + 100, 46, { body: true, color: SOFT, rise: span(t, 1.6, 2.2) });
    }

    function hours(t, beat) {
        var total = round(data.seconds), run = ease(t / 2);
        field("TUNNEL", t, beat, run + t * 0.12);
        var shown = num(total < 10 ? Math.round(total * run * 10) / 10 : Math.round(total * run), 1);
        var size = fit(num(total, 1), W - 2 * M, 760), grow = 1 + 0.06 * Math.exp(-6 * Math.max(0, t - 1.5)) * (t > 1.5 ? 1 : 0);
        text(copy.watched, W / 2, 330, 50, { align: "center", body: true, rise: span(t, 0.1, 0.7) });
        ctx.save();
        ctx.translate(W / 2, H / 2);
        ctx.scale(grow, grow);
        text(shown, 0, size * 0.36, size, { align: "center" });
        ctx.restore();
        text(total === 1 ? copy.hour : copy.hours, W / 2, H / 2 + size * 0.36 + 190, 190, { align: "center", color: C[3], rise: span(t, 0.4, 1) });
        if (data.seconds >= 172800) {
            text(copy.days(num(data.seconds / 86400, 1)), W / 2, 1620, 56, { align: "center", body: true, rise: span(t, 2, 2.6) });
        }
    }

    // Every day of the year is a bar on a ring; the camera skims along it and then rises.
    function ring(t, beat) {
        var fly = smooth(t / 3);
        var project = field("GLOW", t, beat, 0, function () {
            return gl.ring(0.25 + t / 1.5, mix(1.5, -0.35, fly) - t * 0.05, mix(0.3, 0.82, fly), mix(6.4, 14.6, fly), mix(0.5, 0, fly));
        });
        if (project) {
            ctx.globalAlpha = span(t, 2.4, 3);
            copy.months.forEach(function (name, i) {
                var a = (i + 0.5) / 12 * Math.PI * 2, at = project(-Math.sin(a) * 2.1, 0, Math.cos(a) * 2.1);
                text(name.slice(0, 3), at[0], at[1] + 12, 34, { align: "center", body: true, color: SOFT });
            });
            ctx.globalAlpha = 1;
        }
        shadeTop(640);
        shadeBottom(H - 520, 520);
        var line = copy.active(data.days_active);
        text(line, M, 360, fit(line, W - 2 * M, 250), { rise: span(t, 0.1, 0.7) });
        text(copy.activeTail, M, 450, 58, { body: true, rise: span(t, 0.3, 0.9) });
        if (data.longest_streak > 1) text(copy.streak(num(data.longest_streak)), M, 1690, 58, { body: true, color: C[3], rise: span(t, 2.2, 2.8) });
    }

    // Running totals month by month; rows glide from one month's rank to the next.
    function race(t) {
        ctx.fillStyle = C[3];
        ctx.fillRect(0, 0, W, H);
        var months = series[0].months.length, at = smooth(span(t, 0.4, 3.2)) * months;
        var month = Math.min(months - 1, Math.floor(at));
        var values = series.map(function (item) {
            var before = month ? item.months[month - 1] : 0;
            return mix(before, item.months[month], at - month);
        });
        var lead = Math.max.apply(null, values) || 1;
        text(copy.race, M, 250, 56, { body: true, color: C[0], rise: span(t, 0, 0.5) });
        text(copy.months[month], M, 440, 220, { color: C[0], rise: span(t, 0.1, 0.6) });
        function rank(i, m) {
            return series.filter(function (other, j) {
                var mine = m < 0 ? 0 : series[i].months[m], theirs = m < 0 ? 0 : other.months[m];
                return theirs > mine || (theirs === mine && j < i);
            }).length;
        }
        values.map(function (value, i) {
            return { i: i, value: value, rank: mix(rank(i, month - 1), rank(i, month), smooth(at - month)) };
        }).sort(function (a, b) { return b.rank - a.rank; }).forEach(function (row) {
            var show = ease(span(t, 0.1 + row.i * 0.08, 0.7 + row.i * 0.08)), y = 560 + row.rank * 238 + (1 - show) * 300;
            var length = Math.max(12, row.value / lead * 600), first = clamp(1 - row.rank);
            ctx.globalAlpha = show;
            image(seriesArt[row.i].image, M, y, 136, 204);
            text(series[row.i].title, M + 168, y + 66, 62, { color: C[0], max: W - 2 * M - 168, min: 0.7 });
            ctx.fillStyle = C[0];
            ctx.fillRect(M + 168, y + 98, length, 84);
            ctx.globalAlpha = show * first;
            ctx.fillStyle = C[1];
            ctx.fillRect(M + 168, y + 98, length, 84);
            ctx.globalAlpha = show;
            text(num(round(row.value)) + " h", M + 168 + length + 20, y + 160, 54, { body: true, color: C[0] });
        });
        ctx.globalAlpha = 1;
    }

    function winner(t, beat) {
        var top = series[0], land = ease(t / 1.5);
        var drawn = field("RAYS", t, beat, 1, function () {
            [[-3.4, 3.6, -5], [3.5, 2.6, -6], [-3.5, -3.2, -6], [3.2, -3.7, -5]].forEach(function (p, i) {
                if (!seriesArt[i + 1]) return;
                gl.card(seriesArt[i + 1].texture, { x: p[0], y: p[1] + t * 0.12, z: p[2] - 6, yaw: Math.sin(t * 0.5 + i) * 0.5, tilt: (i % 2 ? 1 : -1) * 0.12 }, 0.34 * span(t, 0.6, 1.4), -1);
            });
            gl.card(seriesArt[0].texture, {
                x: 0, y: 0.4, z: mix(-26, -6.7, land) + beat * 0.07, yaw: mix(-7.4, 0, land) + Math.sin(t * 1.1) * 0.2 * land, tilt: mix(0.5, 0, land)
            }, 1, mix(-0.4, 1.9, span(t, 1.5, 2.5)));
            return true;
        });
        if (!drawn) image(seriesArt[0].image, 230, 470, 620, 930);
        shadeTop(520);
        shadeBottom(H - 620, 620);
        text(copy.top, W / 2, 330, 170, { align: "center", rise: span(t, 0.1, 0.7), color: C[3] });
        title(top.title, 1590, 180, span(t, 1, 1.6));
        var h = round(top.seconds);
        text(copy.watchedEpisodes(top.episodes, copy.inHours(num(h, 1), h === 1)), W / 2, 1685, 50, { align: "center", body: true, rise: span(t, 1.4, 2) });
        var record = data.record;
        if (record.episodes > 2) text(copy.record(record.episodes, record.title === top.title ? "" : record.title), W / 2, 1765, 50, { align: "center", body: true, color: C[3], rise: span(t, 2, 2.6) });
    }

    // The movies fly up into a wall like in a foyer, then the one with a story steps forward.
    function cinema(t, beat) {
        var grid = [[4, 3], [3, 3], [3, 2], [2, 2], [3, 1]].find(function (g) { return g[0] * g[1] <= movies.length; });
        var cols = grid[0], rows = grid[1], far = rows === 3 ? 19 : cols === 3 ? 14.5 : 11;
        var home = Math.floor((rows - 1) / 2) * cols + Math.floor((cols - 1) / 2);
        var lift = fact ? smooth(span(t, 1.9, 2.7)) : 0;
        var drawn = field("SILK", t + 8, beat, 1, function () {
            for (var cell = 0; cell < cols * rows; cell++) {
                // The first movie belongs to the fact and hangs in the middle.
                var star = cell === home, i = star ? 0 : cell < home ? cell + 1 : cell;
                var x = (cell % cols - (cols - 1) / 2) * 2.3, y = ((rows - 1) / 2 - Math.floor(cell / cols)) * 3.35 - 0.7;
                var up = ease((t - 0.1 - cell * 0.06) / 1.1), out = star ? lift : 0;
                gl.card(movieArt[i].texture, {
                    x: mix(x, 0, out), y: mix(mix(y - 16, y, up), 0.3, out), z: mix(-far + x * x * 0.1 + beat * 0.06, -7.4, out),
                    yaw: mix(-x * 0.09, Math.sin(t * 1.1) * 0.16, out) + (1 - up) * 2.6
                }, star ? 1 : mix(1, 0.2, lift), star ? mix(-0.4, 1.9, span(t, 2.5, 3.4)) : -1);
            }
            return true;
        });
        if (!drawn) image(movieArt[0].image, 230, 490, 620, 930);
        shadeTop(560);
        shadeBottom(H - 760, 460);
        ctx.fillStyle = C[0] + "e6";
        ctx.fillRect(0, H - 300, W, 300);
        var line = num(data.movie_count) + " " + plural(data.movie_count, copy.movies);
        text(line, W / 2, 300, fit(line, W - 2 * M, 230), { align: "center", color: C[3], rise: span(t, 0.1, 0.7) });
        text(copy.seen, W / 2, 380, 54, { align: "center", body: true, rise: span(t, 0.3, 0.9) });
        if (!fact) return;
        title(fact.movie, 1620, 160, span(t, 2.1, 2.7));
        text(copy.facts[fact.kind](fact.value), W / 2, 1715, 50, { align: "center", body: true, rise: span(t, 2.4, 3) });
    }

    function daypart(t) {
        field("ECLIPSE", t, 0, ease(t / 2.2));
        // The disc is centred in the shader at 3 % below the middle.
        var cx = W / 2, cy = H * 0.53, r = 250, label = copy.dayparts[data.daypart];
        ctx.globalAlpha = gl ? span(t, 1, 1.6) : 0;
        ["0", "6", "12", "18"].forEach(function (h, i) {
            var a = i * Math.PI / 2;
            text(h, cx + Math.sin(a) * r, cy - Math.cos(a) * r + 14, 42, { align: "center", body: true, color: SOFT });
        });
        ctx.globalAlpha = 1;
        text(copy.type, W / 2, 210, 56, { align: "center", body: true, rise: span(t, 0.2, 0.8) });
        text(label, W / 2, 440, fit(label, W - 2 * M, 250), { align: "center", color: C[3], rise: span(t, 0.5, 1.2) });
        balanced(copy.lines[data.daypart], 820, 58).forEach(function (line, i) {
            text(line, W / 2, 1640 + i * 76, 58, { align: "center", body: true, rise: span(t, 1.5 + i * 0.15, 2.1 + i * 0.15) });
        });
    }

    // The card that stays: also the shared image.
    function summary(t, beat) {
        field("SILK", t + 20, beat, 1);
        var year = String(data.year);
        font(200, {});
        var yearWidth = ctx.measureText(year).width;
        text(data.username, M, 300, 200, { max: W - 2 * M - yearWidth - 50, min: 0.22, rise: span(t, 0.05, 0.6) });
        text(year, W - M, 300, 200, { align: "right", color: C[3], rise: span(t, 0.15, 0.7) });

        var pop = ease(span(t, 0.2, 0.9)), swell = beat * 6;
        ctx.save();
        ctx.globalAlpha = pop;
        var cover = seriesArt[0] || movieArt[0];
        if (cover) image(cover.image, M - swell, 380 + (1 - pop) * 120 - swell * 1.5, 440 + swell * 2, 660 + swell * 3);
        ctx.restore();
        var total = round(data.seconds);
        [
            [total, total === 1 ? copy.hour : copy.hours],
            [data.movie_count, plural(data.movie_count, copy.movies)],
            [data.episodes, plural(data.episodes, copy.episodes)],
            [data.longest_streak, plural(data.longest_streak, copy.inRow)]
        ].filter(function (stat) { return stat[0]; }).forEach(function (stat, i) {
            var y = 482 + i * 172, rise = span(t, 0.3 + i * 0.1, 0.9 + i * 0.1);
            text(num(stat[0], 1), 580, y, 132, { rise: rise, max: W - M - 580 });
            text(stat[1], 580, y + 44, 38, { body: true, color: SOFT, rise: rise });
        });

        var y = 1172;
        series.slice(0, 3).forEach(function (item, i) {
            var rise = span(t, 0.7 + i * 0.08, 1.3 + i * 0.08);
            text(String(i + 1), M, y, 84, { color: C[3], rise: rise });
            text(item.title, M + 84, y, 84, { rise: rise, max: W - 2 * M - 84, min: 0.62 });
            y += 102;
        });
        if (fact) {
            text(copy.facts[fact.kind](fact.value), M, y + 14, 38, { body: true, color: SOFT, rise: span(t, 1, 1.6) });
            text(fact.movie, M, y + 100, 84, { color: C[3], rise: span(t, 1.05, 1.65), min: 0.62 });
        }

        // The year as a strip, one bar per week.
        var weeks = new Array(53).fill(0), step = (W - 2 * M) / 53, sweep = span(t, 0.9, 1.8);
        data.daily.forEach(function (s, i) { weeks[Math.floor(i / 7)] += s; });
        var peak = Math.max.apply(null, weeks) || 1;
        weeks.forEach(function (s, i) {
            if (i / 53 > sweep) return;
            var h = Math.max(5, Math.sqrt(s / peak) * 80);
            ctx.fillStyle = s ? C[2] : "rgba(255,255,255,0.3)";
            ctx.fillRect(M + i * step, 1710 - h, step - 5, h);
        });
        text(copy.dayparts[data.daypart], M, 1790, 46, { body: true, rise: span(t, 1.2, 1.8), max: 420 });
        if (data.server_name) text(copy.at(data.server_name), W - M, 1790, 46, { align: "right", body: true, color: SOFT, rise: span(t, 1.2, 1.8), max: 470 });
    }

    // seconds is the time in the finished video.
    function draw(seconds) {
        var t = Math.min(seconds / PACE, END - 0.001);
        var i = SCENES.length - 1;
        while (t < SCENES[i].start) i--;
        var current = SCENES[i], local = t - current.start, open = i ? span(local, 0, 0.45) : 1, beat = pulse(t);
        ctx.globalAlpha = 1;
        if (open < 1) SCENES[i - 1].paint(t - SCENES[i - 1].start, beat);
        ctx.save();
        if (open < 1) {
            // An iris wipe, the oldest cut in cinema.
            var x = current.x, y = current.y, r = Math.hypot(Math.max(x, W - x), Math.max(y, H - y)) * open * open;
            ctx.fillStyle = C[3];
            ctx.beginPath();
            ctx.arc(x, y, r + 46 * (1 - open), 0, Math.PI * 2);
            ctx.fill();
            ctx.beginPath();
            ctx.arc(x, y, r, 0, Math.PI * 2);
            ctx.clip();
        }
        current.paint(local, beat);
        ctx.restore();
    }

    // ---- Timeline -----------------------------------------------------------------------

    // x and y are the centre of the iris that opens a scene.
    var SCENES = [], bars = 0;
    function scene(length, painter, x, y) {
        SCENES.push({ start: bars * BAR, paint: painter, x: x, y: y });
        bars += length;
        return bars - length;
    }
    // A scene without enough to tell is left out, and the soundtrack follows.
    scene(1, countIn);
    scene(2, opening, W / 2, 0);
    var plan = { hits: [scene(2, hours, W / 2, H / 2)] };
    scene(2, ring, W / 2, H * 0.6);
    if (series.length > 1) scene(2, race, 0, H);
    if (series.length) plan.hits.push(scene(2, winner, W / 2, H * 0.45));
    if (hasCinema) plan.hits.push(scene(2, cinema, W / 2, H * 0.45));
    plan.calm = scene(2, daypart, W / 2, H * 0.53);
    plan.finale = scene(3, summary, W / 2, H * 0.4);
    plan.bars = bars;

    var END = bars * BAR, LENGTH = END * PACE, STILL = (END - 2.5) * PACE;
    // Messengers such as WhatsApp take 16 MB, sound included.
    var MAX_SIZE = 16e6, SOUND_BITRATE = 128000;
    var BITRATE = Math.min(2850000, Math.floor(0.9 * MAX_SIZE * 8 / LENGTH) - SOUND_BITRATE);

    // ---- Playback and files -------------------------------------------------------------

    function audio() { return soundtrack || (soundtrack = renderReviewAudio(plan, BEAT * PACE)); }

    function stop() {
        cancelAnimationFrame(frame);
        if (player) { player.close(); player = null; }
    }
    // Runs draw() in real time until the end; clock returns seconds.
    function run(clock, done) {
        (function tick() {
            var t = clock();
            draw(t);
            if (t < LENGTH) frame = requestAnimationFrame(tick);
            else if (done) done();
        })();
    }
    function playSilent() {
        stop();
        var start = performance.now();
        run(function () { return (performance.now() - start) / 1000; });
    }
    async function playWithSound() {
        stop();
        var mine = player = new AudioContext();
        var buffer = await audio();
        if (player !== mine) return;
        var source = new AudioBufferSourceNode(mine, { buffer: buffer });
        source.connect(mine.destination);
        source.start();
        var start = mine.currentTime;
        run(function () { return mine.currentTime - start; }, stop);
    }

    function loadMuxer() {
        // The tag checks the hash; import() then returns that same module.
        return new Promise(function (resolve, reject) {
            var tag = document.createElement("script");
            tag.type = "module";
            tag.crossOrigin = "anonymous";
            tag.integrity = MUXER_HASH;
            tag.src = MUXER;
            tag.onload = resolve;
            tag.onerror = function () { tag.remove(); reject(new Error("The video library could not be loaded")); };
            document.head.appendChild(tag);
        }).then(function () { return import(MUXER); });
    }

    // Renders frame by frame, independent of how fast the device is.
    async function encodeVideo(progress) {
        var lib = await loadMuxer();
        // High profile everywhere: the library would pick the weaker baseline profile for Safari.
        var size = { width: W, height: H, bitrate: BITRATE, fullCodecString: "avc1.640028" }, sound = { numberOfChannels: 2, sampleRate: 48000, bitrate: SOUND_BITRATE };
        if (!await lib.canEncodeVideo("avc", size)) return null;
        var output = new lib.Output({ format: new lib.Mp4OutputFormat({ fastStart: "in-memory" }), target: new lib.BufferTarget() });
        var video = new lib.CanvasSource(canvas, { codec: "avc", fullCodecString: size.fullCodecString, bitrate: size.bitrate, keyFrameInterval: 2 });
        output.addVideoTrack(video, { frameRate: FPS });
        var track = null;
        if (await lib.canEncodeAudio("aac", sound)) {
            track = new lib.AudioBufferSource({ codec: "aac", bitrate: sound.bitrate });
            output.addAudioTrack(track);
        }
        try {
            await output.start();
            if (track) { await track.add(await audio()); track.close(); }
            for (var i = 0; i < Math.round(FPS * LENGTH); i++) {
                draw(i / FPS);
                await video.add(i / FPS, 1 / FPS);
                if (i % 15 === 0) {
                    progress(Math.round(i / FPS / LENGTH * 100));
                    await new Promise(function (r) { setTimeout(r); });
                }
            }
            video.close();
            await output.finalize();
        } catch (e) {
            await output.cancel();   // frees the encoder for the next try
            throw e;
        }
        silent = !track;
        return new Blob([output.target.buffer], { type: "video/mp4" });
    }

    // Without HTTPS browsers hide WebCodecs. Recording takes as long as the video, but still works.
    async function recordVideo(progress, context) {
        var format = window.MediaRecorder && ["video/mp4;codecs=avc1.640028,mp4a.40.2", "video/mp4", "video/webm;codecs=vp9,opus", "video/webm"]
            .find(function (t) { return MediaRecorder.isTypeSupported(t); });
        if (!format) return null;
        await context.resume();
        var speaker = context.createMediaStreamDestination();
        var source = new AudioBufferSourceNode(context, { buffer: await audio() });
        source.connect(speaker);
        var stream = new MediaStream(canvas.captureStream(FPS).getTracks().concat(speaker.stream.getTracks()));
        var recorder = new MediaRecorder(stream, { mimeType: format, videoBitsPerSecond: BITRATE, audioBitsPerSecond: SOUND_BITRATE }), chunks = [];
        recorder.ondataavailable = function (e) { chunks.push(e.data); };
        var stopped = new Promise(function (resolve) { recorder.onstop = resolve; });
        recorder.start();
        source.start();
        var start = context.currentTime;
        run(function () {
            var t = context.currentTime - start;
            progress(Math.min(100, Math.round(t / LENGTH * 100)));
            return t;
        }, function () { recorder.stop(); });
        // A hidden tab stops the picture but not the recorder, so both wait until it is back.
        function follow() {
            if (recorder.state === "inactive") return;
            if (document.hidden) { recorder.pause(); context.suspend(); }
            else { context.resume(); recorder.resume(); }
        }
        document.addEventListener("visibilitychange", follow);
        if (document.hidden) follow();
        await stopped;
        document.removeEventListener("visibilitychange", follow);
        stop();
        return new Blob(chunks, { type: format.split(";")[0] });
    }

    function fileName(ext) {
        var slug = String(data.username).replace(/[^\p{L}\p{N}]+/gu, "-").toLowerCase();
        return "empulse-" + data.year + "-" + slug + "." + ext;
    }
    function canShare(file) { return !!(navigator.canShare && navigator.canShare({ files: [file] })); }
    function deliver(file) {
        if (!canShare(file)) { save(file); return; }
        navigator.share({ files: [file] }).catch(function (e) { if (e.name !== "AbortError") save(file); });
    }
    function save(file) {
        var a = document.createElement("a");
        a.href = URL.createObjectURL(file);
        a.download = file.name;
        a.click();
        setTimeout(function () { URL.revokeObjectURL(a.href); }, 60000);
    }

    function shareImage() {
        stop();
        draw(STILL);
        canvas.toBlob(function (blob) { deliver(new File([blob], fileName("png"), { type: "image/png" })); }, "image/png");
    }

    // The file goes out on a second click: sharing needs a fresh one, and rendering takes too long.
    async function makeVideo() {
        if (videoFile) { deliver(videoFile); return; }
        var button = document.getElementById("review-video"), outcome = null;
        function progress(p) { button.textContent = copy.recording(p); }
        stop();
        // Browsers only start audio during a click, and the fallback may need it much later.
        var context = player = new AudioContext();
        setBusy(true);
        progress(0);
        try {
            var blob = null;
            silent = false;
            // A busy hardware encoder can give up halfway, so it gets a second try.
            for (var tries = 0; window.VideoEncoder && !blob && tries < 2; tries++) {
                try {
                    blob = await encodeVideo(progress);
                    if (!blob) break;
                } catch (e) { console.warn("Year in review: encoding failed:", e); }
            }
            blob = blob || await recordVideo(progress, context);
            if (blob) videoFile = new File([blob], fileName(blob.type === "video/mp4" ? "mp4" : "webm"), { type: blob.type });
            else outcome = copy.noVideo;
        } catch (e) {
            console.error("Year in review video:", e);
            outcome = copy.failed;
        }
        stop();
        setBusy(false);
        draw(STILL);
        label();
        if (outcome) button.textContent = outcome;
    }
    function setBusy(on) {
        document.querySelectorAll(".review-actions button, .review-actions select").forEach(function (el) { el.disabled = on; });
    }

    // What the person should know about the finished video before sending it.
    function problems() {
        return [
            silent && copy.silent,
            videoFile.type !== "video/mp4" && copy.webm,
            videoFile.size > MAX_SIZE && copy.large(num(videoFile.size / 1e6))
        ].filter(Boolean).join(" ");
    }

    function label() {
        var sharing = canShare(new File([""], "a.png", { type: "image/png" }));
        document.getElementById("review-heading").textContent = copy.heading;
        document.getElementById("review-hint").textContent = videoFile ? problems() || copy.hint : copy.hint;
        // Chrome, Edge and other Chromium browsers. On an iPhone every browser is Safari underneath.
        var browser = document.getElementById("review-browser");
        browser.textContent = copy.browser;
        browser.hidden = /Chrome\//.test(navigator.userAgent);
        document.getElementById("review-image").textContent = sharing ? copy.share : copy.save;
        document.getElementById("review-replay").textContent = copy.replay;
        document.getElementById("review-video").textContent = !videoFile ? copy.make : canShare(videoFile) ? copy.shareVideo : copy.saveVideo;
        // Sharing has no "save to disk" on desktops, so offer that next to it.
        var keep = document.getElementById("review-save");
        keep.textContent = copy.saveVideo;
        keep.hidden = !videoFile || !canShare(videoFile);
        canvas.setAttribute("aria-label", data.username + ", " + copy.your + " " + data.year + ": " +
            num(round(data.seconds), 1) + " " + copy.hours + (series.length ? ", " + series[0].title : ""));
    }

    // Several reviews in a row can hit the request limit. Waiting beats a video without posters.
    async function fetchPoster(id) {
        for (var tries = 0; ; tries++) {
            var r = await fetch("/api/img/" + encodeURIComponent(id) + "?w=600");
            if (r.status !== 429 || tries === 3) return r;
            document.getElementById("review-hint").textContent = copy.waiting;
            await new Promise(function (done) { setTimeout(done, (Number(r.headers.get("Retry-After")) || 60) * 1000); });
        }
    }

    // Always resolves to a 2:3 canvas; a title without a poster gets a lettered one.
    function loadPoster(item) {
        return fetchPoster(item.poster_id).then(function (r) {
            // The server answers a missing poster with an SVG placeholder.
            return r.ok && !/svg/.test(r.headers.get("Content-Type")) ? r.blob().then(createImageBitmap) : null;
        }).catch(function () { return null; }).then(function (img) {
            var card = document.createElement("canvas"), main = ctx;
            card.width = 600;
            card.height = 900;
            ctx = card.getContext("2d");
            if (img) image(img, 0, 0, 600, 900);
            else {
                ctx.fillStyle = C[1];
                ctx.fillRect(0, 0, 600, 900);
                ctx.fillStyle = C[2];
                ctx.fillRect(0, 640, 600, 260);
                text(item.title, 300, 480, 170, { align: "center", max: 520, min: 0.3 });
            }
            ctx = main;
            return { image: card, texture: gl && gl.texture(card) };
        });
    }

    document.getElementById("review-lang").value = lang;
    document.getElementById("review-lang").addEventListener("change", function () {
        lang = this.value;
        copy = COPY[lang];
        videoFile = null;
        try { localStorage.setItem("empulse-review-lang", lang); } catch (e) { /* stays per page */ }
        stop();
        label();
        draw(STILL);
    });
    document.getElementById("review-year").addEventListener("change", function () {
        location.search = "?year=" + encodeURIComponent(this.value);
    });
    document.getElementById("review-image").addEventListener("click", shareImage);
    document.getElementById("review-video").addEventListener("click", makeVideo);
    document.getElementById("review-save").addEventListener("click", function () { save(videoFile); });
    document.getElementById("review-replay").addEventListener("click", playWithSound);

    label();
    setBusy(true);
    Promise.all([
        document.fonts.load("900 100px " + DISPLAY),
        document.fonts.load("700 40px " + TEXT)
    ]).catch(function () { /* the fallback fonts do */ }).then(async function () {
        seriesArt = await Promise.all(series.map(loadPoster));
        movieArt = await Promise.all(movies.map(loadPoster));
        setBusy(false);
        label();
        canvas.dataset.ready = "1";
        if (matchMedia("(prefers-reduced-motion: reduce)").matches) draw(STILL);
        else playSilent();
    });
})();
