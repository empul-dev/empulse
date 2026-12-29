/* Year in review: one draw(t) renders the live animation, the image and every video frame.
   Scenes start on the bars of the soundtrack in review-audio.js. */
(function () {
    "use strict";

    var W = 1080, H = 1920, M = 84;
    // Scenes and beats are timed at 120 bpm; PACE stretches picture and sound together.
    var PACE = 1.2, BEAT = 0.5, BAR = 4 * BEAT;
    var DISPLAY = '"Big Shoulders Display", Impact, sans-serif';
    var TEXT = '"Hanken Grotesk", system-ui, sans-serif';

    // The colours follow the part of the day with the most play time: dark, two lights, highlight.
    var PALETTES = {
        night: ["#07061f", "#3a36ff", "#ff3f86", "#d2ff52"],
        dawn: ["#200a1c", "#ff4f64", "#ffae45", "#ffe7a3"],
        day: ["#02191f", "#0aa39a", "#ffc53a", "#eaffd9"],
        dusk: ["#1c060d", "#e02440", "#ff8a1c", "#ffd3de"]
    };
    // Where the sun or moon stands above the hours of its daypart.
    var SKIES = {
        night: { daypart: 0, x: 850, y: 760 },
        dawn: { daypart: 1, x: 260, y: 1090 },
        day: { daypart: 2, x: 426, y: 760 },
        dusk: { daypart: 3, x: 654, y: 960 }
    };
    // The rows of the countdown.
    var PLACE = { top: 540, height: function (rows) { return Math.min(330, 1300 / rows); } };
    var INK = "#ffffff", SOFT = "rgba(255,255,255,0.72)";

    window.reviewHours = function (seconds) {
        var h = seconds / 3600;
        return h < 10 ? Math.round(h * 10) / 10 : Math.round(h);
    };

    // Reviews with the same scenes share their music, which takes seconds to render.
    var soundtrack = { plan: "", audio: null };
    function renderedAudio(plan) {
        var key = JSON.stringify(plan);
        if (soundtrack.plan !== key) {
            soundtrack = { plan: key, audio: renderReviewAudio(plan, BEAT * PACE) };
            soundtrack.audio.catch(function () { soundtrack.plan = ""; });   // the next one tries again
        }
        return soundtrack.audio;
    }

    // Several reviews in a row can hit the request limit. Waiting beats a video without posters.
    async function patientFetch(url, onWait) {
        for (var tries = 0; ; tries++) {
            var r = await fetch(url);
            if (r.status !== 429 || tries === 3) return r;
            onWait();
            await new Promise(function (done) { setTimeout(done, (Number(r.headers.get("Retry-After")) || 60) * 1000); });
        }
    }

    window.loadReviewData = async function (userId, year, onWait) {
        var r = await patientFetch("/api/users/" + encodeURIComponent(userId) + "/review?year=" + year, onWait);
        if (!r.ok) throw new Error("Year in review: the server answered " + r.status);
        return r.json();
    };

    // One user's film. data comes from loadReviewData, copy from review-copy.js.
    window.createReviewFilm = function (canvas, data, copy) {
        var ctx = canvas.getContext("2d", { alpha: false });
        var part = data.daypart, C = PALETTES[part.name];
        var series = data.series;
        // Columns and rows of the wall of movies; with fewer than three there is no such scene.
        var grid = [[4, 3], [3, 3], [3, 2], [2, 2], [3, 1]].find(function (g) { return g[0] * g[1] <= data.movie_wall.length; });
        // Without that scene and without series, one movie is still the cover of the last card.
        var movies = data.movie_wall.slice(0, grid ? grid[0] * grid[1] : series.length ? 0 : 1);
        var fact = grid && data.movie_fact;
        var daysInYear = new Date(data.year, 1, 29).getMonth() === 1 ? 366 : 365;
        var gl = null;
        try { gl = createReviewGL(W, H, C, data.daily, daysInYear, SKIES[part.name]); } catch (e) { console.warn("Year in review without WebGL:", e); }
        var seriesArt = [], movieArt = [];   // { image, texture } for each title
        var frame = 0;

        // ---- Timing and text ----------------------------------------------------------------

        function clamp(x) { return Math.max(0, Math.min(1, x)); }
        function span(t, from, to) { return clamp((t - from) / (to - from)); }
        function ease(x) { return 1 - Math.pow(1 - clamp(x), 4); }
        function smooth(x) { x = clamp(x); return x * x * (3 - 2 * x); }
        function mix(a, b, x) { return a + (b - a) * x; }
        function named(name) { return name || copy.unknown; }   // the language can change while the film exists
        function plural(n, forms) { return forms[n === 1 ? 0 : 1]; }
        function pulse(t) {
            var bar = t / BAR, drums = (bar >= plan.hits[0] && bar < plan.calm) || (bar >= plan.finale && bar < plan.bars - 1);
            return drums ? Math.exp(-5 * (t / BEAT % 1)) : 0;
        }

        function font(size, opts) {
            ctx.font = (opts.body ? 700 : 900) + " " + size + "px " + (opts.body ? TEXT : DISPLAY);
        }
        // Draws one line, shrunk and if need be shortened to opts.max. opts.rise slides it out of its baseline.
        function text(str, x, y, size, opts) {
            // Safari caches a line first drawn fully transparent as empty and never shows it again.
            if (!ctx.globalAlpha) return size;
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
        // The two lines that make a title narrowest, or null for a single word.
        function halves(str) {
            var cuts = [];
            str.replace(/ /g, function (_, at) { cuts.push(at); });
            font(100, {});
            function width(p) { return Math.max(ctx.measureText(p[0]).width, ctx.measureText(p[1]).width); }
            return cuts.map(function (at) { return [str.slice(0, at), str.slice(at + 1)]; }).reduce(function (best, pair) {
                return best && width(best) <= width(pair) ? best : pair;
            }, null);
        }
        // A centred title; a long one takes two lines instead of becoming tiny. y is the last baseline.
        function title(str, y, size, rise) {
            var max = W - 2 * M, lines = fit(str, max, size) < size * 0.5 && halves(str);
            if (!lines) { text(str, W / 2, y, size, { align: "center", rise: rise }); return; }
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

        // Without WebGL one poster stands still in the middle.
        function flatPoster(art) { image(art.image, 230, 480, 620, 930); }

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
            var name = named(data.username), size = fit(name, W - 2 * M, 420), year = fit(String(data.year), W - 2 * M, 900);
            var base = H - 250;
            text(name, M, base - year * 0.8 - 230, size, { rise: span(t, 0.1, 0.8) });
            text(copy.your, M, base - year * 0.8 - 40, 170, { rise: span(t, 0.5, 1.2), color: C[3] });
            text(String(data.year), M, base, year, { rise: span(t, 1, 1.8) });
            if (data.server_name) text(copy.at(data.server_name), M, base + 100, 46, { body: true, color: SOFT, rise: span(t, 1.6, 2.2) });
        }

        function hours(t, beat) {
            var total = reviewHours(data.seconds), run = ease(t / 2);
            field("TUNNEL", t, beat, run + t * 0.12);
            var shown = copy.num(total < 10 ? Math.round(total * run * 10) / 10 : Math.round(total * run), 1);
            var size = fit(copy.num(total, 1), W - 2 * M, 760), grow = 1 + 0.06 * Math.exp(-6 * Math.max(0, t - 1.5)) * (t > 1.5 ? 1 : 0);
            text(copy.watched, W / 2, 330, 50, { align: "center", body: true, rise: span(t, 0.1, 0.7) });
            ctx.save();
            ctx.translate(W / 2, H / 2);
            ctx.scale(grow, grow);
            text(shown, 0, size * 0.36, size, { align: "center" });
            ctx.restore();
            text(total === 1 ? copy.hour : copy.hours, W / 2, H / 2 + size * 0.36 + 190, 190, { align: "center", color: C[3], rise: span(t, 0.4, 1) });
            if (data.seconds >= 172800) {
                text(copy.days(copy.num(data.seconds / 86400, 1)), W / 2, 1620, 56, { align: "center", body: true, rise: span(t, 2, 2.6) });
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
            if (data.longest_streak > 1) text(copy.streak(copy.num(data.longest_streak)), M, 1690, 58, { body: true, color: C[3], rise: span(t, 2.2, 2.8) });
        }

        // Counts down to the second place, one series every second beat; the next scene tells the first.
        function countdown(t) {
            ctx.fillStyle = C[3];
            ctx.fillRect(0, 0, W, H);
            text(copy.series, M, 230, 56, { body: true, color: C[0], rise: span(t, 0, 0.5) });
            text("Top " + series.length, M, 440, 240, { color: C[0], rise: span(t, 0.1, 0.6) });
            var tall = PLACE.height(series.length), high = tall - 26, wide = high * 2 / 3, left = M + 150;
            series.forEach(function (item, i) {
                var y = PLACE.top + i * tall, open = i > 0, size = Math.min(96, tall * 0.36);
                // Last place first, the question mark at the end.
                var show = span(t, (series.length - 1 - i) + 0.5, (series.length - 1 - i) + 1);
                ctx.globalAlpha = 0.13 * span(t, 0.1, 0.5);
                text(String(i + 1), M, y + high / 2 + 62, 180, { color: C[0] });
                ctx.globalAlpha = 1;
                if (!show) return;
                ctx.save();
                ctx.translate((1 - ease(show)) * W, 0);
                if (!open) {
                    ctx.fillStyle = C[0];
                    ctx.fillRect(0, y - 13, W, tall);
                }
                text(String(i + 1), M, y + high / 2 + 62, 180, { color: open ? C[0] : C[3] });
                if (open) image(seriesArt[i].image, left, y, wide, high);
                else {
                    ctx.fillStyle = C[1];
                    ctx.fillRect(left, y, wide, high);
                    text("?", left + wide / 2, y + high / 2 + 62, 180, { align: "center", color: C[3] });
                }
                var h = reviewHours(item.seconds), x = left + wide + 36;
                var mid = y + high / 2, max = W - M - x, lines = open && fit(item.title, max, size) < size * 0.7 && halves(item.title);
                if (lines) {
                    var small = Math.min(fit(lines[0], max, size * 0.7), fit(lines[1], max, size * 0.7));
                    lines.forEach(function (line, n) { text(line, x, mid + 14 - (1 - n) * small, small, { color: C[0], max: max }); });
                } else text(open ? item.title : copy.first, x, mid + (open ? 2 : size * 0.36), size, { color: open ? C[0] : INK, max: max });
                if (open) text(copy.inHours(copy.num(h, 1), h === 1), x, mid + (lines ? 72 : 62), 46, { body: true, color: C[0] });
                ctx.restore();
            });
        }

        function namesRecord() { return series.length > 0 && data.record.episodes > 2; }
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
            if (!drawn) flatPoster(seriesArt[0]);
            shadeTop(520);
            shadeBottom(H - 620, 620);
            text(copy.top, W / 2, 330, 170, { align: "center", rise: span(t, 0.1, 0.7), color: C[3] });
            title(top.title, 1590, 180, span(t, 1, 1.6));
            var h = reviewHours(top.seconds);
            text(copy.watchedEpisodes(top.episodes, copy.inHours(copy.num(h, 1), h === 1)), W / 2, 1685, 50, { align: "center", body: true, rise: span(t, 1.4, 2) });
            var record = data.record;
            if (namesRecord()) text(copy.record(record.episodes, record.title === top.title ? "" : record.title), W / 2, 1765, 50, { align: "center", body: true, color: C[3], rise: span(t, 2, 2.6) });
        }

        // The movies fly up into a wall like in a foyer, then the one with a story steps forward.
        function cinema(t, beat) {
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
            if (!drawn) flatPoster(movieArt[0]);
            shadeTop(560);
            shadeBottom(H - 760, 460);
            ctx.fillStyle = C[0] + "e6";
            ctx.fillRect(0, H - 300, W, 300);
            var line = copy.num(data.movie_count) + " " + plural(data.movie_count, copy.movies);
            text(line, W / 2, 300, fit(line, W - 2 * M, 230), { align: "center", color: C[3], rise: span(t, 0.1, 0.7) });
            text(copy.seen, W / 2, 380, 54, { align: "center", body: true, rise: span(t, 0.3, 0.9) });
            if (!fact) return;
            title(named(fact.movie), 1620, 160, span(t, 2.1, 2.7));
            text(copy.facts[fact.kind](fact.value), W / 2, 1715, 50, { align: "center", body: true, rise: span(t, 2.4, 3) });
        }

        // The day as a skyline: one tower per hour, from 5 in the morning to 5 at night.
        function daypart(t) {
            field("SKY", t, 0, ease(t / 2.4));
            var label = copy.dayparts[part.name], ground = 1500, step = (W - 2 * M) / 24;
            var peak = Math.max.apply(null, data.hourly) || 1, length = (part.end - part.start + 24) % 24;
            for (var i = 0; i < 24; i++) {
                var hour = (i + 5) % 24, mine = (hour - part.start + 24) % 24 < length;
                var tall = 26 + 520 * Math.pow(data.hourly[hour] / peak, 0.8), x = M + i * step;
                tall *= ease((t - 0.3 - i * 0.03) / 1.1);
                ctx.fillStyle = mine ? C[3] : C[0];
                ctx.fillRect(x, ground - tall, step - 5, tall);
                // Lights go on in the towers, always in the same windows.
                ctx.fillStyle = mine ? C[0] : C[2];
                for (var floor = 0; floor * 26 + 34 < tall; floor++) {
                    for (var side = 0; side < 2; side++) {
                        var chance = Math.sin(i * 91.7 + floor * 37.3 + side * 13.1) * 9301 % 1;
                        if (Math.abs(chance) < 0.62 * span(t, 0.9, 2.6)) ctx.fillRect(x + 6 + side * 13, ground - tall + 14 + floor * 26, 8, 12);
                    }
                }
            }
            ctx.fillStyle = C[0];
            ctx.fillRect(0, ground, W, H - ground);
            [6, 12, 18, 0].forEach(function (h) {
                text(String(h), M + ((h + 19) % 24 + 0.5) * step, ground + 52, 38, { align: "center", body: true, color: SOFT, rise: span(t, 0.6, 1.2) });
            });
            text(copy.type, W / 2, 210, 56, { align: "center", body: true, rise: span(t, 0.2, 0.8) });
            text(label, W / 2, 440, fit(label, W - 2 * M, 250), { align: "center", color: C[3], rise: span(t, 0.5, 1.2) });
            text(copy.share(part), W / 2, 530, 48, { align: "center", body: true, rise: span(t, 1.1, 1.7) });
            balanced(copy.lines[part.name], 820, 54).forEach(function (line, i) {
                text(line, W / 2, 1680 + i * 72, 54, { align: "center", body: true, rise: span(t, 1.7 + i * 0.15, 2.3 + i * 0.15) });
            });
        }

        // The card that stays: also the shared image.
        function summary(t, beat) {
            field("SILK", t + 20, beat, 1);
            var year = String(data.year);
            font(200, {});
            var yearWidth = ctx.measureText(year).width;
            text(named(data.username), M, 300, 200, { max: W - 2 * M - yearWidth - 50, min: 0.22, rise: span(t, 0.05, 0.6) });
            text(year, W - M, 300, 200, { align: "right", color: C[3], rise: span(t, 0.15, 0.7) });

            var pop = ease(span(t, 0.2, 0.9)), swell = beat * 6;
            ctx.save();
            ctx.globalAlpha = pop;
            var cover = seriesArt[0] || movieArt[0];
            if (cover) image(cover.image, M - swell, 380 + (1 - pop) * 120 - swell * 1.5, 440 + swell * 2, 660 + swell * 3);
            ctx.restore();
            var total = reviewHours(data.seconds);
            [
                [total, total === 1 ? copy.hour : copy.hours],
                [data.movie_count, plural(data.movie_count, copy.movies)],
                [data.episodes, plural(data.episodes, copy.episodes)],
                [data.longest_streak, plural(data.longest_streak, copy.inRow)]
            ].filter(function (stat) { return stat[0]; }).forEach(function (stat, i) {
                var y = 482 + i * 172, rise = span(t, 0.3 + i * 0.1, 0.9 + i * 0.1);
                text(copy.num(stat[0], 1), 580, y, 132, { rise: rise, max: W - M - 580 });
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
                text(named(fact.movie), M, y + 100, 84, { color: C[3], rise: span(t, 1.05, 1.65), min: 0.62 });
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
            text(copy.dayparts[part.name], M, 1790, 46, { body: true, rise: span(t, 1.2, 1.8), max: 420 });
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
        if (series.length > 1) {
            scene(series.length > 3 ? 3 : 2, countdown, 0, H);
            // The number one opens out of its question mark.
            plan.hits.push(scene(2, winner, M + 240, PLACE.top + PLACE.height(series.length) / 2));
        } else if (series.length) plan.hits.push(scene(2, winner, W / 2, H * 0.45));
        if (grid) plan.hits.push(scene(2, cinema, W / 2, H * 0.45));
        plan.calm = scene(2, daypart, W / 2, H * 0.53);
        plan.finale = scene(3, summary, W / 2, H * 0.4);
        plan.bars = bars;

        var END = bars * BAR, LENGTH = END * PACE, STILL = (END - 2.5) * PACE;

        // ---- Posters ------------------------------------------------------------------------

        // Always resolves to a 2:3 canvas; a title without a poster gets a lettered one.
        function loadPoster(item, onWait) {
            return patientFetch("/api/img/" + encodeURIComponent(item.poster_id) + "?w=600", onWait).then(function (r) {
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
                    if (item.title) text(item.title, 300, 480, 170, { align: "center", max: 520, min: 0.3 });
                }
                ctx = main;
                return { image: card, texture: gl && gl.texture(card) };
            });
        }

        return {
            length: LENGTH,
            titles: series.concat(namesRecord() ? data.record : [], movies),   // everything it names or shows
            still: STILL,   // the moment that shows the whole card
            draw: draw,
            translate: function (next) { copy = next; },
            audio: function () { return renderedAudio(plan); },

            // Fonts and posters; onWait is called when the server asks for patience.
            load: async function (onWait) {
                var letters = JSON.stringify(data);   // names can need more than the basic Latin letters
                await Promise.all([
                    document.fonts.load("900 100px " + DISPLAY, letters),
                    document.fonts.load("700 40px " + TEXT, letters)
                ]).catch(function () { /* the fallback fonts do */ });
                seriesArt = await Promise.all(series.map(function (item) { return loadPoster(item, onWait); }));
                movieArt = await Promise.all(movies.map(function (item) { return loadPoster(item, onWait); }));
            },

            // Draws in real time until the end; clock returns seconds.
            play: function (clock, done) {
                cancelAnimationFrame(frame);
                (function tick() {
                    var t = clock();
                    draw(t);
                    if (t < LENGTH) frame = requestAnimationFrame(tick);
                    else if (done) done();
                })();
            },
            stop: function () { cancelAnimationFrame(frame); },
            // Browsers keep only a few WebGL contexts, so a film gives its own back.
            close: function () {
                cancelAnimationFrame(frame);
                if (gl) gl.close();
            }
        };
    };
})();
