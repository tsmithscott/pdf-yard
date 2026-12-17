/** Page-level views built on pdf.js thumbnails: the Organize page grid and the Crop preview. */
import { h } from "./dom";
import { openPreview, type Preview } from "./preview";

/** Rotate a thumbnail, shrinking it when sideways so it still fits its square-ish slot. */
const turn = (deg: number) => `rotate(${deg}deg)${deg % 180 ? " scale(0.75)" : ""}`;

interface Item {
  key: number;
  page: number | null; // 0-based source page, null = blank
  rotate: number;
}

export interface PageGrid {
  el: HTMLElement;
  load(file: File | undefined): Promise<void>;
  reset(): void;
  /** What the server needs: 1-based pages, null for blank. */
  layout(): { page: number | null; rotate: number }[];
}

export function pageGrid(): PageGrid {
  const el = h("div", { class: "page-grid", "aria-live": "polite" });
  let preview: Preview | null = null;
  let items: Item[] = [];
  let thumbs = new Map<number, string>();
  let nextKey = 0;
  let generation = 0;
  let dragKey = -1;

  const fresh = (count: number) => Array.from({ length: count }, (_, i): Item => ({ key: nextKey++, page: i, rotate: 0 }));

  function card(item: Item, index: number): HTMLElement {
    const thumb = h("div", { class: "thumb" });
    if (item.page === null) thumb.append(h("div", { class: "blank" }, "Blank page"));
    else {
      const src = thumbs.get(item.page);
      thumb.append(src ? h("img", { src, alt: `Page ${item.page + 1}` }) : h("div", { class: "loading" }, "…"));
    }
    (thumb.firstElementChild as HTMLElement).style.transform = turn(item.rotate);
    const act = (title: string, label: string, fn: () => void) => h("button", { class: "icon-btn", type: "button", title, "aria-label": title, onclick: fn }, label);
    const node = h(
      "figure",
      { class: "page-card", draggable: "true", "data-key": String(item.key) },
      thumb,
      h("figcaption", {}, item.page === null ? "Blank" : `Page ${item.page + 1}`),
      h(
        "div",
        { class: "page-actions" },
        act("Rotate", "↻", () => ((item.rotate = (item.rotate + 90) % 360), render())),
        act("Duplicate", "⧉", () => (items.splice(index + 1, 0, { ...item, key: nextKey++ }), render())),
        act("Add blank page after", "+", () => (items.splice(index + 1, 0, { key: nextKey++, page: null, rotate: 0 }), render())),
        act("Delete", "✕", () => (items.splice(index, 1), render())),
      ),
    );
    node.addEventListener("dragstart", (e) => {
      dragKey = item.key;
      (e as DragEvent).dataTransfer?.setData("text/plain", String(item.key));
      node.classList.add("dragging");
    });
    node.addEventListener("dragend", () => node.classList.remove("dragging"));
    node.addEventListener("dragover", (e) => {
      if (dragKey < 0) return;
      e.preventDefault();
      e.stopPropagation();
    });
    node.addEventListener("drop", (e) => {
      if (dragKey < 0) return;
      e.preventDefault();
      e.stopPropagation();
      const from = items.findIndex((i) => i.key === dragKey);
      const [moved] = items.splice(from, 1);
      items.splice(items.indexOf(item) + (from <= index ? 1 : 0), 0, moved);
      dragKey = -1;
      render();
    });
    return node;
  }

  function render() {
    el.replaceChildren(...items.map(card));
    if (preview && !items.length) el.append(h("p", { class: "muted" }, "Every page has been removed. Use Reset changes to start again."));
  }

  async function renderThumbs(doc: Preview, gen: number) {
    for (let i = 0; i < doc.pageCount; i++) {
      if (gen !== generation) return;
      const canvas = await doc.render(i, 160);
      if (gen !== generation) return;
      thumbs.set(i, canvas.toDataURL("image/png"));
      for (const img of el.querySelectorAll<HTMLElement>(".page-card")) {
        const item = items.find((it) => String(it.key) === img.dataset.key);
        if (item?.page !== i) continue;
        const pic = h("img", { src: thumbs.get(i)!, alt: `Page ${i + 1}` });
        pic.style.transform = turn(item.rotate);
        img.querySelector(".thumb")!.replaceChildren(pic);
      }
    }
  }

  return {
    el,
    async load(file) {
      const gen = ++generation;
      preview?.destroy();
      preview = null;
      items = [];
      thumbs = new Map();
      el.replaceChildren();
      if (!file) return;
      el.append(h("p", { class: "muted" }, "Reading pages…"));
      try {
        const doc = await openPreview(file);
        if (gen !== generation) return doc.destroy();
        preview = doc;
        items = fresh(doc.pageCount);
        render();
        await renderThumbs(doc, gen);
      } catch {
        el.replaceChildren(h("p", { class: "error" }, "This PDF can't be previewed. It may be password protected or damaged."));
      }
    },
    reset() {
      if (!preview) return;
      items = fresh(preview.pageCount);
      render();
    },
    layout: () => items.map((i) => ({ page: i.page === null ? null : i.page + 1, rotate: i.rotate })),
  };
}

export interface CropPreview {
  el: HTMLElement;
  load(file: File | undefined): Promise<void>;
  show(margins: { top: number; right: number; bottom: number; left: number } | null): void;
}

const PT_PER_MM = 72 / 25.4;

export function cropPreview(): CropPreview {
  const frame = h("div", { class: "crop-frame" });
  const box = h("div", { class: "crop-box" });
  const caption = h("figcaption", { class: "muted" });
  const el = h("figure", { class: "crop-preview", hidden: true }, frame, caption);
  let size = { width: 0, height: 0 };
  let current: Parameters<CropPreview["show"]>[0] = null;

  function show(m: typeof current) {
    current = m;
    if (!size.width) return;
    box.hidden = !m;
    if (!m) {
      caption.textContent = "Page 1. White space is found and trimmed on each page.";
      return;
    }
    const pct = (mm: number, of: number) => `${Math.min(100, ((mm * PT_PER_MM) / of) * 100)}%`;
    Object.assign(box.style, { top: pct(m.top, size.height), bottom: pct(m.bottom, size.height), left: pct(m.left, size.width), right: pct(m.right, size.width) });
    const w = size.width / PT_PER_MM - m.left - m.right;
    const hgt = size.height / PT_PER_MM - m.top - m.bottom;
    caption.textContent = `Page 1 preview. Result: ${Math.max(0, Math.round(w))} × ${Math.max(0, Math.round(hgt))} mm.`;
  }

  return {
    el,
    async load(file) {
      el.hidden = true;
      size = { width: 0, height: 0 };
      if (!file) return;
      try {
        const doc = await openPreview(file);
        size = await doc.size(0);
        const canvas = await doc.render(0, 420);
        doc.destroy();
        frame.replaceChildren(canvas, box);
        el.hidden = false;
        show(current);
      } catch {
        /* preview is optional */
      }
    },
    show,
  };
}
