/* Year in review of one user: the player plus the video file and the image. */
(function () {
    "use strict";

    var page = document.getElementById("review"), userId = page.dataset.user, year = page.dataset.year;
    var copy = null, video = null;

    function el(name) { return document.getElementById("review-" + name); }

    // A video shows the titles it was made with, so a change discards it.
    var player = createReviewPlayer(page, function () {
        video = null;
        label();
    });

    function shareImage() {
        player.showCard();
        player.canvas.toBlob(function (blob) {
            reviewFiles.deliver(new File([blob], reviewFiles.name(player.data(), "png"), { type: "image/png" }));
        }, "image/png");
    }

    // The file goes out on a second click: sharing needs a fresh one, and rendering takes too long.
    async function makeVideo() {
        if (video) { reviewFiles.deliver(video.file); return; }
        var outcome = null;
        player.pause();
        var context = new AudioContext();
        player.setBusy(true);
        try {
            video = await createReviewVideo(player.film(), player.canvas, context, player.data(), function (p) {
                el("video").textContent = t("Creating video, %(percent)s%", { percent: p });
            });
            if (!video) outcome = t("This browser cannot create a video");
        } catch (e) {
            console.error("Year in review video:", e);
            outcome = t("Video failed. Try again");
        }
        context.close();
        player.setBusy(false);
        player.showCard();
        label();
        if (outcome) el("video").textContent = outcome;
    }

    function label() {
        var sharing = video && reviewFiles.canShare(video.file);
        el("about").textContent = video
            ? [t("The video is ready. Share or save it before you close this page, because Empulse does not keep it."), reviewFiles.problems(video)].join(" ").trim()
            : t("Create a video to send this review with a messenger.");
        el("image").textContent = reviewFiles.canShare(new File([""], "a.png", { type: "image/png" })) ? t("Share image") : t("Save image");
        el("video").textContent = !video ? t("Create video") : sharing ? t("Share video") : t("Save video");
        // Sharing has no "save to disk" on desktops, so offer that next to it.
        el("save").hidden = !sharing;
    }

    chooseReviewCopy(el("lang"), function (next) {
        copy = next;
        if (!player.film()) return;
        video = null;
        label();
        player.translate(copy);
    });
    el("year").addEventListener("change", function () { location.search = "?year=" + encodeURIComponent(this.value); });
    el("image").addEventListener("click", shareImage);
    el("video").addEventListener("click", makeVideo);
    el("save").addEventListener("click", function () { reviewFiles.save(video.file); });
    reviewFiles.showBrowserHints();
    label();

    player.open(userId, year, copy).then(function (ready) {
        if (ready) player.autoplay();
        else el("year").disabled = false;
    });
})();
