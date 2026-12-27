// Picture shape in a video's File card (templates/touchups/file.html): while a shape other than the saved one is
// picked, the image above the card shows the picture at that shape, with a tag saying so, and the line under the
// choice says what saving will do. Saving is the edit page's own Save.
(function () {
  const PREVIEW = { "4:3": "touchups-as-4x3", "16:9": "touchups-as-16x9" };

  function image() {
    return document.querySelector(".ed-side .ed-img");
  }

  function show(root) {
    const picked = root.querySelector('input[type="radio"]:checked')?.value ?? "";
    const saved = root.dataset.saved || "";
    const changed = picked !== saved;
    const lines = root.querySelectorAll("[data-touchups-line]");
    for (const line of lines) {
      const kind = line.dataset.touchupsLine;
      line.hidden = changed ? kind !== (picked ? "changed" : "original") : kind !== "idle";
    }
    const value = root.querySelector("[data-touchups-value]");
    if (value) value.textContent = picked;
    const box = image();
    if (!box) return;
    box.classList.remove("touchups-preview", ...Object.values(PREVIEW));
    box.querySelector(".touchups-tag")?.remove();
    // Original shows the file's own shape again.
    const shape = picked || root.dataset.own || "";
    if (changed && PREVIEW[shape]) {
      box.classList.add("touchups-preview", PREVIEW[shape]);
      const tag = document.createElement("span");
      tag.className = "touchups-tag";
      tag.textContent = `Preview at ${shape}`;
      box.append(tag);
    }
  }

  for (const root of document.querySelectorAll("[data-touchups]")) {
    root.addEventListener("change", () => show(root));
    show(root);
  }
})();
