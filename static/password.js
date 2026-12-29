// Adds an eye button to each password box to show or hide what was typed.
// Without this script the boxes work as normal password fields.
for (const input of document.querySelectorAll('input[type="password"]')) {
  const wrapper = document.createElement("div");
  wrapper.className = "password-field";
  input.before(wrapper);

  const button = document.createElement("button");
  button.type = "button";
  button.className = "password-toggle";
  button.innerHTML = `
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
      <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z"/>
      <circle cx="12" cy="12" r="3"/>
      <path class="password-slash" d="M4 4l16 16"/>
    </svg>`;
  wrapper.append(input, button);

  const label = input.labels[0].textContent.replace(/\s*\(.*\)/, "").toLowerCase();
  function show(visible) {
    input.type = visible ? "text" : "password";
    button.classList.toggle("is-visible", visible);
    button.setAttribute("aria-label", `${visible ? "Hide" : "Show"} ${label}`);
  }
  show(false);

  button.addEventListener("click", () => show(input.type === "password"));
  // Hide it again before sending, so browsers don't remember it as ordinary text
  input.form.addEventListener("submit", () => show(false));
}
