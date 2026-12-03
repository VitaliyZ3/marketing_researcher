// Копіювання промпту креативу в буфер обміну.
document.addEventListener("click", async (e) => {
  const btn = e.target.closest("[data-copy]");
  if (!btn) return;
  const field = document.querySelector(btn.dataset.copy);
  if (!field) return;
  try {
    await navigator.clipboard.writeText(field.value);
  } catch {
    field.select();
    document.execCommand("copy");
  }
  const label = btn.querySelector("[data-copy-label]") || btn;
  const text = label.textContent;
  label.textContent = "Скопійовано";
  setTimeout(() => (label.textContent = text), 1500);
});

// Лог агента прокручується до останньої події.
document.addEventListener("htmx:sseMessage", (e) => {
  const log = e.target.closest?.(".log") || e.target.querySelector?.(".log");
  if (log) log.scrollTop = log.scrollHeight;
});

// Після заміни картки кроку (запуск, завершення, історія) оновлюємо степер і «Що далі».
document.addEventListener("htmx:afterSwap", (e) => {
  const id = e.detail.target?.id || "";
  if (id.startsWith("card-") || id === "steps") {
    htmx.trigger(document.body, "cardsChanged");
  }
});
