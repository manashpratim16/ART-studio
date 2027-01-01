// Extras for profiles: the share button, and placeholders while pictures load.
// The page works without this script; the share button just stays hidden.
(function () {
  const share = document.getElementById("profile-share");
  const message = document.getElementById("profile-shared");

  if (share) {
    share.hidden = false;
    share.addEventListener("click", async function () {
      const url = share.dataset.url;
      message.textContent = "";
      try {
        if (navigator.share) {
          await navigator.share({ title: share.dataset.title, url: url });
        } else {
          await navigator.clipboard.writeText(url);
          message.textContent = "Link copied";
        }
      } catch (error) {
        // Closing the share sheet is not a problem; anything else shows the link to copy
        if (error.name !== "AbortError") window.prompt("Copy this link", url);
      }
    });
  }

  document.querySelectorAll(".profile .art-picture img").forEach(function (image) {
    if (image.complete) return;
    const picture = image.closest(".art-picture");
    const done = function () { picture.classList.remove("is-loading"); };
    picture.classList.add("is-loading");
    image.addEventListener("load", done);
    image.addEventListener("error", done);
  });
})();
