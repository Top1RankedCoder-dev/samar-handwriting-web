// A dedicated worker owns one document and its in-memory filesystem.
const modules = ["render_pdf.py", "pdf_layout.py", "paper.py", "handwriting.py", "model.py"];
const assets = [
  ...modules.map(name => "scripts/" + name),
  "assets/profile/profile.json",
  "assets/profile/graphite.png",
];
const wheel = "pymupdf_lite-2.1-cp313-abi3-pyemscripten_2025_0_wasm32.whl";

function progress(message) {
  self.postMessage({ type: "progress", message });
}

async function loadEngine() {
  progress("Loading the PDF engine…");
  const runtime = new URL("./runtime/", self.location.href);
  importScripts(new URL("pyodide.js", runtime).href);
  const py = await loadPyodide({ indexURL: runtime.href });
  await py.loadPackage(["numpy", "opencv-python", new URL(wheel, runtime).href]);
  progress("Loading the handwriting samples…");
  const fs = py.FS;
  fs.mkdirTree("/engine/scripts");
  fs.mkdirTree("/engine/assets/profile");
  await Promise.all(assets.map(async path => {
    const res = await fetch(new URL("./engine/" + path, self.location.href));
    if (!res.ok) throw new Error("Could not load a handwriting file.");
    fs.writeFile("/engine/" + path, new Uint8Array(await res.arrayBuffer()));
  }));
  return py;
}

const convertPDF = `
import json, sys
from pathlib import Path
import pymupdf
sys.path.insert(0, "/engine/scripts")
from render_pdf import convert

def render_uploaded_pdf():
    source = Path("/tmp/source.pdf")
    try:
        with pymupdf.open(source) as original:
            if not original.is_pdf:
                return {"error": "Choose a PDF file."}
            if original.needs_pass:
                return {"error": "This PDF is password-protected. Unlock it and try again."}
            if not original.page_count:
                return {"error": "This PDF has no pages."}
            if original.page_count > 40:
                return {"error": "This PDF has more than 40 pages. Split it and convert one part at a time."}
    except (RuntimeError, ValueError):
        return {"error": "This PDF could not be opened. Try exporting a fresh copy."}
    try:
        report = convert(source, "/tmp/handwritten.pdf", keep_unconverted_prose=True)
    except (ValueError, RuntimeError, OSError) as exc:
        return {"error": str(exc)}
    if not report["handwritten_characters"]:
        return {"error": "No text could be converted. Choose a typed PDF with selectable text and room for handwriting."}
    return {
        "pages": len(report["pages"]),
        "handwritten": report["handwritten_characters"],
        "retained": sum(page["retained_source_characters"] for page in report["pages"]),
        "retainedRegions": len(report["retained_regions"]),
    }

json.dumps(render_uploaded_pdf())
`;

self.onmessage = async ({ data }) => {
  if (data.type !== "convert") return;
  self.onmessage = null;
  let running = false;
  try {
    const py = await loadEngine();
    progress("Converting your PDF…");
    running = true;
    py.FS.writeFile("/tmp/source.pdf", new Uint8Array(data.input));
    const result = JSON.parse(await py.runPythonAsync(convertPDF));
    if (result.error) {
      self.postMessage({ type: "error", message: result.error, status: 422 });
    } else {
      const pdf = py.FS.readFile("/tmp/handwritten.pdf");
      self.postMessage({ type: "done", ...result, pdf: pdf.buffer }, [pdf.buffer]);
    }
  } catch (error) {
    console.error("Handwriting engine error", error.name, error.message);
    const message = running
      ? "The browser could not finish this PDF. Try a smaller document or reopen this page."
      : "The handwriting engine could not load. Check your connection and try again.";
    self.postMessage({ type: "error", status: 503, message });
  } finally {
    self.close();
  }
};
