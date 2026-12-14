"use strict";

const form = document.getElementById("form");
const statusLine = document.getElementById("status");
const pages = document.getElementById("pages");

function setStatus(text, isError) {
  statusLine.textContent = text;
  statusLine.className = isError ? "error" : "";
}

function toDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve("data:application/octet-stream;base64," + String(reader.result).split(",", 2)[1]);
    reader.onerror = () => reject(new Error("Datei konnte nicht gelesen werden."));
    reader.readAsDataURL(file);
  });
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const file = document.getElementById("file").files[0];
  const key = document.getElementById("key").value;
  const button = document.getElementById("go");
  pages.replaceChildren();
  button.disabled = true;
  setStatus("Wird verarbeitet …", false);
  const started = performance.now();
  try {
    const body = {
      document: { type: "document_url", document_url: await toDataUrl(file), document_name: file.name },
    };
    // Relative address: works at the root and under a path prefix behind a proxy.
    const response = await fetch("v1/ocr", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: "Bearer " + key },
      body: JSON.stringify(body),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error((result.error && result.error.message) || "Fehler " + response.status);
    }
    for (const page of result.pages) {
      const section = document.createElement("section");
      const header = document.createElement("header");
      const info = page.x_extraction || {};
      const warnings = (info.warnings || []).join(", ");
      header.textContent =
        "Seite " + (page.index + 1) + (info.method ? " · " + info.method : "") + (warnings ? " · Warnungen: " + warnings : "");
      const text = document.createElement("pre");
      text.textContent = page.markdown; // as text, never as HTML
      section.append(header, text);
      pages.append(section);
    }
    const seconds = ((performance.now() - started) / 1000).toFixed(1);
    setStatus(result.pages.length + " Seite(n) in " + seconds + " s.", false);
  } catch (error) {
    setStatus(error.message, true);
  } finally {
    button.disabled = false;
  }
});
