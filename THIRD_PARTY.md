# Third-party browser runtime

The handwriting website uses these unmodified open-source distributions. Versioned source, build instructions and license terms are available at the links below. Python wheels retain the notices and license texts supplied by their projects.

| Component | Distribution included in this site | Source and notices |
| --- | --- | --- |
| Pyodide 0.29.4 | Browser Python loader, Emscripten/WebAssembly runtime, standard library and package lock | [Pyodide source and build instructions](https://github.com/pyodide/pyodide/tree/0.29.4) · [MPL 2.0 and third-party notices](https://github.com/pyodide/pyodide/blob/0.29.4/LICENSE) |
| CPython 3.13.2 | Python interpreter and standard library, compiled by Pyodide | [CPython source](https://github.com/python/cpython/tree/v3.13.2) · [PSF and component license texts](https://github.com/python/cpython/blob/v3.13.2/LICENSE) |
| NumPy 2.2.5 | Pyodide NumPy wheel | [NumPy source](https://github.com/numpy/numpy/tree/v2.2.5) · [BSD license and bundled notices](https://github.com/numpy/numpy/blob/v2.2.5/LICENSE.txt) |
| OpenCV 4.11.0.86 | Pyodide opencv-python wheel | [Python package source](https://github.com/opencv/opencv-python/tree/86) · [OpenCV 4.11.0 source and Apache 2.0 license](https://github.com/opencv/opencv/tree/4.11.0) |
| PyMuPDF Lite 2.1 and MuPDF | Artifex WebAssembly wheel for PyEmscripten 2025.0 | [Exact distribution and source archive](https://pypi.org/project/pymupdf-lite/2.1/#files) · [PyMuPDF source and build instructions](https://github.com/pymupdf/PyMuPDF/tree/2.1) · [AGPL 3.0 license](https://github.com/pymupdf/PyMuPDF/blob/2.1/COPYING) |

Browser-facing handwriting engine sources are served in [engine/scripts/](engine/scripts/render_pdf.py).
