(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.FFEDOGEMobileFiles = api;
  if (root && root.document) api.mount(root.document);
})(typeof window !== "undefined" ? window : null, function () {
  "use strict";

  const MAX_FILES = 10;
  const MAX_BYTES = 2 * 1024 * 1024;
  const ALLOWED = new Set([".txt", ".md", ".json", ".js", ".css", ".html", ".csv"]);

  function extension(name) {
    const index = String(name || "").lastIndexOf(".");
    return index < 0 ? "" : String(name).slice(index).toLowerCase();
  }

  function validateFile(file) {
    if (!file || typeof file.name !== "string") return "Invalid file.";
    if (!ALLOWED.has(extension(file.name))) return "Unsupported file type: " + file.name;
    if (typeof file.size !== "number" || file.size > MAX_BYTES) return "File exceeds the 2 MB limit: " + file.name;
    return null;
  }

  async function readFiles(files) {
    const selected = Array.from(files || []);
    if (selected.length > MAX_FILES) throw new Error("Choose no more than " + MAX_FILES + " files at a time.");
    const results = [];
    for (const file of selected) {
      const problem = validateFile(file);
      if (problem) {
        results.push({ name: file && file.name ? file.name : "Unknown file", error: problem });
        continue;
      }
      try {
        const text = await file.text();
        results.push({ name: file.name.split(/[\\/]/).pop(), size: file.size, text, error: null });
      } catch (_) {
        results.push({ name: file.name, error: "Could not read this file." });
      }
    }
    return results;
  }

  function downloadCopy(document, filename, content) {
    const safeName = String(filename || "ffedoge-edited.txt").split(/[\\/]/).pop().replace(/[^a-zA-Z0-9._-]/g, "_");
    const blob = new Blob([String(content)], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = safeName.replace(/^(\.+)/, "") || "ffedoge-edited.txt";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    return link.download;
  }

  function mount(document) {
    const picker = document.getElementById("mobileFilePicker");
    const list = document.getElementById("mobileFileList");
    const editor = document.getElementById("mobileFileEditor");
    const name = document.getElementById("mobileFileName");
    const status = document.getElementById("mobileFileStatus");
    const save = document.getElementById("mobileFileDownload");
    if (!picker || !list || !editor || !name || !status || !save) return;
    let active = null;
    let loaded = [];

    function showFiles() {
      list.replaceChildren();
      loaded.forEach((item, index) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "secondary";
        button.textContent = item.error ? item.name + " — unavailable" : item.name + " (" + item.size + " bytes)";
        button.disabled = !!item.error;
        button.addEventListener("click", () => {
          active = item;
          name.value = item.name;
          editor.value = item.text;
          status.textContent = "Editing a browser copy. Your original phone file is unchanged.";
        });
        list.appendChild(button);
      });
    }

    picker.addEventListener("change", async () => {
      status.textContent = "Reading selected files locally…";
      try {
        loaded = await readFiles(picker.files);
        active = null;
        editor.value = "";
        name.value = "";
        showFiles();
        const good = loaded.filter(x => !x.error).length;
        const bad = loaded.length - good;
        status.textContent = good + " file(s) ready in this browser; " + bad + " rejected or unreadable. Nothing was uploaded.";
      } catch (error) {
        status.textContent = error.message;
      }
    });

    save.addEventListener("click", () => {
      if (!active) {
        status.textContent = "Select a readable file first.";
        return;
      }
      const outputName = name.value.trim() || active.name;
      const savedAs = downloadCopy(document, outputName, editor.value);
      status.textContent = "Downloaded edited copy: " + savedAs + ". The original file was not overwritten.";
    });
  }

  return { MAX_FILES, MAX_BYTES, ALLOWED, validateFile, readFiles, downloadCopy, mount };
});
