// Rotating lines in the front page hero. The page starts on line 1, and stays there
// without this script or when the visitor prefers reduced motion. The fade and the
// button effects are in style.css, chosen by data-line.
(function () {
  const SECONDS_PER_LINE = 5;
  const copy = document.querySelector(".hero-copy");
  const button = document.getElementById("hero-pause");
  const lines = copy.querySelectorAll(".hero-words p").length;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let paused = false;
  let timer;

  function update() {
    clearInterval(timer);
    button.hidden = reduced.matches;
    button.classList.toggle("is-paused", paused);
    button.setAttribute("aria-label", paused ? "Play rotating lines" : "Pause rotating lines");
    if (reduced.matches) {
      copy.dataset.line = 1;
    } else if (!paused) {
      timer = setInterval(function () {
        copy.dataset.line = (Number(copy.dataset.line) % lines) + 1;
      }, SECONDS_PER_LINE * 1000);
    }
  }

  button.addEventListener("click", function () {
    paused = !paused;
    update();
  });
  reduced.addEventListener("change", update);
  update();
})();
