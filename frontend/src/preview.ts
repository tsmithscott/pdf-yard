/** Page thumbnails rendered in the browser with pdf.js. Loaded on demand so
 * the home page and the simple tools don't pay for it. */
import type { PDFDocumentProxy } from "pdfjs-dist";

export interface Preview {
  pageCount: number;
  /** Page size in points as the reader sees it (rotation applied). */
  size(index: number): Promise<{ width: number; height: number }>;
  /** Render page `index` (0-based) so its longer side is about `maxPx` CSS pixels. */
  render(index: number, maxPx: number): Promise<HTMLCanvasElement>;
  destroy(): void;
}

let lib: Promise<typeof import("pdfjs-dist")> | null = null;

function load() {
  lib ??= Promise.all([import("pdfjs-dist"), import("pdfjs-dist/build/pdf.worker.min.mjs?url")]).then(([pdfjs, worker]) => {
    pdfjs.GlobalWorkerOptions.workerSrc = worker.default;
    return pdfjs;
  });
  return lib;
}

export async function openPreview(file: File): Promise<Preview> {
  const pdfjs = await load();
  const task = pdfjs.getDocument({ data: new Uint8Array(await file.arrayBuffer()) });
  const doc: PDFDocumentProxy = await task.promise;
  return {
    pageCount: doc.numPages,
    async size(index) {
      const vp = (await doc.getPage(index + 1)).getViewport({ scale: 1 });
      return { width: vp.width, height: vp.height };
    },
    async render(index, maxPx) {
      const page = await doc.getPage(index + 1);
      const base = page.getViewport({ scale: 1 });
      const ratio = window.devicePixelRatio || 1;
      const scale = (maxPx / Math.max(base.width, base.height)) * ratio;
      const viewport = page.getViewport({ scale });
      const canvas = document.createElement("canvas");
      canvas.width = Math.ceil(viewport.width);
      canvas.height = Math.ceil(viewport.height);
      canvas.style.width = `${viewport.width / ratio}px`;
      canvas.style.height = `${viewport.height / ratio}px`;
      await page.render({ canvas, viewport }).promise;
      return canvas;
    },
    destroy() {
      void task.destroy();
    },
  };
}
