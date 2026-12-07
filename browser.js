(() => {
  const workerURL = new URL("worker.js", document.currentScript.src);

  function errorResponse(message, status) {
    return new Response(JSON.stringify({ error: message }), {
      status, headers: { "Content-Type": "application/json" },
    });
  }

  // Match the upload form's Response interface. The file never enters a request body.
  async function convert(file, { signal, onProgress } = {}) {
    signal?.throwIfAborted();
    if (!file.size) return errorResponse("This PDF is empty.", 422);
    if (file.size > 20 * 1024 * 1024) return errorResponse("Choose a PDF of 20 MiB or less.", 413);
    const input = await file.arrayBuffer();
    signal?.throwIfAborted();
    return new Promise((resolve, reject) => {
      const worker = new Worker(workerURL);
      function stop() {
        worker.terminate();
        signal?.removeEventListener("abort", abort);
      }
      function abort() {
        stop();
        reject(new DOMException("Conversion cancelled.", "AbortError"));
      }
      signal?.addEventListener("abort", abort, { once: true });
      worker.onerror = () => {
        stop();
        resolve(errorResponse("The browser could not start the PDF engine. Reload the page and try again.", 503));
      };
      worker.onmessage = ({ data }) => {
        if (data.type === "progress") {
          onProgress?.(data.message);
          return;
        }
        stop();
        if (data.type === "error") {
          resolve(errorResponse(data.message, data.status));
          return;
        }
        resolve(new Response(data.pdf, { headers: {
          "Content-Type": "application/pdf",
          "X-Handwritten-Characters": String(data.handwritten),
          "X-Retained-Regions": String(data.retainedRegions),
          "X-Page-Count": String(data.pages),
        } }));
      };
      worker.postMessage({ type: "convert", input }, [input]);
    });
  }

  window.HandwritingBrowser = { convert };
})();
