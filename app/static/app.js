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
  const label = btn.textContent;
  btn.textContent = "Скопійовано ✓";
  setTimeout(() => (btn.textContent = label), 1500);
});
