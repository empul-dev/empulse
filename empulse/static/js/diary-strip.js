/* The diary: the film strip of all entries. Only the frames near its visible part exist. */
(function() {
    var NEXT_FRAME = 5, NEXT_DAY = 14, NEXT_MONTH = 40;
    var element = diaryParts.element, shortDate = diaryParts.shortDate, monthOf = diaryParts.monthOf;

    window.createDiaryStrip = function(root, place) {
        var strip = root.querySelector(".diary-strip"), film = strip.querySelector(".diary-film");
        var FRAME = parseFloat(getComputedStyle(strip).getPropertyValue("--frame"));
        var middles;  // of the frames, from the middle of the first one. An entry is in the middle when the strip is scrolled by this
        var frames = new Map();
        var target = null;  // where the strip is on its way to, while the stage already shows it
        var isOpen = false, isHeld = false, settleTimer;
        var wheel = null;  // which way it turns and the entry it started from, until the strip rests

        function clear() {
            frames.forEach(function(made) {
                diaryParts.cancelImage(made.querySelector("img"));
                made.remove();
            });
            frames.clear();
        }

        function layOut() {
            var x = 0;
            middles = place.entries.map(function(entry, position) {
                var before = place.entries[position - 1];
                if (before) x += FRAME + (before.day === entry.day ? NEXT_FRAME : monthOf(before) === monthOf(entry) ? NEXT_DAY : NEXT_MONTH);
                return x;
            });
            film.style.width = x + "px";
            clear();
        }

        function frame(position) {
            var entry = place.entries[position], before = place.entries[position - 1], title = place.titles[entry.title];
            var episodes = title.type === "Series" && diaryParts.episodesText(entry), isNewMonth = !before || monthOf(before) !== monthOf(entry);
            var made = element("button", "diary-frame", diaryParts.poster(title), episodes && element("i", "", episodes),
                (isNewMonth || before.day !== entry.day) && element("span", "",
                    isNewMonth && element("b", "", shortDate(entry.day, { month: "short" }) + " "),
                    shortDate(entry.day, { weekday: "short", day: "numeric" })));
            made.type = "button";
            made.tabIndex = -1;  // the arrow keys lead here
            made.setAttribute("aria-label", title.name + (episodes ? ", " + episodes : ""));
            made.classList.toggle("is-stopped", !entry.finished);
            made.style.left = middles[position] - FRAME / 2 + "px";
            made.addEventListener("click", function() { place.moveTo(position, "glide"); });
            return made;
        }

        // The first position whose middle is not before x
        function positionFrom(x) {
            var low = 0, high = middles.length;
            while (low < high) {
                var between = (low + high) >> 1;
                if (middles[between] < x) low = between + 1; else high = between;
            }
            return low;
        }

        function nearest(x) {
            var after = Math.min(positionFrom(x), middles.length - 1);
            return after && x - middles[after - 1] < middles[after] - x ? after - 1 : after;
        }

        function drawStrip() {
            var x = strip.scrollLeft, reach = strip.clientWidth;  // half a width more than visible on both sides
            var from = positionFrom(x - reach), to = positionFrom(x + reach);
            frames.forEach(function(made, position) {
                if (position >= from && position < to) return;
                diaryParts.cancelImage(made.querySelector("img"));
                made.remove();
                frames.delete(position);
            });
            for (var position = from; position < to; position++) {
                if (!frames.has(position)) {
                    frames.set(position, frame(position));
                    film.append(frames.get(position));
                }
                if (position === place.position) frames.get(position).setAttribute("aria-current", "true");
                else frames.get(position).removeAttribute("aria-current");
            }
        }

        function scrollToEntry(isSmooth) {
            var isMoving = isSmooth && !matchMedia("(prefers-reduced-motion: reduce)").matches;
            target = place.position;
            wheel = null;
            strip.scrollTo({ left: middles[target], behavior: isMoving ? "smooth" : "instant" });
            drawStrip();
            settleSoon();
        }

        // At rest, the entry of the stage is exactly in the middle
        function settleSoon() {
            clearTimeout(settleTimer);
            settleTimer = setTimeout(function() {
                var turned = wheel;
                target = wheel = null;
                if (place.position === null) return;
                // A slow turn does not get halfway to the next entry, but still means it. Not one there and back
                var away = strip.scrollLeft - middles[place.position], isSlow = turned && place.entry === turned.from && away * turned.step > 1;
                if (isSlow && place.entries[place.position + turned.step]) place.moveTo(place.position + turned.step, "glide");
                else if (!isHeld && Math.abs(away) > 1) scrollToEntry(true);
            }, 180);
        }

        strip.addEventListener("scroll", function() {
            if (!isOpen || place.position === null) return;
            var position = nearest(strip.scrollLeft);
            if (target === null && position !== place.position) place.moveTo(position, "scroll");
            drawStrip();
            settleSoon();
        });

        strip.addEventListener("wheel", function(e) {
            if (e.ctrlKey || place.position === null) return;
            var isSideways = Math.abs(e.deltaX) > Math.abs(e.deltaY);
            target = null;
            wheel = { step: Math.sign(isSideways ? e.deltaX : e.deltaY), from: wheel ? wheel.from : place.entry };
            settleSoon();
            if (isSideways) return;
            e.preventDefault();
            strip.scrollLeft += e.deltaY * (e.deltaMode === WheelEvent.DOM_DELTA_LINE ? 30 : 1);
        }, { passive: false });

        strip.addEventListener("touchstart", function(e) {
            target = wheel = null;
            isHeld = true;
            // On the frame itself: it can be gone from the strip when the finger leaves it
            ["touchend", "touchcancel"].forEach(function(end) {
                e.target.addEventListener(end, function() {
                    isHeld = false;
                    settleSoon();
                }, { once: true });
            });
        }, { passive: true });

        strip.addEventListener("pointerdown", function(e) {
            if (e.pointerType !== "mouse" || e.button) return;
            strip.scrollTo({ left: strip.scrollLeft, behavior: "instant" });  // it can still be on its way
            var startX = e.clientX, startLeft, isDragged = false;
            isHeld = true;
            wheel = null;
            function move(e) {
                if (!isDragged && Math.abs(e.clientX - startX) < 5) return;
                if (!isDragged) {
                    isDragged = true;
                    startLeft = strip.scrollLeft;  // only now, a stopped glide can report its place late
                }
                target = null;
                strip.scrollLeft = startLeft - (e.clientX - startX);
            }
            function end() {
                window.removeEventListener("pointermove", move);
                window.removeEventListener("pointerup", end);
                window.removeEventListener("pointercancel", end);
                isHeld = false;
                settleSoon();
                if (!isDragged) return;
                // The click that follows is not meant for a frame
                window.addEventListener("click", stop, true);
                setTimeout(function() { window.removeEventListener("click", stop, true); });
            }
            function stop(e) { e.stopPropagation(); }
            window.addEventListener("pointermove", move);
            window.addEventListener("pointerup", end);
            window.addEventListener("pointercancel", end);
        });

        new ResizeObserver(function() { if (isOpen) drawStrip(); }).observe(strip);

        place.onMove(function(how) {
            if (!isOpen) return;
            if (how === "filter") layOut();
            if (how === "scroll" || place.position === null) return drawStrip();
            scrollToEntry(how === "glide");
        });

        return {
            open: function() {
                isOpen = true;
                strip.hidden = false;
                layOut();
                if (place.position !== null) scrollToEntry(false);
            },
            close: function() {
                isOpen = isHeld = false;
                clearTimeout(settleTimer);
                target = wheel = null;
                strip.hidden = true;
                clear();
            },
            // Pairs of an entry and its poster. That of the entry it is at belongs to the stage
            posters: function() {
                return Array.from(frames).filter(function(pair) { return pair[0] !== place.position; }).map(function(pair) {
                    return [place.entries[pair[0]], pair[1].querySelector(".diary-poster")];
                });
            }
        };
    };
})();
