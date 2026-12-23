/* Year in review, soundtrack: synthesised here, so there is no music licence to care about.
   Everything is placed in bars of four beats. The plan with the sections comes from review.js:
   bars (length), hits (scenes that open with an impact), calm (scene without drums), finale. */
(function () {
    "use strict";

    var RATE = 48000, VOLUME = 0.5;
    // Am, F, C, G: bass note and chord as MIDI numbers.
    var CHORDS = [[45, [57, 60, 64, 71]], [41, [57, 60, 65, 72]], [48, [55, 60, 64, 71]], [43, [55, 59, 62, 69]]];

    function hz(note) { return 440 * Math.pow(2, (note - 69) / 12); }

    window.renderReviewAudio = function (plan, beat) {
        var bar = 4 * beat, seconds = plan.bars * bar;
        var ctx = new OfflineAudioContext(2, Math.ceil(seconds * RATE), RATE);
        var out = ctx.createDynamicsCompressor(), master = ctx.createGain(), clip = ctx.createWaveShaper();
        out.threshold.value = -14;
        out.ratio.value = 5;
        out.release.value = 0.12;
        master.gain.setValueAtTime(0.72, 0);
        master.gain.setValueAtTime(0.72, seconds - 1.6);
        master.gain.linearRampToValueAtTime(0, seconds - 0.05);
        // Soft clipping keeps the peaks below full scale.
        clip.curve = new Float32Array(1025).map(function (_, i) { return VOLUME * Math.tanh((i / 512 - 1) * 1.5); });
        clip.oversample = "4x";
        out.connect(master).connect(clip).connect(ctx.destination);

        // Everything but the drums ducks under the kick.
        var music = ctx.createGain(), echo = ctx.createDelay(1), feedback = ctx.createGain(), wet = ctx.createGain(), level = ctx.createGain();
        echo.delayTime.value = beat * 0.75;
        feedback.gain.value = 0.42;
        wet.gain.value = 0.3;
        level.gain.value = 2.6;
        music.connect(level).connect(out);
        echo.connect(feedback).connect(echo);
        echo.connect(wet).connect(music);

        // Seeded, so every render sounds the same.
        var noise = ctx.createBuffer(1, RATE * 2, RATE), samples = noise.getChannelData(0), seed = 7;
        for (var i = 0; i < samples.length; i++) {
            seed = (seed * 16807) % 2147483647;
            samples[i] = seed / 1073741823.5 - 1;
        }

        function envelope(at, attack, peak, length, target) {
            var g = ctx.createGain();
            g.gain.setValueAtTime(0.0001, at);
            g.gain.linearRampToValueAtTime(peak, at + attack);
            g.gain.exponentialRampToValueAtTime(0.0001, at + length);
            g.connect(target);
            return g;
        }
        function tone(at, note, type, peak, length, cutoff, target, detune, attack) {
            var osc = ctx.createOscillator(), low = ctx.createBiquadFilter(), g = envelope(at, attack || 0.005, peak, length, target);
            osc.type = type;
            osc.frequency.value = hz(note);
            osc.detune.value = detune || 0;
            low.type = "lowpass";
            low.frequency.setValueAtTime(cutoff, at);
            low.frequency.exponentialRampToValueAtTime(Math.max(120, cutoff * 0.35), at + length);
            osc.connect(low).connect(g);
            osc.start(at);
            osc.stop(at + length + 0.02);
            return g;
        }
        // A chord note that holds until just before its end.
        function pad(at, note, detune, peak, length, cutoff) {
            var osc = ctx.createOscillator(), low = ctx.createBiquadFilter(), g = ctx.createGain();
            osc.type = "sawtooth";
            osc.frequency.value = hz(note);
            osc.detune.value = detune;
            low.type = "lowpass";
            low.frequency.value = cutoff;
            g.gain.setValueAtTime(0, at);
            g.gain.linearRampToValueAtTime(peak, at + 0.06);
            g.gain.setValueAtTime(peak * 0.9, at + length - 0.15);
            g.gain.linearRampToValueAtTime(0, at + length);
            osc.connect(low).connect(g).connect(music);
            osc.start(at);
            osc.stop(at + length);
        }
        function hiss(at, peak, length, type, from, to, attack) {
            var src = ctx.createBufferSource(), f = ctx.createBiquadFilter();
            src.buffer = noise;
            src.loop = true;
            f.type = type;
            f.frequency.setValueAtTime(from, at);
            f.frequency.exponentialRampToValueAtTime(to, at + length);
            src.connect(f).connect(envelope(at, attack || 0.002, peak, length, out));
            src.start(at);
            src.stop(at + length + 0.02);
        }
        function kick(at, peak) {
            var osc = ctx.createOscillator();
            osc.frequency.setValueAtTime(150, at);
            osc.frequency.exponentialRampToValueAtTime(46, at + 0.09);
            osc.connect(envelope(at, 0.002, peak, 0.34, out));
            osc.start(at);
            osc.stop(at + 0.4);
            music.gain.setValueAtTime(0.4, at);
            music.gain.linearRampToValueAtTime(1, at + 0.24);
        }
        function clap(at) { [0, 0.012, 0.026].forEach(function (d) { hiss(at + d, 0.32, 0.16, "bandpass", 1900, 1300); }); }
        function impact(at) {
            kick(at, 0.75);
            hiss(at, 0.4, 1.8, "lowpass", 9000, 200);
            tone(at, 33, "sine", 0.6, 1.6, 400, out);
        }
        function riser(from, to) { hiss(from, 0.24, to - from, "bandpass", 300, 7000, to - from - 0.04); }

        // The year counts in, one digit per beat.
        [69, 69, 69, 76].forEach(function (note, k) {
            tone(k * beat + 0.02, note, "square", 0.3, 0.16, 5000, out);
            kick(k * beat + 0.02, 0.6);
        });

        for (var n = 1; n < plan.bars; n++) {
            var at = n * bar, chord = CHORDS[(n - 1) % 4];
            var intro = n < plan.hits[0], breakdown = n >= plan.calm && n < plan.finale, outro = n === plan.bars - 1;
            var drums = !intro && !breakdown && !outro;

            chord[1].forEach(function (note) {
                [-7, 7].forEach(function (d) { pad(at, note, d, 0.04, bar + 0.02, intro || breakdown ? 1100 : 2400); });
            });
            for (var s = 0; s < 16 && !outro; s++) {
                var time = at + s * beat / 4, note = chord[1][[0, 2, 1, 3, 2, 0, 3, 1][s % 8]] + 12;
                if (intro && s % 2) continue;
                var pluck = tone(time, note, "triangle", breakdown ? 0.1 : 0.17, 0.2, intro ? 1200 + n * 700 : 5200, music);
                if (s % 4 === 2) pluck.connect(echo);
                if (drums) hiss(time, s % 4 === 2 ? 0.16 : 0.05, s % 4 === 2 ? 0.09 : 0.035, "highpass", 8000, 9500);
                if (drums && s % 4) tone(time, chord[0] - 12 + (s % 8 === 7 ? 12 : 0), "sawtooth", 0.3, 0.13, 700, music);
            }
            if (breakdown) tone(at, chord[0] - 12, "sine", 0.4, bar, 300, music);
            for (var b = 0; b < 4 && drums; b++) {
                kick(at + b * beat, 0.7);
                if (b % 2) clap(at + b * beat);
            }
        }
        plan.hits.forEach(function (n, i) { riser((n - (i ? 0.75 : 1.25)) * bar, n * bar); });
        riser((plan.finale - 1) * bar, plan.finale * bar);
        [1, plan.finale, plan.bars - 1].concat(plan.hits).forEach(function (n) { impact(n * bar); });
        return ctx.startRendering();
    };
})();
