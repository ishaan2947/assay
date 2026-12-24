// Two small jobs. Keep the day counts true between surveys, and search the core library.
(() => {
  const DAY = 86400000;
  const now = Date.now();
  const plural = (n, word) => `${n.toLocaleString("en-US")} ${word}${n === 1 ? "" : "s"}`;

  // Days are counted on the New York calendar, wherever the reader is.
  const today = new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(now);
  for (const el of document.querySelectorAll("[data-silence-from]")) {
    const days = Math.round((Date.parse(today) - Date.parse(el.dataset.silenceFrom)) / DAY);
    if (days > 0) el.textContent = plural(days, "day");
  }

  for (const el of document.querySelectorAll("[data-ago]")) {
    const hours = Math.floor((now - Date.parse(el.dataset.ago)) / 3600000);
    if (hours < 0) continue;
    const ago = hours < 1 ? "less than an hour" : hours < 48 ? plural(hours, "hour") : plural(Math.floor(hours / 24), "day");
    el.textContent = `, ${ago} ago`;
  }

  for (const el of document.querySelectorAll("[data-due]")) {
    el.hidden = now < Date.parse(el.dataset.due);
  }

  const finder = document.querySelector(".finder");
  if (finder) {
    const cores = [...document.querySelectorAll(".core")];
    const count = finder.querySelector("output");
    const update = () => {
      const words = finder.elements.find.value.toLowerCase().split(/\s+/).filter(Boolean);
      const verdict = finder.elements.verdict.value;
      let shown = 0;
      for (const core of cores) {
        const match = words.every((w) => core.dataset.find.includes(w));
        core.hidden = !match || (verdict !== "" && core.dataset.verdict !== verdict);
        if (!core.hidden) shown += 1;
      }
      count.textContent = shown === cores.length ? "" : shown ? plural(shown, "core") : "No cores match";
    };
    finder.addEventListener("input", update);
    finder.addEventListener("submit", (event) => event.preventDefault());
    finder.hidden = false;
    update();
  }
})();
