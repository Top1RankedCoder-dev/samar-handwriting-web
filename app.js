"use strict";

const fileInput = document.getElementById("file");
const choose = document.getElementById("choose");
const drop = document.getElementById("drop");
const result = document.getElementById("result");
const fileName = document.getElementById("file-name");
const message = document.getElementById("message");
const download = document.getElementById("download");
const reset = document.getElementById("reset");
const errorBox = document.getElementById("error");
const announcement = document.getElementById("announcement");
const maxBytes = 20 * 1024 * 1024;
let currentRequest;
let downloadUrl;
let dragDepth = 0;

function status(text) {
  message.textContent = text;
  announcement.textContent = text;
}

function clearDownload() {
  if (downloadUrl) URL.revokeObjectURL(downloadUrl);
  downloadUrl = undefined;
  download.removeAttribute("href");
  download.hidden = true;
}

function showPicker() {
  const request = currentRequest;
  currentRequest = undefined;
  request?.abort();
  clearDownload();
  errorBox.hidden = true;
  result.hidden = true;
  drop.hidden = false;
  fileInput.value = "";
  announcement.textContent = "";
  choose.focus();
}

function showError(text) {
  errorBox.textContent = text;
  errorBox.hidden = false;
}

async function conversionRequest(file, signal) {
  if (!window.HandwritingBrowser) throw new Error("The handwriting converter could not load. Refresh the page and try again.");
  return window.HandwritingBrowser.convert(file, {signal, onProgress: text => {
    if (!signal.aborted && text) status(text);
  }});
}

function count(headers, name) {
  const value = headers.get(name);
  return value !== null && /^\d+$/.test(value) ? Number(value) : null;
}

function downloadName(file) {
  const stem = (file.name || "document.pdf").replace(/\.pdf$/i, "").replace(/[\\/\u0000-\u001f\u007f]/g, "_");
  return (stem.trim() || "document") + "-handwritten.pdf";
}

async function convert(file) {
  if (!file || currentRequest) return;
  errorBox.hidden = true;
  if (!file.size || (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf")) {
    showError("Choose a nonempty PDF file.");
    return;
  }
  if (file.size > maxBytes) {
    showError("This PDF is larger than 20 MiB. Choose a smaller file.");
    return;
  }

  clearDownload();
  currentRequest = new AbortController();
  const request = currentRequest;
  drop.hidden = true;
  result.hidden = false;
  fileName.textContent = file.name;
  reset.textContent = "Cancel";
  status("Converting your PDF…");
  reset.focus();
  try {
    const response = await conversionRequest(file, request.signal);
    if (!response.ok) {
      const error = await response.json().catch(() => null);
      throw new Error(error?.error || "The converter could not finish this PDF. Please try again.");
    }
    if (!response.headers.get("Content-Type")?.toLowerCase().startsWith("application/pdf")) {
      throw new Error("The converter returned an unexpected response. Please try again.");
    }
    const pdf = await response.blob();
    if (currentRequest !== request) return;
    if (!pdf.size) throw new Error("The converter returned an empty file. Please try again.");
    downloadUrl = URL.createObjectURL(pdf);
    download.href = downloadUrl;
    download.download = downloadName(file);
    download.hidden = false;
    const pages = count(response.headers, "X-Page-Count");
    const characters = count(response.headers, "X-Handwritten-Characters");
    const retained = count(response.headers, "X-Retained-Regions");
    const details = [];
    if (pages) details.push(pages + (pages === 1 ? " page" : " pages"));
    if (characters !== null) details.push(characters.toLocaleString() + (characters === 1 ? " handwritten character" : " handwritten characters"));
    let summary = "Ready to download." + (details.length ? " " + details.join(" · ") + "." : "");
    if (retained) summary += " " + retained + (retained === 1 ? " region kept its original appearance." : " regions kept their original appearance.");
    status(summary);
    download.focus();
  } catch (error) {
    if (currentRequest !== request || request.signal.aborted) return;
    status("Conversion stopped.");
    showError(error instanceof TypeError ? "Couldn’t load the converter. Check your connection and try again." : error.message || "Couldn’t convert this PDF.");
  } finally {
    if (currentRequest === request) {
      currentRequest = undefined;
      reset.textContent = "Choose another PDF";
    }
  }
}

choose.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  const file = fileInput.files[0];
  fileInput.value = "";
  convert(file);
});
reset.addEventListener("click", () => {
  const wasConverting = Boolean(currentRequest);
  showPicker();
  if (!wasConverting) fileInput.click();
});

function hasFiles(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}
document.addEventListener("dragover", event => { if (hasFiles(event)) event.preventDefault(); });
document.addEventListener("drop", event => { if (hasFiles(event)) event.preventDefault(); });
drop.addEventListener("dragenter", event => {
  if (!hasFiles(event)) return;
  event.preventDefault();
  dragDepth++;
  drop.classList.add("is-dragging");
});
drop.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) drop.classList.remove("is-dragging");
});
drop.addEventListener("drop", event => {
  event.preventDefault();
  dragDepth = 0;
  drop.classList.remove("is-dragging");
  if (event.dataTransfer.files.length !== 1) {
    showError("Choose one PDF at a time.");
    return;
  }
  convert(event.dataTransfer.files[0]);
});
