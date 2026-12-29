/* Year in review: turns a film from review-film.js into a video file and hands files over. */
(function () {
    "use strict";

    var FPS = 30;
    // Messengers such as WhatsApp take 16 MB, sound included.
    var MAX_SIZE = 16e6, SOUND_BITRATE = 128000;
    // Loaded only when a video is made. The version and hash belong together.
    var MUXER = "https://cdn.jsdelivr.net/npm/mediabunny@1.66.6/dist/bundles/mediabunny.min.mjs";
    var MUXER_HASH = "sha384-THuRcKeDNTDLuOMgu6YBAozxncK5Pd2qj229bbbPxMi77LR7A+AtxA6Jntvkn6iy";
    var muxer = null;

    function bitrate(film) { return Math.min(2850000, Math.floor(0.9 * MAX_SIZE * 8 / film.length) - SOUND_BITRATE); }

    function loadMuxer() {
        // The tag checks the hash; import() then returns that same module.
        return muxer || (muxer = new Promise(function (resolve, reject) {
            var tag = document.createElement("script");
            tag.type = "module";
            tag.crossOrigin = "anonymous";
            tag.integrity = MUXER_HASH;
            tag.src = MUXER;
            tag.onload = resolve;
            tag.onerror = function () { tag.remove(); muxer = null; reject(new Error("The video library could not be loaded")); };
            document.head.appendChild(tag);
        }).then(function () { return import(MUXER); }));
    }

    // Lets the page react. Unlike timers, messages are not slowed down in a background tab.
    function breathe() {
        return new Promise(function (resolve) {
            var channel = new MessageChannel();
            channel.port1.onmessage = function () { channel.port1.close(); resolve(); };
            channel.port2.postMessage(null);
        });
    }

    // Renders frame by frame, independent of how fast the device is.
    async function encode(film, canvas, progress) {
        var lib = await loadMuxer(), soundtrack = await film.audio();
        // High profile everywhere: the library would pick the weaker baseline profile for Safari.
        var size = { width: canvas.width, height: canvas.height, bitrate: bitrate(film), fullCodecString: "avc1.640028" };
        var sound = { numberOfChannels: soundtrack.numberOfChannels, sampleRate: soundtrack.sampleRate, bitrate: SOUND_BITRATE };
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
            if (track) { await track.add(soundtrack); track.close(); }
            for (var i = 0; i < Math.round(FPS * film.length); i++) {
                film.draw(i / FPS);
                await video.add(i / FPS, 1 / FPS);
                if (i % 15 === 0) {
                    progress(Math.round(i / FPS / film.length * 100));
                    await breathe();
                }
            }
            video.close();
            await output.finalize();
        } catch (e) {
            await output.cancel();   // frees the encoder for the next try
            throw e;
        }
        return { blob: new Blob([output.target.buffer], { type: "video/mp4" }), silent: !track };
    }

    // Without HTTPS browsers hide WebCodecs. Recording takes as long as the video, but still works.
    async function record(film, canvas, progress, context) {
        var format = window.MediaRecorder && ["video/mp4;codecs=avc1.640028,mp4a.40.2", "video/mp4", "video/webm;codecs=vp9,opus", "video/webm"]
            .find(function (t) { return MediaRecorder.isTypeSupported(t); });
        if (!format) return null;
        await context.resume();
        var speaker = context.createMediaStreamDestination();
        var source = new AudioBufferSourceNode(context, { buffer: await film.audio() });
        source.connect(speaker);
        var stream = new MediaStream(canvas.captureStream(FPS).getTracks().concat(speaker.stream.getTracks()));
        var recorder = new MediaRecorder(stream, { mimeType: format, videoBitsPerSecond: bitrate(film), audioBitsPerSecond: SOUND_BITRATE }), chunks = [];
        recorder.ondataavailable = function (e) { chunks.push(e.data); };
        var stopped = new Promise(function (resolve) { recorder.onstop = resolve; });
        recorder.start();
        source.start();
        var start = context.currentTime;
        film.play(function () {
            var t = context.currentTime - start;
            progress(Math.min(100, Math.round(t / film.length * 100)));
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
        stream.getTracks().forEach(function (t) { t.stop(); });
        return { blob: new Blob(chunks, { type: format.split(";")[0] }), silent: false };
    }

    // canvas is the one the film draws on. context is an AudioContext made during a click: browsers
    // only start audio then, and recording needs it much later. Resolves to null without support.
    window.createReviewVideo = async function (film, canvas, context, data, progress) {
        var made = null;
        film.stop();
        progress(0);
        // A busy hardware encoder can give up halfway, so it gets a second try.
        for (var tries = 0; window.VideoEncoder && !made && tries < 2; tries++) {
            try {
                made = await encode(film, canvas, progress);
                if (!made) break;
            } catch (e) { console.warn("Year in review: encoding failed:", e); }
        }
        made = made || await record(film, canvas, progress, context);
        if (!made) return null;
        var type = made.blob.type;
        return { file: new File([made.blob], reviewFiles.name(data, type === "video/mp4" ? "mp4" : "webm"), { type: type }), silent: made.silent };
    };

    window.reviewFiles = {
        name: function (data, ext) {
            var slug = (data.username || "unknown").replace(/[^\p{L}\p{N}]+/gu, "-").toLowerCase();
            return "empulse-" + data.year + "-" + slug + "." + ext;
        },
        canShare: function (file) { return !!(navigator.canShare && navigator.canShare({ files: [file] })); },
        save: function (file) {
            var a = document.createElement("a");
            a.href = URL.createObjectURL(file);
            a.download = file.name;
            a.click();
            setTimeout(function () { URL.revokeObjectURL(a.href); }, 60000);
        },
        // Shares the file, or saves it where sharing does not work. Needs a click.
        // Resolves to false when the user cancels.
        deliver: async function (file) {
            if (reviewFiles.canShare(file)) {
                try {
                    await navigator.share({ files: [file] });
                    return true;
                } catch (e) {
                    if (e.name === "AbortError") return false;
                }
            }
            reviewFiles.save(file);
            return true;
        },
        // What the user should know about a finished video before sending it.
        problems: function (video) {
            var megabytes = Math.round(video.file.size / 1e6);
            return [
                video.silent && t("This video has no sound because this browser cannot create it. Chrome, Edge and Safari can."),
                video.file.type !== "video/mp4" && t("This browser could only create a WebM file. WhatsApp and iPhones often cannot play it. Chrome creates an MP4."),
                video.file.size > MAX_SIZE && t("At %(size)s MB the video is too large for some messengers. Chrome makes it smaller.", { size: empulseFormat.number(megabytes) })
            ].filter(Boolean).join(" ");
        },
        // Shows what applies to this browser. On an iPhone every browser is Safari underneath.
        showBrowserHints: function () {
            document.getElementById("review-chrome").hidden = /Chrome\//.test(navigator.userAgent);
            document.getElementById("review-https").hidden = window.isSecureContext;
        }
    };
})();
