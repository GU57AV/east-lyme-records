// "Copy address" buttons on /updates/
document.querySelectorAll("button.copy").forEach((b) => {
  b.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(b.dataset.copy);
      b.textContent = "Copied";
    } catch {
      b.textContent = "Select and copy the address";
    }
    setTimeout(() => (b.textContent = "Copy address"), 2500);
  });
});
