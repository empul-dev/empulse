// === Texts: the same as t() and tn() in i18n.py. base.html loads the translations, English has none ===
function t(text, values) {
    var found = (window.EMPULSE_TEXTS || {})[text] || text;
    return values ? found.replace(/%\((\w+)\)s/g, function(_, name) { return values[name]; }) : found;
}

function tn(one, many, count) {
    var forms = (window.EMPULSE_TEXTS || {})[one] || [one, many];
    return (forms[window.EMPULSE_PLURAL ? window.EMPULSE_PLURAL(count) : +(count !== 1)] || many).replace("%(num)s", window.empulseFormat.number(count));
}

// === Display format helpers (reads from window.EMPULSE_DISPLAY) ===
(function() {
    var D = window.EMPULSE_DISPLAY || {};

    function formatDateShort(isoDate) {
        // isoDate is "YYYY-MM-DD" — extract month/day and reformat
        if (!isoDate || isoDate.length < 10) return isoDate || '';
        var m = isoDate.slice(5, 7);
        var d = isoDate.slice(8, 10);
        var fmt = D.date_format || 'YYYY-MM-DD';
        if (fmt === 'DD.MM.YYYY') return d + '.' + m + '.';
        if (fmt === 'DD/MM/YYYY') return d + '/' + m;
        if (fmt === 'MM/DD/YYYY') return m + '/' + d;
        return m + '-' + d;
    }

    // With the year, for charts that cover more than one
    function formatDate(isoDate) {
        var short = formatDateShort(isoDate), year = isoDate.slice(0, 4);
        if (short.slice(-1) === '.') return short + year;
        return short.indexOf('/') > 0 ? short + '/' + year : year + '-' + short;
    }

    function formatHourLabel(hour) {
        if (D.time_format === '12h') {
            if (hour === 0) return '12AM';
            if (hour < 12) return hour + 'AM';
            if (hour === 12) return '12PM';
            return (hour - 12) + 'PM';
        }
        return (hour < 10 ? '0' : '') + hour + ':00';
    }

    function getDowLabels(short) {
        var monday = (D.week_start || 'monday') === 'monday';
        var name = new Intl.DateTimeFormat(document.documentElement.lang, { weekday: 'short' });
        return [0, 1, 2, 3, 4, 5, 6].map(function(i) {
            var label = name.format(new Date(2026, 1, i + (monday ? 2 : 1)));  // February 1 is a Sunday
            return short ? label.slice(0, 2) : label;
        });
    }

    function getDowOrder() {
        // SQLite %w: 0=Sun, 1=Mon, ..., 6=Sat
        if ((D.week_start || 'monday') === 'monday') {
            return [1, 2, 3, 4, 5, 6, 0];
        }
        return [0, 1, 2, 3, 4, 5, 6];
    }

    // Kept, because creating one takes much longer than using it
    var monthName, numberFormat;

    // "2026-02" as "Feb 26"
    function formatMonth(isoMonth) {
        monthName = monthName || new Intl.DateTimeFormat(document.documentElement.lang, { month: 'short' });
        return monthName.format(new Date(+isoMonth.slice(0, 4), isoMonth.slice(5, 7) - 1)) + ' ' + isoMonth.slice(2, 4);
    }

    // 1,234.5, or 1.234,5 in German
    function number(value) {
        numberFormat = numberFormat || new Intl.NumberFormat(document.documentElement.lang);
        return numberFormat.format(value);
    }

    window.empulseFormat = {
        number: number,
        playCount: function(count) { return tn('%(num)s play', '%(num)s plays', count); },
        formatMonth: formatMonth,
        formatDateShort: formatDateShort,
        formatDate: formatDate,
        formatHourLabel: formatHourLabel,
        getDowLabels: getDowLabels,
        getDowOrder: getDowOrder
    };
})();

// The dialog "Language & formats" of the user menu
(function() {
    var opener = document.querySelector(".nav-display-choice"), dialog = null;
    if (!opener) return;

    // Loaded each time, so that no page has to bring it along and it shows what is saved
    opener.addEventListener("click", function() {
        opener.closest(".nav-user").classList.remove("open");
        document.querySelector(".nav-user-btn").focus();  // the dialog gives it back there, not to the hidden entry
        fetch("/api/display-choice").then(function(answer) {
            if (answer.redirected) return location.reload();  // signed out
            if (!answer.ok) throw new Error();
            return answer.text().then(show);
        }).catch(function() { alert(t("Could not be loaded. Try again.")); });
    });

    function show(html) {
        if (dialog) dialog.remove();
        document.body.insertAdjacentHTML("beforeend", html);
        dialog = document.getElementById("display-choice");
        connect(dialog.querySelector("form"));
        dialog.showModal();
    }

    function connect(form) {
        var problem = form.querySelector("[role=alert]");

        // What someone gets without a choice can depend on the language
        function showDefaults() {
            var labels = form.elements.language.selectedOptions[0].dataset;
            Object.keys(labels).forEach(function(name) { form.elements[name].options[0].text = labels[name]; });
        }

        form.elements.language.addEventListener("change", showDefaults);
        form.querySelector("[data-close]").addEventListener("click", function() { dialog.close(); });
        form.addEventListener("submit", function(e) {
            e.preventDefault();
            fetch("/api/display-choice", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(Object.fromEntries(new FormData(form)))
            }).then(function(answer) {
                if (!answer.ok) throw new Error();
                location.reload();
            }).catch(function() { problem.hidden = false; });
        });
    }
})();

// Browser WebSocket for push updates
(function() {
    let ws;
    let reconnectTimer;

    function connect() {
        const proto = location.protocol === "https:" ? "wss:" : "ws:";
        ws = new WebSocket(proto + "//" + location.host + "/ws");

        ws.onmessage = function(e) {
            const msg = JSON.parse(e.data);
            if (msg.type === "refresh" && msg.target) {
                document.body.dispatchEvent(
                    new Event("refresh-" + msg.target)
                );
            }
        };

        ws.onclose = function(e) {
            clearTimeout(reconnectTimer);
            if (e.code === 1008) {  // the session ended
                location.reload();
                return;
            }
            reconnectTimer = setTimeout(connect, 3000);
        };

        ws.onerror = function() {
            ws.close();
        };
    }

    connect();
})();

// Stat card: hover over list items swaps poster + blur background
function initStatCards() {
    function iconSvg(kind) {
        switch (kind) {
            case "Movie":
            case "movie":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M4 5h16a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1zm0 3h16V6H4v2zm3 0V6H5v2h2zm4 0V6H9v2h2zm4 0V6h-2v2h2zm4 0V6h-2v2h2z"/></svg>';
            case "Episode":
            case "episode":
            case "tv":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 17H3a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h18a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2zM8 21h8v-2H8v2z"/></svg>';
            case "Audio":
            case "audio":
            case "music":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M12 3v10.55A4 4 0 1 0 14 17V7h6V3h-8z"/></svg>';
            case "browser":
            case "web":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M4 4h16a2 2 0 0 1 2 2v3H2V6a2 2 0 0 1 2-2zm-2 7h20v7a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2v-7zm3 2v5h14v-5H5z"/></svg>';
            case "mobile":
            case "ios":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M7 2h10a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zm5 18a1.25 1.25 0 1 0 0-2.5A1.25 1.25 0 0 0 12 20z"/></svg>';
            case "desktop":
            case "platform":
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M21 3H3a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h7l-2 3v1h8v-1l-2-3h7a2 2 0 0 0 2-2V5a2 2 0 0 0-2-2z"/></svg>';
            default:
                return '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M4 6H2v14c0 1.1.9 2 2 2h14v-2H4V6zm16-4H8c-1.1 0-2 .9-2 2v12c0 1.1.9 2 2 2h12c1.1 0 2-.9 2-2V4c0-1.1-.9-2-2-2zm0 14H8V4h12v12z"/></svg>';
        }
    }

    function iconKind(raw) {
        var v = (raw || "").toLowerCase();
        if (v.indexOf("movie") !== -1) return "movie";
        if (v.indexOf("episode") !== -1 || v.indexOf("tv") !== -1 || v.indexOf("show") !== -1) return "tv";
        if (v.indexOf("audio") !== -1 || v.indexOf("music") !== -1) return "music";
        if (v.indexOf("ios") !== -1 || v.indexOf("iphone") !== -1 || v.indexOf("ipad") !== -1 || v.indexOf("android") !== -1) return "mobile";
        if (v.indexOf("web") !== -1 || v.indexOf("chrome") !== -1 || v.indexOf("firefox") !== -1 || v.indexOf("safari") !== -1 || v.indexOf("edge") !== -1) return "browser";
        if (v.indexOf("lg") !== -1 || v.indexOf("samsung") !== -1 || v.indexOf("roku") !== -1 || v.indexOf("apple tv") !== -1 || v.indexOf("macos") !== -1 || v.indexOf("windows") !== -1 || v.indexOf("desktop") !== -1) return "desktop";
        return v || "platform";
    }

    document.querySelectorAll(".stat-card").forEach(function(card) {
        var posterWrap = card.querySelector(".stat-card-poster");
        var poster = posterWrap ? posterWrap.querySelector("img") : null;
        var fallback = posterWrap ? posterWrap.querySelector(".poster-fallback") : null;
        var defaultSrc = poster ? poster.getAttribute("src") : "";
        var defaultTitle = fallback ? fallback.textContent : "";
        var hasBg = "bg" in card.dataset;
        var defaultBg = card.dataset.bg || "";
        var defaultIcon = posterWrap && posterWrap.classList.contains("stat-card-icon")
            ? posterWrap.innerHTML
            : "";

        // A title whose server is closed to the user has no poster, only the letters behind it
        function showPoster(src, title) {
            if (src) {
                poster = poster || new Image();
                poster.src = src;
                if (!poster.parentNode) posterWrap.prepend(poster);
            } else if (poster) {
                poster.remove();
            }
            if (fallback) fallback.textContent = title;
        }

        function showBg(src) {
            if (hasBg) card.style.setProperty("--hover-bg", src ? "url(" + src + ")" : "none");
        }

        showBg(defaultBg);

        card.querySelectorAll("li").forEach(function(li) {
            li.addEventListener("mouseenter", function() {
                if ("img" in li.dataset) {
                    showPoster(li.dataset.img, li.dataset.title);
                    showBg(li.dataset.img);
                    if (hasBg) card.classList.add("is-hovered");
                }
                if (li.dataset.icon && posterWrap && posterWrap.classList.contains("stat-card-icon")) {
                    posterWrap.innerHTML = iconSvg(iconKind(li.dataset.icon));
                }
            });
        });

        card.querySelectorAll("li[data-href]").forEach(function(li) {
            li.style.cursor = "pointer";
            li.addEventListener("click", function() {
                window.location.href = li.dataset.href;
            });
        });

        card.addEventListener("mouseleave", function() {
            if (fallback) showPoster(defaultSrc, defaultTitle);
            showBg(defaultBg);
            card.classList.remove("is-hovered");
            if (posterWrap && posterWrap.classList.contains("stat-card-icon")) {
                posterWrap.innerHTML = defaultIcon;
            }
        });
    });

    // Click navigation for cards WITHOUT data-bg (users, libraries, platforms)
    document.querySelectorAll(".stat-card:not([data-bg]) li[data-href]").forEach(function(li) {
        li.style.cursor = "pointer";
        li.addEventListener("click", function() {
            window.location.href = li.dataset.href;
        });
    });

    // Now-playing cards: just set the blur bg
    document.querySelectorAll(".now-playing-card[data-bg]").forEach(function(card) {
        card.style.setProperty("--hover-bg", "url(" + card.dataset.bg + ")");
    });
}

initStatCards();
document.body.addEventListener("htmx:afterSwap", initStatCards);

// Prevent now-playing cards from re-animating on HTMX poll refreshes
(function() {
    var np = document.getElementById("now-playing");
    if (!np) return;
    np.addEventListener("htmx:afterSettle", function() {
        np.classList.add("no-entrance");
    });
})();

// HTMX 401 handling for auth
document.body.addEventListener("htmx:responseError", function(evt) {
    if (evt.detail.xhr && evt.detail.xhr.status === 401) {
        window.location.href = "/login";
    }
});

// === Chart.js ===
(function() {
    var chartDaily = null, chartType = null, chartPlatform = null;

    var COLORS = [
        "#52b54b", "#4db6ac", "#7e57c2", "#d4a76a",
        "#26a69a", "#e57373", "#5c6bc0", "#8bc34a"
    ];

    var TYPE_COLORS = {
        Movie:   "#52b54b",
        Episode: "#4db6ac",
        Audio:   "#7e57c2",
        Other:   "#78909c"
    };

    // The same as TYPE_LABELS in formatting.py
    var TYPE_LABELS = { Movie: t("Movies"), Episode: t("TV Shows"), Audio: t("Music"), TvChannel: t("Live TV"), MusicVideo: t("MusicVideo") };

    function typeColor(type) { return TYPE_COLORS[type] || TYPE_COLORS.Other; }

    function typeLabel(type) { return TYPE_LABELS[type] || type || t("Other"); }

    function getCSS(prop) {
        return getComputedStyle(document.documentElement).getPropertyValue(prop).trim();
    }

    function setupDefaults() {
        var textMuted = getCSS("--text-muted") || "#666";
        var border = getCSS("--border") || "#2a2a2a";
        Chart.defaults.locale = document.documentElement.lang;
        Chart.defaults.color = textMuted;
        Chart.defaults.borderColor = border;
        Chart.defaults.font.family = "'Source Sans 3', system-ui, sans-serif";
        Chart.defaults.font.size = 11;
        Chart.defaults.plugins.legend.display = false;
        // Hide hard axis border lines — grid lines are enough
        Chart.defaults.scale = Chart.defaults.scale || {};
        Chart.defaults.scale.border = { display: false };
    }

    // Normalize a days input to what the server uses (1-365, default 30) and show it.
    function clampDays(input) {
        var days = Math.min(365, Math.max(1, parseInt(input.value, 10) || 30));
        input.value = days;
        return days;
    }

    // The period of a page with charts is in its address, so that it is still chosen after going back
    function restoreDays(input) {
        var days = new URLSearchParams(location.search).get("days");
        if (days) input.value = days;
    }

    function keepDays(input) {
        var days = clampDays(input), address = new URL(location.href);
        if (days === +input.defaultValue) address.searchParams.delete("days");
        else address.searchParams.set("days", days);
        history.replaceState(history.state, "", address);
        return days;
    }

    function getDays() {
        var input = document.getElementById("days-input");
        return input ? clampDays(input) : 30;
    }

    function getMetric() {
        var active = document.querySelector("#metric-toggle .toggle-btn.active");
        return active ? (active.dataset.value || "plays") : "plays";
    }

    function isDuration() { return getMetric() === "duration"; }

    function toHours(seconds) { return Math.round((seconds || 0) / 360) / 10; }

    function pickValue(d) {
        return isDuration() ? toHours(d.total_duration) : d.plays;
    }

    function metricLabel() { return isDuration() ? t("Hours") : t("Plays"); }

    function destroyChart(chart) {
        if (chart) chart.destroy();
        return null;
    }

    function loadCharts() {
        var dailyEl = document.getElementById("chart-daily");
        var typeEl = document.getElementById("chart-type");
        var platformEl = document.getElementById("chart-platform");
        if (!dailyEl) return; // not on dashboard

        setupDefaults();
        var days = getDays();
        var accent = getCSS("--accent") || "#52b54b";
        var label = metricLabel();

        // Daily plays
        fetch("/api/charts/daily-plays?days=" + days)
            .then(function(r) { return r.json(); })
            .then(function(data) {
                chartDaily = destroyChart(chartDaily);
                var ctx = dailyEl.getContext("2d");
                var grad = ctx.createLinearGradient(0, 0, 0, dailyEl.parentElement.clientHeight || 200);
                grad.addColorStop(0, "rgba(82, 181, 75, 0.7)");
                grad.addColorStop(1, "rgba(82, 181, 75, 0.05)");
                chartDaily = new Chart(dailyEl, {
                    type: "line",
                    data: {
                        labels: data.map(function(d) { return window.empulseFormat.formatDateShort(d.date); }),
                        datasets: [{
                            label: label,
                            data: data.map(pickValue),
                            borderColor: accent,
                            backgroundColor: grad,
                            fill: true,
                            tension: 0.3,
                            pointRadius: 2
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        scales: {
                            y: { beginAtZero: true, ticks: { precision: isDuration() ? 1 : 0 } }
                        }
                    }
                });
            });

        // Plays by type
        fetch("/api/charts/plays-by-type?days=" + days)
            .then(function(r) { return r.json(); })
            .then(function(data) {
                chartType = destroyChart(chartType);
                chartType = new Chart(typeEl, {
                    type: "doughnut",
                    data: {
                        labels: data.map(function(d) { return typeLabel(d.item_type); }),
                        datasets: [{
                            data: data.map(pickValue),
                            backgroundColor: data.map(function(d) { return typeColor(d.item_type); })
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        plugins: { legend: { display: true, position: "right", labels: { boxWidth: 12 } } }
                    }
                });
            });

        // Plays by platform
        fetch("/api/charts/plays-by-platform?days=" + days)
            .then(function(r) { return r.json(); })
            .then(function(data) {
                chartPlatform = destroyChart(chartPlatform);
                chartPlatform = new Chart(platformEl, {
                    type: "bar",
                    data: {
                        labels: data.map(function(d) { return d.client; }),
                        datasets: [{
                            label: label,
                            data: data.map(pickValue),
                            backgroundColor: COLORS.slice(0, data.length)
                        }]
                    },
                    options: {
                        responsive: true,
                        maintainAspectRatio: false,
                        indexAxis: "y",
                        scales: {
                            x: { beginAtZero: true, ticks: { precision: isDuration() ? 1 : 0 } }
                        }
                    }
                });
            });
    }

    // The look of the charts on the Graphs page, for other pages too
    // Soften hex color to ~70% opacity for bar fills (matches gradient feel)
    function soften(hex) {
        var r = parseInt(hex.slice(1,3), 16);
        var g = parseInt(hex.slice(3,5), 16);
        var b = parseInt(hex.slice(5,7), 16);
        return 'rgba(' + r + ',' + g + ',' + b + ',0.7)';
    }

    // Shared tooltip config for consistent look
    function tooltipConfig() {
        return {
            backgroundColor: 'rgba(28, 28, 30, 0.95)',
            titleColor: '#e0e0e0',
            bodyColor: '#ccc',
            borderColor: 'rgba(82, 181, 75, 0.3)',
            borderWidth: 1,
            cornerRadius: 6,
            padding: 10,
            titleFont: { family: "'DM Sans', sans-serif", weight: '600', size: 12 },
            bodyFont: { family: "'Source Sans 3', sans-serif", size: 12 },
            displayColors: true,
            boxPadding: 4
        };
    }

    // Whether the last pointer was a finger, also on a computer that has a mouse as well
    var isTouching = matchMedia('(hover: none)').matches;
    var isTyping = false;  // whether the keyboard chose the part of a chart
    var tapped = null;  // the chart and the part of it that a tap has chosen
    function keyOf(part) { return part && part.datasetIndex + '|' + part.index; }
    ['pointerdown', 'pointermove'].forEach(function(type) {
        document.addEventListener(type, function(event) { isTouching = event.pointerType === 'touch'; isTyping = false; }, { capture: true, passive: true });
    });
    document.addEventListener('pointerdown', function(event) {
        // Before the chart reacts: its tooltip is gone or elsewhere if the finger has moved since
        if (tapped && (event.target !== tapped.chart.canvas || keyOf(tapped.chart.tooltip.getActiveElements()[0]) !== tapped.key)) {
            tapped = null;
        }
    }, { capture: true, passive: true });

    var MOST_DEVICES = 5;  // in a tooltip, which must fit into the chart

    // The chart cuts off what is wider than itself, so a long name gets shorter and its plays stay
    function fitLine(chart, name, plays) {
        var font = tooltipConfig().bodyFont, room = chart.width - 50;  // the padding and the coloured box
        chart.ctx.save();
        chart.ctx.font = font.size + 'px ' + font.family;
        var line = name + plays;
        while (name && chart.ctx.measureText(line).width > room) {
            name = name.slice(0, -1);
            line = name.trimEnd() + '…' + plays;
        }
        chart.ctx.restore();
        return line;
    }

    // Tooltip of a segment: its plays, and the devices they were on. Admins also see whose
    function deviceTooltip(devicesOf, showApp) {
        return Object.assign({}, tooltipConfig(), {
            footerColor: '#999',
            footerFont: { family: "'Source Sans 3', sans-serif", weight: '400', size: 11 },
            callbacks: {
                footer: function() {
                    if (isTyping) return t('Arrow keys to choose, Enter to see the plays');
                    return isTouching ? t('Tap again to see the plays') : t('Click to see the plays');
                },
                label: function(ctx) { return ctx.dataset.label + ': ' + ctx.formattedValue; },
                afterLabel: function(ctx) {
                    var devices = devicesOf(ctx);
                    // A single one more takes no more space than the line that tells of it
                    var shown = devices.length > MOST_DEVICES + 1 ? devices.slice(0, MOST_DEVICES) : devices;
                    var lines = shown.map(function(device) {
                        var name = device.name || t('Unknown device');
                        if (showApp && device.client && device.client !== device.name) name += ' · ' + device.client;
                        if ('user' in device) name = (device.user || t('Unknown')) + ' · ' + name;
                        return fitLine(ctx.chart, name, ': ' + window.empulseFormat.number(device.plays));
                    });
                    var more = devices.length - shown.length;
                    if (more) lines.push(tn('%(num)s more', '%(num)s more', more));
                    return lines;
                }
            }
        });
    }

    // A click on a part of a chart opens its plays in the history. *filtersOf* gets the data set and
    // the position. On a touchscreen the first tap only shows the tooltip.
    function opensHistory(filtersOf) {
        return {
            onHover: function(event, parts, chart) { chart.canvas.style.cursor = parts.length ? 'pointer' : ''; },
            onClick: function(event, parts, chart) {
                if (!parts.length) { tapped = null; return; }
                var key = keyOf(parts[0]);
                if (isTouching && !isTyping && !(tapped && tapped.chart === chart && tapped.key === key)) {
                    tapped = { chart: chart, key: key };
                    return;
                }
                var params = new URLSearchParams({ counted: 1 });  // as the charts do
                var filters = filtersOf(parts[0].datasetIndex, parts[0].index);
                Object.keys(filters).forEach(function(name) {
                    [].concat(filters[name]).forEach(function(value) { params.append(name, value); });
                });
                location.href = '/history?' + params;
            }
        };
    }

    // Lets the keyboard choose the parts of a chart with opensHistory, as a pointer does. Call it for
    // every new chart, the canvas keeps its listeners.
    function reachByKeyboard(chart) {
        var canvas = chart.canvas, isNew = !canvas.hasAttribute('tabindex');
        canvas.tabIndex = 0;
        canvas.setAttribute('role', 'application');  // or screen readers keep the arrow keys for themselves
        if (!isNew) return;

        var spoken = document.getElementById('chart-part');
        if (!spoken) {
            spoken = document.createElement('div');
            spoken.id = 'chart-part';
            spoken.className = 'visually-hidden';
            spoken.setAttribute('aria-live', 'polite');
            document.body.appendChild(spoken);
        }

        function choose(chart, part) {
            var parts = part ? [part] : [], centre = part && chart.getDatasetMeta(part.datasetIndex).data[part.index].getCenterPoint();
            if (part) isTyping = true;
            chart.setActiveElements(parts);
            chart.tooltip.setActiveElements(parts, centre || { x: 0, y: 0 });
            chart.render();
            spoken.textContent = part ? [].concat(
                chart.tooltip.title, chart.tooltip.body[0].lines, chart.tooltip.body[0].after, chart.tooltip.footer).join(', ') : '';
        }

        // The data sets with plays at a position
        function setsAt(chart, index) {
            return chart.data.datasets.map(function(_, set) { return set; }).filter(function(set) {
                return chart.isDatasetVisible(set) && chart.data.datasets[set].data[index];
            });
        }

        // The next part in a direction: along the bars, or within a bar
        function next(chart, part, alongBars, step) {
            if (!alongBars) {
                var sets = setsAt(chart, part.index), set = sets[sets.indexOf(part.datasetIndex) + step];
                return set === undefined ? part : { datasetIndex: set, index: part.index };
            }
            for (var index = part.index + step; index >= 0 && index < chart.data.labels.length; index += step) {
                var found = setsAt(chart, index);
                if (!found.length) continue;
                found.sort(function(a, b) { return Math.abs(a - part.datasetIndex) - Math.abs(b - part.datasetIndex); });
                return { datasetIndex: found[0], index: index };
            }
            return part;
        }

        function first(chart) { return next(chart, { datasetIndex: 0, index: -1 }, true, 1); }

        canvas.addEventListener('focus', function() {
            var chart = Chart.getChart(canvas);
            if (!chart || !canvas.matches(':focus-visible')) return;
            var part = first(chart);
            if (part.index >= 0) choose(chart, part);
        });
        canvas.addEventListener('blur', function() {
            var chart = Chart.getChart(canvas);
            if (chart && spoken.textContent) choose(chart, null);  // also if the mouse has moved since
        });
        canvas.addEventListener('keydown', function(event) {
            var chart = Chart.getChart(canvas);
            if (!chart || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
            var part = chart.tooltip.getActiveElements()[0];
            if (event.key === 'Enter') {
                isTyping = true;
                if (part) chart.options.onClick(event, [part], chart);
                return;
            }
            var step = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -1, ArrowDown: 1 }[event.key];
            if (!step) return;
            event.preventDefault();
            var isVertical = event.key === 'ArrowUp' || event.key === 'ArrowDown';
            var alongBars = isVertical === (chart.options.indexAxis === 'y');
            if (isVertical && !alongBars) step = -step;  // the data sets are stacked upwards
            var chosen = part ? next(chart, part, alongBars, step) : first(chart);
            if (chosen.index >= 0) choose(chart, chosen);
        });
    }

    // Common chart options
    function baseOpts(extra) {
        var opts = {
            responsive: true,
            maintainAspectRatio: false,
            animation: { duration: 400, easing: 'easeOutQuart' },
            interaction: { mode: 'nearest', intersect: true, axis: 'xy' },
            hover: { mode: 'nearest', intersect: true, axis: 'xy' },
            plugins: {
                tooltip: tooltipConfig(),
                legend: { display: false }
            }
        };
        if (extra) {
            for (var k in extra) {
                if (k === 'plugins') {
                    for (var pk in extra.plugins) opts.plugins[pk] = extra.plugins[pk];
                } else if (k === 'scales') {
                    opts.scales = extra.scales;
                } else {
                    opts[k] = extra[k];
                }
            }
        }
        return opts;
    }

    // precision: decimals on the value axis
    function barScales(stacked, precision) {
        var s = {
            x: { grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { maxRotation: 45 } },
            y: { beginAtZero: true, grid: { color: 'rgba(255,255,255,0.04)' }, ticks: { precision: precision || 0 } }
        };
        if (stacked) { s.x.stacked = true; s.y.stacked = true; }
        return s;
    }

    function legendOpts(pos) {
        return { display: true, position: pos || 'top', labels: { boxWidth: 12, padding: 12, font: { family: "'Source Sans 3', sans-serif", size: 11 } } };
    }

    // Expose for other pages
    window.empulseCharts = {
        COLORS: COLORS,
        typeColor: typeColor,
        typeLabel: typeLabel,
        setupDefaults: setupDefaults,
        destroyChart: destroyChart,
        getCSS: getCSS,
        clampDays: clampDays,
        restoreDays: restoreDays,
        keepDays: keepDays,
        soften: soften,
        tooltipConfig: tooltipConfig,
        deviceTooltip: deviceTooltip,
        opensHistory: opensHistory,
        reachByKeyboard: reachByKeyboard,
        baseOpts: baseOpts,
        barScales: barScales,
        legendOpts: legendOpts,
        reload: loadCharts
    };

    // Load charts when stats-cards swaps (initial load, days change, push update).
    // Also load once on DOMContentLoaded for pages without stats-cards (dashboard
    // always has stats-cards which triggers afterSwap on its hx-trigger="load").
    var chartsLoaded = false;
    document.body.addEventListener("htmx:afterSwap", function(e) {
        if (e.detail.target && e.detail.target.id === "stats-cards") {
            chartsLoaded = true;
            loadCharts();
        }
    });

    // Fallback: if no afterSwap fires within 2s (e.g. stats-cards not on page),
    // load charts once. On dashboard this won't double-fire because chartsLoaded guards it.
    setTimeout(function() {
        if (!chartsLoaded) loadCharts();
    }, 100);
})();

// Loads the page again if another server was chosen since, and tells whether it does
var followChosenServer = function() { return false; };

// The server chosen in the navigation is kept in a cookie, so every request sends it along
(function() {
    var select = document.querySelector(".nav-server select");
    if (!select) return;
    var shown = select.querySelector("option[selected]").value;

    // Not location.reload(), after which some browsers keep the old filters
    function load() { location.replace(location.pathname + location.search); }

    select.addEventListener("change", function() {
        fetch("/api/chosen-server" + (select.value ? "?server=" + select.value : ""), {method: "PUT"}).finally(load);
    });

    // Another tab, or the page someone returns from, can have changed it. The next request would follow it.
    followChosenServer = function() {
        var cookie = document.cookie.split("; ").find(function(c) { return c.indexOf(select.name + "=") === 0; });
        var chosen = cookie ? cookie.slice(select.name.length + 1) : "";
        var isOffered = Array.from(select.options).some(function(o) { return o.value === chosen; });
        if (!isOffered || chosen === shown) return false;
        load();
        return true;
    };
    window.addEventListener("pageshow", followChosenServer);
    window.addEventListener("focus", followChosenServer);
    document.body.addEventListener("htmx:beforeRequest", function(e) {  // a window beside the active one
        if (followChosenServer()) e.preventDefault();
    });
})();

// Close nav user dropdown when clicking outside
document.addEventListener('click', function(e) {
    var navUser = document.querySelector('.nav-user.open');
    if (navUser && !navUser.contains(e.target)) {
        navUser.classList.remove('open');
    }
});

// Theme toggle with sweep animation (View Transitions API)
function toggleTheme() {
    var html = document.documentElement;
    var current = html.getAttribute('data-theme');
    var next = current === 'light' ? 'dark' : 'light';

    // Get button position for sweep origin
    var btn = document.querySelector('.theme-toggle');
    var rect = btn ? btn.getBoundingClientRect() : { left: window.innerWidth - 48, top: 24, width: 24, height: 24 };
    var x = rect.left + rect.width / 2;
    var y = rect.top + rect.height / 2;
    html.style.setProperty('--sweep-x', x + 'px');
    html.style.setProperty('--sweep-y', y + 'px');

    function applyTheme() {
        html.setAttribute('data-theme', next);
        localStorage.setItem('empulse-theme', next);
        // Re-render charts so grid/text colors match new theme
        if (window.empulseCharts && window.empulseCharts.reload) {
            window.empulseCharts.reload();
        }
        document.dispatchEvent(new Event('empulse:theme'));
    }

    if (document.startViewTransition) {
        document.startViewTransition(applyTheme);
    } else {
        applyTheme();
    }
}
// Restore theme preference (localStorage → system preference → dark)
(function() {
    var saved = localStorage.getItem('empulse-theme');
    var theme = saved || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    document.documentElement.setAttribute('data-theme', theme);
})();

// "Added X ago" overlay for recently-added posters
(function() {
    function timeAgo(iso) {
        var diff = (Date.now() - new Date(iso).getTime()) / 1000;
        if (diff < 60) return t('Added just now');
        var m = Math.floor(diff / 60);
        if (m < 60) return tn('Added %(num)s minute ago', 'Added %(num)s minutes ago', m);
        var h = Math.floor(m / 60);
        if (h < 24) return tn('Added %(num)s hour ago', 'Added %(num)s hours ago', h);
        var d = Math.floor(h / 24);
        return tn('Added %(num)s day ago', 'Added %(num)s days ago', d);
    }

    function updateAll() {
        document.querySelectorAll('.recently-added-ago[data-added]').forEach(function(el) {
            el.textContent = timeAgo(el.dataset.added);
        });
    }

    updateAll();
    document.body.addEventListener('htmx:afterSwap', updateAll);
    setInterval(updateAll, 60000);
})();

// --- Session kill (event delegation) ---
document.addEventListener('click', function(e) {
    var btn = e.target.closest('.stop-session-btn');
    if (!btn) return;
    e.preventDefault();
    e.stopPropagation();
    var sessionKey = btn.dataset.sessionKey;
    if (!sessionKey) return;
    if (!confirm(t('Stop this stream?'))) return;
    btn.disabled = true;
    btn.style.opacity = '0.4';
    fetch('/api/sessions/' + encodeURIComponent(sessionKey) + '/stop', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin'
    }).then(function(r) {
        if (r.ok) {
            setTimeout(function() {
                document.body.dispatchEvent(new Event('refresh-now-playing'));
            }, 1500);
        } else {
            btn.disabled = false;
            btn.style.opacity = '';
            r.json().then(function(data) {
                alert(data.error || t('Failed to stop session'));
            }).catch(function() {
                alert(t('Failed to stop session (status %(status)s)', { status: r.status }));
            });
        }
    }).catch(function(err) {
        btn.disabled = false;
        btn.style.opacity = '';
        alert(t('Network error — could not stop session'));
    });
});
