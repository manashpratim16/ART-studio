// The Sell Your Art form: photo area, live preview, progress, checks and drafts.
// Without this script the form still sends normally, and the server repeats every check.
const form = document.getElementById("sell-form");
const $ = (id) => document.getElementById(id);
const input = $("sell-photo");
const submit = $("sell-submit");
const maxMb = Number(form.dataset.maxMb);
const textFields = ["title", "medium", "dimensions", "year", "price", "description", "artist_name", "email", "portfolio"];
const steps = {
  artwork: ["photo"],
  details: ["title", "medium", "dimensions", "year", "price", "description"],
  about: ["artist_name", "email", "portfolio"],
  review: ["rights"],
};
const allFields = Object.values(steps).flat();

let photo = null;
let photoUrl = "";
let sending = false;
let finished = false;
let needsToken = false;

form.noValidate = true;
form.classList.add("enhanced");
$("sell-preview").hidden = $("sell-summary").hidden = $("sell-saving").hidden = false;

const value = (name) => form.elements[name].value.trim();
const priceDigits = () => value("price").replace(/[₹,\s]/g, "");
const priceText = () => (/^\d+$/.test(priceDigits()) ? "₹" + Number(priceDigits()).toLocaleString("en-US") : "");

/* ---------- Checks: the same rules as sell_errors in app.py ---------- */

const missing = {
  title: "Enter a title.",
  medium: "Choose a medium.",
  dimensions: "Enter the size, such as 60 × 90 cm.",
  description: "Add a short description.",
  artist_name: "Enter your artist name.",
};

function problemWith(name) {
  if (name === "photo") return photo ? "" : "Add a photo of your artwork.";
  if (name === "rights") return form.elements.rights.checked ? "" : "Tick this box to confirm the artwork is yours to sell.";
  const text = value(name);
  if (missing[name]) return text ? "" : missing[name];
  if (name === "email") return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(text) ? "" : "Enter a valid email address, such as name@example.com.";
  if (name === "year") {
    const latest = Number(form.dataset.year);
    return /^\d{4}$/.test(text) && Number(text) >= 1000 && Number(text) <= latest ? "" : `Enter a 4-digit year, up to ${latest}.`;
  }
  if (name === "price") {
    const digits = priceDigits();
    return /^\d+$/.test(digits) && Number(digits) >= 1 && Number(digits) <= Number(form.dataset.maxPrice) ? "" : "Enter a whole number of rupees, such as 25000.";
  }
  return "";
}

function showProblem(name, problem) {
  $(`sell-${name}-error`).textContent = problem;
  if (problem) form.elements[name].setAttribute("aria-invalid", "true");
  else form.elements[name].removeAttribute("aria-invalid");
}

function goToProblem(name) {
  const target = name === "photo" && photo ? $("sell-replace") : form.elements[name];
  target.focus();
}

/* ---------- Photo ---------- */

function putFileInForm() {
  const files = new DataTransfer();
  if (photo) files.items.add(photo);
  input.files = files.files;
}

function choosePhoto(file) {
  let problem = "";
  if (!input.accept.split(",").includes(file.type)) problem = "Choose a JPG, PNG or WebP photo.";
  else if (file.size > maxMb * 1024 * 1024) problem = `Choose a photo smaller than ${maxMb} MB.`;
  if (problem) {
    putFileInForm(); // keep the earlier photo, if there was one
    showProblem("photo", problem);
    return;
  }
  photo = file;
  putFileInForm();
  showProblem("photo", "");
  showPhoto();
  if (document.activeElement === input || document.activeElement === document.body) $("sell-replace").focus({ preventScroll: true });
}

function showPhoto() {
  if (photoUrl) URL.revokeObjectURL(photoUrl);
  photoUrl = photo ? URL.createObjectURL(photo) : "";
  for (const image of [$("sell-thumb"), $("preview-photo")]) {
    if (photo) image.src = photoUrl;
    else image.removeAttribute("src");
  }
  $("sell-filename").textContent = photo ? photo.name : "";
  $("sell-chosen").hidden = !photo;
  $("sell-drop").hidden = Boolean(photo);
  $("preview-photo").hidden = !photo;
  $("preview-empty").hidden = Boolean(photo);
  refresh();
}

function removePhoto() {
  photo = null;
  putFileInForm();
  showPhoto();
}

input.addEventListener("change", () => {
  if (input.files.length) choosePhoto(input.files[0]);
  else putFileInForm(); // the file window was cancelled
});
$("sell-replace").addEventListener("click", () => input.click());
$("sell-remove").addEventListener("click", () => {
  removePhoto();
  input.focus();
});
$("sell-thumb").addEventListener("error", () => {
  if (!photo) return;
  removePhoto();
  showProblem("photo", "That photo couldn't be opened. Try a different file.");
});

// A photo dropped anywhere in the artwork card is used; elsewhere it is ignored,
// so a near miss doesn't make the browser leave the page
const dropArea = $("step-artwork");
const hasFiles = (event) => event.dataTransfer && event.dataTransfer.types.includes("Files");
for (const type of ["dragover", "drop", "dragleave"]) {
  window.addEventListener(type, (event) => {
    if (!hasFiles(event)) return;
    if (type !== "dragleave") event.preventDefault();
    const inside = dropArea.contains(event.target);
    dropArea.classList.toggle("dragging", type === "dragover" && inside);
    if (type === "drop" && inside && !sending && event.dataTransfer.files.length) choosePhoto(event.dataTransfer.files[0]);
  });
}

/* ---------- Preview, summary and progress ---------- */

function setText(element, text, placeholder) {
  element.textContent = text || placeholder;
  element.classList.toggle("is-empty", !text);
}

function refresh() {
  setText($("preview-title"), value("title"), "Your artwork title");
  setText($("preview-artist"), value("artist_name") && `by ${value("artist_name")}`, "by your name");
  setText($("preview-price"), priceText(), "₹ Your price");
  for (const item of document.querySelectorAll("[data-summary]")) {
    const name = item.dataset.summary;
    const text = name === "photo" ? photo && photo.name : name === "price" ? priceText() : value(name);
    setText(item, text, "Not added yet");
  }
  for (const [step, names] of Object.entries(steps)) {
    const done = names.every((name) => !problemWith(name));
    const link = form.querySelector(`.sell-progress a[href="#step-${step}"]`);
    link.classList.toggle("is-done", done);
    link.querySelector(".sell-done").textContent = done ? " (complete)" : "";
  }
}

const sections = Object.keys(steps).map((step) => $(`step-${step}`));

function markCurrentStep() {
  const line = window.innerHeight * 0.4;
  let current = sections[0];
  for (const section of sections) if (section.getBoundingClientRect().top <= line) current = section;
  const atEnd = window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2;
  if (atEnd && window.scrollY > 0) current = sections[sections.length - 1];
  for (const section of sections) {
    const link = form.querySelector(`.sell-progress a[href="#${section.id}"]`);
    if (section === current) link.setAttribute("aria-current", "step");
    else link.removeAttribute("aria-current");
  }
}
window.addEventListener("scroll", markCurrentStep, { passive: true });
window.addEventListener("resize", markCurrentStep);

/* ---------- Draft: text only, kept in this browser ---------- */

function saveDraft() {
  if (finished) return;
  try {
    localStorage.setItem(form.dataset.draft, JSON.stringify(Object.fromEntries(textFields.map((name) => [name, form.elements[name].value]))));
  } catch {
    $("sell-saving").hidden = true; // storage is off or full
  }
}

function clearDraft() {
  try {
    localStorage.removeItem(form.dataset.draft);
  } catch {}
}

function restoreDraft() {
  let draft;
  try {
    draft = JSON.parse(localStorage.getItem(form.dataset.draft));
  } catch {}
  if (!draft) return;
  for (const name of textFields) if (typeof draft[name] === "string") form.elements[name].value = draft[name];
  $("sell-draft").hidden = false;
}

$("sell-clear").addEventListener("click", () => {
  clearDraft();
  for (const name of textFields) {
    const field = form.elements[name];
    if (field.tagName === "SELECT") field.selectedIndex = 0;
    else field.value = field.defaultValue;
    showProblem(name, "");
  }
  $("sell-draft").hidden = true;
  refresh();
  input.focus();
});

form.addEventListener("input", (event) => {
  const { name } = event.target;
  if (!allFields.includes(name) || name === "photo") return;
  if (event.target.hasAttribute("aria-invalid")) showProblem(name, problemWith(name));
  if (name !== "rights") saveDraft();
  refresh();
});

form.addEventListener("focusout", (event) => {
  const { name } = event.target;
  // Not when the whole window loses focus, or while the photo window is open
  if (allFields.includes(name) && name !== "photo" && document.hasFocus()) showProblem(name, problemWith(name));
});

/* ---------- Sending ---------- */

function setSending(on) {
  sending = on;
  submit.setAttribute("aria-disabled", String(on));
  submit.classList.toggle("is-sending", on);
  submit.textContent = on ? "Submitting…" : "Submit my artwork";
}

function showFailure(message) {
  $("sell-failed").textContent = message;
  $("sell-failed").hidden = !message;
}

// After logging in again, the form needs that login's security token
async function refreshToken() {
  const page = await fetch(form.action);
  const fresh = new DOMParser().parseFromString(await page.text(), "text/html").querySelector("#sell-form [name=csrf_token]");
  if (!fresh) return false;
  form.elements.csrf_token.value = fresh.value;
  needsToken = false;
  return true;
}

const loggedOut = "You’ve been logged out. Log in again in a new tab, then come back and press Submit. Everything you entered is still here.";

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (sending) return;
  showFailure("");
  const wrong = allFields.filter((name) => {
    const problem = problemWith(name);
    showProblem(name, problem);
    return problem;
  });
  if (wrong.length) {
    goToProblem(wrong[0]);
    return;
  }

  setSending(true);
  try {
    if (needsToken && !(await refreshToken())) {
      showFailure(loggedOut);
      return;
    }
    const response = await fetch(form.action, {
      method: "POST",
      body: new FormData(form),
      headers: { Accept: "application/json" },
    });
    const result = await response.json();
    if (response.ok) {
      finished = true;
      clearDraft();
      window.location.assign(result.next);
      return;
    }
    if (result.logged_out) {
      needsToken = true;
      showFailure(loggedOut);
      return;
    }
    const names = allFields.filter((name) => result.errors[name]);
    for (const name of names) showProblem(name, result.errors[name]);
    showFailure("Your artwork wasn’t sent. Please check the fields marked above.");
    if (names.length) goToProblem(names[0]);
  } catch {
    showFailure("We couldn’t send your artwork. Check your connection and try again. Everything you entered is still here.");
  } finally {
    if (!finished) setSending(false);
  }
});

// Going back after sending should show a fresh form, not the old "Submitting…" one
window.addEventListener("pageshow", (event) => {
  if (event.persisted && finished) window.location.reload();
});

if (!form.querySelector("[aria-invalid]")) restoreDraft();
if (input.files.length) choosePhoto(input.files[0]); // the browser can keep the file after a reload
refresh();
markCurrentStep();
