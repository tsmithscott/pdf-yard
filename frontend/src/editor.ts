/** In-browser page editor used by Edit, Sign and Redact. Pages are rendered
 * with pdf.js; objects sit on a layer above each page and are stored as
 * fractions of the page (0..1 from the top-left, as the reader sees it), which
 * is what the server's /api/edit and /api/redact take. Sizes that have to
 * match the PDF (font size, stroke width) are in points and scaled with the
 * page through the --s CSS variable (CSS pixels per point). */
import { h } from "./dom";
import { openPreview, type Preview } from "./preview";
import { createTextLayer, type SourceLine, type TextLayer } from "./textlayer";

export type Kind = "text" | "image" | "rect" | "ellipse" | "line" | "arrow" | "pen" | "whiteout" | "highlight" | "note" | "redact" | "retext";
export type ToolId = "select" | "text" | "image" | "rect" | "ellipse" | "line" | "arrow" | "pen" | "whiteout" | "highlight" | "note" | "redact" | "stamp" | "date";
export type Font = "helvetica" | "times" | "courier";

export interface EdObj {
  id: number;
  page: number; // 0-based
  kind: Kind;
  x: number;
  y: number;
  w: number;
  h: number;
  color: string;
  fill: string | null;
  width: number; // stroke, points
  opacity: number;
  text: string;
  size: number; // font size, points
  font: Font;
  bold: boolean;
  italic: boolean;
  image?: Blob;
  src?: string;
  points?: [number, number][];
  /** For "retext": the line of the document whose text becomes `text`. */
  line?: SourceLine;
  align?: Align;
}

/** Which end of a changed line stays put when its length changes. */
export type Align = "left" | "center" | "right";

const EDIT_TEXT_HINT = "Click any text in the document to change it. Click an item you added to select it, drag to move, drag the corner to resize.";

const TOOLS: Record<ToolId, [label: string, icon: string, hint: string]> = {
  select: ["Select", "⬚", "Click an item to select it, drag to move, drag the corner to resize. Double-click text to edit it."],
  text: ["Text", "T", "Click where the text should start, then type."],
  image: ["Image", "🖼", "Choose a picture, then click where it should go."],
  rect: ["Box", "▭", "Drag to draw a rectangle."],
  ellipse: ["Circle", "◯", "Drag to draw an ellipse."],
  line: ["Line", "╱", "Drag to draw a straight line."],
  arrow: ["Arrow", "➚", "Drag from the tail to the point."],
  pen: ["Draw", "✎", "Draw freehand."],
  highlight: ["Highlight", "▮", "Drag over text to highlight it."],
  note: ["Note", "💬", "Click to add a comment. Other PDF readers show it as a sticky note."],
  whiteout: ["Whiteout", "◻", "Drag to cover something with white. To remove content for good, use Redact PDF."],
  redact: ["Mark area", "■", "Drag over everything that must be removed."],
  stamp: ["Place", "✍", "Click the page to place it."],
  date: ["Date", "📅", "Click to add today's date."],
};

export const FONT_CSS: Record<Font, string> = {
  helvetica: '"Liberation Sans", Arial, Helvetica, sans-serif',
  times: '"Liberation Serif", "Times New Roman", Times, serif',
  courier: '"Liberation Mono", "Courier New", Courier, monospace',
};

type Style = Pick<EdObj, "color" | "fill" | "width" | "opacity" | "size" | "font" | "bold" | "italic">;
const BASE: Style = { color: "#000000", fill: null, width: 2, opacity: 1, size: 14, font: "helvetica", bold: false, italic: false };
const START_STYLES: Partial<Record<Kind, Partial<Style>>> = {
  rect: { color: "#d93025" },
  ellipse: { color: "#d93025" },
  line: { color: "#d93025" },
  arrow: { color: "#d93025" },
  pen: { color: "#1a5fd0" },
  highlight: { color: "#ffe14d" },
  note: { color: "#f5c518" },
  redact: { color: "#000000" },
};

const BOX_KINDS = new Set<Kind>(["rect", "ellipse", "whiteout", "highlight", "redact"]);
const LINE_KINDS = new Set<Kind>(["line", "arrow", "pen"]);
/** Tools that stay active after use, because they're usually used many times in a row. */
const STICKY = new Set<ToolId>(["pen", "highlight", "redact"]);

interface Page {
  el: HTMLElement;
  layer: HTMLElement;
  w: number; // points
  h: number;
  rendered: boolean;
  base?: HTMLCanvasElement; // the page as it is in the file
  note: HTMLElement; // next to the page number
}

export interface Stamp {
  blob: Blob;
  src: string;
  aspect: number; // height / width in pixels
  width: number; // default width as a fraction of the page
}

export interface EditorOptions {
  tools: ToolId[];
  /** Let the reader click text that is already in the document and change it. */
  editText?: boolean;
  /** Called when the list of objects changes. */
  onChange?(): void;
}

export interface Editor {
  main: HTMLElement;
  /** Style settings for the selection or the active tool. */
  props: HTMLElement;
  load(file: File | undefined): Promise<void>;
  objects(): EdObj[];
  add(o: Partial<EdObj> & { page: number; kind: Kind }): EdObj;
  removeAll(kind?: Kind): void;
  setTool(tool: ToolId): void;
  /** Arm the place tool with a picture; `source` is the toolbar button to show as active. */
  setStamp(stamp: Stamp | null, source?: ToolId): void;
  pageCount(): number;
  /** Append objects (JSON) and their images to a request. */
  collect(form: FormData): void;
}

let nextId = 1;

export function createEditor(opts: EditorOptions): Editor {
  let tool: ToolId = "select";
  let objs: EdObj[] = [];
  let pages: Page[] = [];
  let preview: Preview | null = null;
  let generation = 0;
  let selected: EdObj | null = null;
  let editing: EdObj | null = null;
  let stamp: Stamp | null = null;
  let stampSource: ToolId = "stamp";
  const els = new Map<number, HTMLElement>();
  const history: EdObj[][] = [];
  const styles: Partial<Record<Kind, Style>> = {};
  const styleFor = (k: Kind): Style => (styles[k] ??= { ...BASE, ...START_STYLES[k] });

  const imagePicker = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp,image/gif", hidden: true });
  const hint = h("p", { class: "ed-hint muted" });
  const undoBtn = h("button", { class: "ed-tool", type: "button", title: "Undo (Ctrl+Z)", disabled: true, onclick: () => undo() }, h("span", {}, "↶"), h("small", {}, "Undo"));
  const toolButtons = new Map<ToolId, HTMLButtonElement>();
  const toolbar = h("div", { class: "ed-toolbar", role: "toolbar", "aria-label": "Editing tools" });
  for (const id of opts.tools) {
    const [label, icon] = TOOLS[id];
    const b = h("button", { class: "ed-tool", type: "button", title: label, "aria-pressed": "false", onclick: () => (id === "image" ? imagePicker.click() : setTool(id)) }, h("span", {}, icon), h("small", {}, label));
    toolButtons.set(id, b);
    toolbar.append(b);
  }
  toolbar.append(undoBtn, imagePicker);
  const pageList = h("div", { class: "ed-pages" });
  const main = h("div", { class: "editor", hidden: true }, toolbar, hint, pageList);
  const text: TextLayer | null = opts.editText
    ? createTextLayer({
        props: () => renderProps(),
        edits: (page) => objs.filter((o) => o.kind === "retext" && o.page === page),
        set(page, line, value, align) {
          checkpoint();
          objs = objs.filter((o) => o.line !== line);
          if (value !== line.text) objs.push({ id: nextId++, page, x: 0, y: 0, w: 0, h: 0, ...BASE, kind: "retext", line, text: value, align });
          opts.onChange?.();
        },
      })
    : null;
  const props = h("div", { class: "options ed-props" });

  imagePicker.addEventListener("change", async () => {
    const file = imagePicker.files?.[0];
    imagePicker.value = "";
    if (!file) return;
    const s = await makeStamp(file, 0.3);
    if (s) setStamp(s, "image");
  });

  // ---- tools and selection ----

  function setTool(t: ToolId) {
    if (t === "stamp" && !stamp) t = "select";
    tool = t;
    for (const [id, b] of toolButtons) b.setAttribute("aria-pressed", String(id === t || (t === "stamp" && id === stampSource)));
    main.dataset.tool = t;
    hint.textContent = text && t === "select" ? EDIT_TEXT_HINT : TOOLS[t][2];
    if (t !== "select") select(null);
    else renderProps();
  }

  function setStamp(s: Stamp | null, source: ToolId = "stamp") {
    stamp = s;
    stampSource = source;
    setTool(s ? "stamp" : "select");
  }

  function select(o: EdObj | null) {
    if (editing && editing !== o) stopEditing();
    text?.select(null);
    selected = o;
    for (const [id, el] of els) el.classList.toggle("selected", id === o?.id);
    renderProps();
  }

  function checkpoint() {
    history.push(objs.map((o) => ({ ...o, points: o.points?.map((p) => [...p] as [number, number]) })));
    if (history.length > 100) history.shift();
    undoBtn.disabled = false;
  }

  function undo() {
    const prev = history.pop();
    undoBtn.disabled = !history.length;
    if (!prev) return;
    stopEditing();
    text?.select(null);
    objs = prev;
    selected = null;
    repaintAll();
    renderProps();
    opts.onChange?.();
  }

  function remove(o: EdObj) {
    checkpoint();
    objs = objs.filter((x) => x !== o);
    els.get(o.id)?.remove();
    els.delete(o.id);
    if (selected === o) select(null);
    opts.onChange?.();
  }

  // ---- objects ----

  function add(partial: Partial<EdObj> & { page: number; kind: Kind }): EdObj {
    const o: EdObj = { id: nextId++, x: 0, y: 0, w: 0, h: 0, text: "", ...styleFor(partial.kind), ...partial };
    if (o.points) fitToPoints(o);
    objs.push(o);
    paint(o);
    opts.onChange?.();
    return o;
  }

  function fitToPoints(o: EdObj) {
    const pts = o.points!;
    const page = pages[o.page];
    const padX = page ? (o.width * 2 + 4) / page.w : 0.01;
    const padY = page ? (o.width * 2 + 4) / page.h : 0.01;
    const xs = pts.map((p) => p[0]);
    const ys = pts.map((p) => p[1]);
    o.x = Math.min(...xs) - padX;
    o.y = Math.min(...ys) - padY;
    o.w = Math.max(...xs) - Math.min(...xs) + 2 * padX;
    o.h = Math.max(...ys) - Math.min(...ys) + 2 * padY;
  }

  function linePath(o: EdObj, page: Page): string {
    const pts = o.points!.map(([x, y]) => [x * page.w, y * page.h]);
    let d = `M${pts[0][0]} ${pts[0][1]}` + pts.slice(1).map(([x, y]) => `L${x} ${y}`).join("");
    if (o.kind === "arrow") {
      const [x0, y0] = pts[pts.length - 2];
      const [x1, y1] = pts[pts.length - 1];
      const a = Math.atan2(y1 - y0, x1 - x0);
      const size = Math.max(8, o.width * 4);
      const p = (s: number) => {
        const b = a + Math.PI - s * (25 * Math.PI) / 180;
        return `${x1 + size * Math.cos(b)} ${y1 + size * Math.sin(b)}`;
      };
      d += `M${x1} ${y1}L${p(-1)}L${p(1)}Z`;
    }
    return d;
  }

  function paint(o: EdObj) {
    if (o.kind === "retext") return; // drawn by the text layer
    const page = pages[o.page];
    if (!page) return;
    let el = els.get(o.id);
    if (!el) {
      el = h("div", { class: `ed-obj ed-${o.kind}`, "data-id": String(o.id) });
      els.set(o.id, el);
      page.layer.append(el);
    }
    el.classList.toggle("selected", selected === o);
    const s = el.style;
    s.left = `${o.x * 100}%`;
    s.top = `${o.y * 100}%`;
    s.opacity = String(o.opacity);
    const sized = o.kind !== "text" && o.kind !== "note";
    s.width = sized ? `${o.w * 100}%` : "";
    s.height = sized ? `${o.h * 100}%` : "";
    s.color = o.color;
    let body: Node | null = null;
    if (o.kind === "text") {
      let span = el.querySelector<HTMLElement>(".ed-body");
      if (!span) {
        span = h("span", { class: "ed-body" });
        el.replaceChildren(span, h("button", { class: "ed-del", type: "button", title: "Delete", "aria-label": "Delete", tabindex: "-1" }, "✕"));
      }
      if (editing !== o) span.textContent = o.text;
      Object.assign(s, { fontFamily: FONT_CSS[o.font], fontSize: `calc(var(--s) * ${o.size}px)`, fontWeight: o.bold ? "700" : "400", fontStyle: o.italic ? "italic" : "normal" });
    } else if (o.kind === "image") {
      body = h("img", { src: o.src!, alt: "", draggable: "false" });
    } else if (o.kind === "rect" || o.kind === "ellipse") {
      s.borderWidth = `calc(var(--s) * ${o.width}px)`;
      s.background = o.fill ?? "transparent";
    } else if (o.kind === "highlight" || o.kind === "redact") {
      s.background = o.color;
    } else if (o.kind === "note") {
      s.background = o.color;
      el.title = o.text || "Empty note";
      body = h("span", {}, "💬");
    } else if (LINE_KINDS.has(o.kind)) {
      const ns = "http://www.w3.org/2000/svg";
      const svg = document.createElementNS(ns, "svg");
      svg.setAttribute("viewBox", `${o.x * page.w} ${o.y * page.h} ${o.w * page.w} ${o.h * page.h}`);
      svg.setAttribute("preserveAspectRatio", "none");
      const d = linePath(o, page);
      const hit = document.createElementNS(ns, "path");
      hit.setAttribute("d", d);
      hit.setAttribute("class", "hit");
      hit.setAttribute("stroke-width", String(Math.max(10, o.width + 8)));
      const path = document.createElementNS(ns, "path");
      path.setAttribute("d", d);
      path.setAttribute("stroke", o.color);
      path.setAttribute("stroke-width", String(o.width));
      path.setAttribute("fill", o.kind === "arrow" ? o.color : "none");
      svg.append(hit, path);
      body = svg;
    }
    if (o.kind === "text") return;
    el.replaceChildren(...(body ? [body] : []), h("button", { class: "ed-del", type: "button", title: "Delete", "aria-label": "Delete", tabindex: "-1" }, "✕"));
    if (o.kind !== "note") el.append(h("span", { class: "ed-handle", "aria-hidden": "true" }));
  }

  function repaintAll() {
    for (const el of els.values()) el.remove();
    els.clear();
    for (const o of objs) paint(o);
    text?.sync();
  }

  // ---- text editing ----

  function startEditing(o: EdObj) {
    const el = els.get(o.id)?.querySelector<HTMLElement>(".ed-body");
    if (!el) return;
    editing = o;
    el.textContent = o.text;
    try {
      el.contentEditable = "plaintext-only";
    } catch {
      el.contentEditable = "true";
    }
    el.focus();
    const range = document.createRange();
    range.selectNodeContents(el);
    getSelection()?.removeAllRanges();
    getSelection()?.addRange(range);
    el.oninput = () => (o.text = el.innerText.replace(/\n$/, ""));
    el.onblur = () => stopEditing();
  }

  function stopEditing() {
    const o = editing;
    if (!o) return;
    editing = null;
    const el = els.get(o.id)?.querySelector<HTMLElement>(".ed-body");
    if (el) {
      el.contentEditable = "false";
      el.oninput = el.onblur = null;
    }
    if (!o.text.trim()) remove(o);
    else paint(o);
  }

  // ---- pointer input ----

  function frac(page: Page, e: PointerEvent): [number, number] {
    const r = page.layer.getBoundingClientRect();
    return [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height];
  }

  function attach(page: Page, index: number) {
    const layer = page.layer;
    let drag: null | { mode: "move" | "resize" | "create"; obj: EdObj; start: [number, number]; orig: EdObj } = null;

    layer.addEventListener("pointerdown", (e) => {
      if (e.button !== 0) return;
      const target = e.target as HTMLElement;
      const objEl = target.closest<HTMLElement>(".ed-obj");
      const hitObj = objEl ? objs.find((o) => String(o.id) === objEl.dataset.id) : undefined;
      if (hitObj && hitObj === editing) return; // clicks inside text being edited
      if (text && tool === "select" && !hitObj) {
        if (text.isEditing(target)) return; // moving the caret
        const line = text.at(target);
        if (line) {
          e.preventDefault();
          select(null);
          text.edit(line, e);
          return;
        }
      }
      const p = frac(page, e);
      if (target.closest(".ed-del") && hitObj) {
        e.preventDefault();
        remove(hitObj);
        return;
      }
      if (tool === "select" || (hitObj && hitObj === selected)) {
        if (!hitObj) return select(null);
        e.preventDefault();
        select(hitObj);
        checkpoint();
        drag = { mode: target.closest(".ed-handle") ? "resize" : "move", obj: hitObj, start: p, orig: { ...hitObj, points: hitObj.points?.map((q) => [...q] as [number, number]) } };
        layer.setPointerCapture(e.pointerId);
        return;
      }
      e.preventDefault();
      checkpoint();
      const [x, y] = p;
      if (tool === "text" || tool === "date") {
        const text = tool === "date" ? new Date().toLocaleDateString() : "";
        const style = styleFor("text");
        const o = add({ page: index, kind: "text", x, y: y - (style.size * 0.6) / page.h, text });
        if (!STICKY.has(tool)) setTool("select");
        select(o);
        if (!text) startEditing(o);
        return;
      }
      if (tool === "note") {
        const o = add({ page: index, kind: "note", x, y });
        setTool("select");
        select(o);
        props.querySelector<HTMLTextAreaElement>("textarea")?.focus();
        return;
      }
      if (tool === "stamp" && stamp) {
        const w = stamp.width;
        const hgt = (w * stamp.aspect * page.w) / page.h;
        const o = add({ page: index, kind: "image", x: x - w / 2, y: y - hgt / 2, w, h: hgt, image: stamp.blob, src: stamp.src });
        setTool("select");
        select(o);
        return;
      }
      const kind = tool as Kind;
      const o = add(LINE_KINDS.has(kind) ? { page: index, kind, points: [[x, y], [x, y]] } : { page: index, kind, x, y, w: 0, h: 0 });
      drag = { mode: "create", obj: o, start: p, orig: { ...o } };
      layer.setPointerCapture(e.pointerId);
    });

    layer.addEventListener("pointermove", (e) => {
      if (!drag) return;
      const [px, py] = frac(page, e);
      const [sx, sy] = drag.start;
      const o = drag.obj;
      const orig = drag.orig;
      if (drag.mode === "move") {
        const dx = px - sx;
        const dy = py - sy;
        o.x = orig.x + dx;
        o.y = orig.y + dy;
        if (orig.points) o.points = orig.points.map(([a, b]) => [a + dx, b + dy]);
      } else if (drag.mode === "resize") {
        let nw = Math.max(0.01, orig.w + px - sx);
        let nh = Math.max(0.01, orig.h + py - sy);
        if (o.kind === "image" && !e.shiftKey) nh = (nw * orig.h) / orig.w; // keep proportions unless Shift is held
        if (orig.points) {
          const fx = nw / orig.w;
          const fy = nh / orig.h;
          o.points = orig.points.map(([a, b]) => [orig.x + (a - orig.x) * fx, orig.y + (b - orig.y) * fy]);
        }
        o.w = nw;
        o.h = nh;
        if (o.points) fitToPoints(o);
        nw = o.w;
      } else if (o.kind === "pen") {
        const last = o.points![o.points!.length - 1];
        if (Math.hypot(px - last[0], py - last[1]) > 0.002) o.points!.push([px, py]);
        fitToPoints(o);
      } else if (LINE_KINDS.has(o.kind)) {
        o.points = [o.points![0], [px, py]];
        fitToPoints(o);
      } else {
        o.x = Math.min(px, sx);
        o.y = Math.min(py, sy);
        o.w = Math.abs(px - sx);
        o.h = Math.abs(py - sy);
      }
      paint(o);
    });

    const end = () => {
      if (!drag) return;
      const { mode, obj: o } = drag;
      drag = null;
      if (mode !== "create") return void opts.onChange?.();
      // A click without a drag: give the new item a sensible size.
      if (BOX_KINDS.has(o.kind) && (o.w < 0.005 || o.h < 0.005)) {
        o.w = o.kind === "highlight" || o.kind === "redact" ? 0.25 : 0.2;
        o.h = o.kind === "highlight" || o.kind === "redact" ? 18 / page.h : 0.1;
      } else if ((o.kind === "line" || o.kind === "arrow") && o.points && Math.hypot(o.points[1][0] - o.points[0][0], o.points[1][1] - o.points[0][1]) < 0.005) {
        o.points[1] = [o.points[0][0] + 0.2, o.points[0][1]];
        fitToPoints(o);
      } else if (o.kind === "pen" && o.points!.length < 3 && Math.hypot(o.points![1][0] - o.points![0][0], o.points![1][1] - o.points![0][1]) < 0.002) {
        history.pop();
        objs = objs.filter((x) => x !== o);
        els.get(o.id)?.remove();
        els.delete(o.id);
        return;
      }
      paint(o);
      if (!STICKY.has(tool)) {
        setTool("select");
        select(o);
      }
      opts.onChange?.();
    };
    layer.addEventListener("pointerup", end);
    layer.addEventListener("pointercancel", end);
    layer.addEventListener("dblclick", (e) => {
      const objEl = (e.target as HTMLElement).closest<HTMLElement>(".ed-text");
      const o = objEl && objs.find((x) => String(x.id) === objEl.dataset.id);
      if (o) startEditing(o);
    });
  }

  document.addEventListener("keydown", (e) => {
    if (!main.isConnected || main.hidden) return;
    const typing = (e.target as HTMLElement).closest("input, textarea, select, [contenteditable='true'], [contenteditable='plaintext-only']");
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z" && !typing) {
      e.preventDefault();
      undo();
    } else if ((e.key === "Delete" || e.key === "Backspace") && text?.selected() && !typing) {
      e.preventDefault();
      text.clear();
    } else if ((e.key === "Delete" || e.key === "Backspace") && selected && !typing) {
      e.preventDefault();
      remove(selected);
    } else if (e.key === "Escape") {
      if (editing) stopEditing();
      else if (tool !== "select") setTool("select");
      else select(null);
    }
  });

  // ---- property panel ----

  function renderProps() {
    if (text?.selected()) {
      props.replaceChildren(...text.panel());
      return;
    }
    const o = selected;
    const kind: Kind | null = o ? o.kind : tool in TOOLS && !["select", "stamp", "image"].includes(tool) ? (tool === "date" ? "text" : (tool as Kind)) : null;
    props.replaceChildren();
    if (!kind) {
      props.append(h("small", { class: "muted" }, text ? "Click text in the document to change it, or select an item you added." : "Select an item on the page to change or delete it."));
      return;
    }
    const target: Style = o ?? styleFor(kind);
    const set = <K extends keyof Style>(key: K, value: Style[K]) => {
      if (o) {
        if (history.length === 0 || lastSet !== `${o.id}:${key}`) checkpoint();
        lastSet = `${o.id}:${key}`;
        o[key] = value as EdObj[K];
        paint(o);
      }
      styleFor(kind)[key] = value;
    };
    const title = o && o.kind !== "retext" ? `Selected: ${TOOLS[o.kind][0].toLowerCase()}` : TOOLS[tool][0];
    props.append(h("h3", { class: "ed-props-title" }, title));
    const row = (...kids: HTMLElement[]) => h("div", { class: "row" }, ...kids);
    const fieldOf = (label: string, input: HTMLElement) => h("label", { class: "field" }, h("span", {}, label), input);

    if (!["image", "whiteout"].includes(kind)) {
      const color = h("input", { type: "color", value: target.color, oninput: () => set("color", color.value) });
      props.append(fieldOf(kind === "redact" ? "Box colour" : "Colour", color));
    }
    if (kind === "rect" || kind === "ellipse") {
      const on = h("input", { type: "checkbox", checked: !!target.fill });
      const fill = h("input", { type: "color", value: target.fill ?? "#ffffff", disabled: !target.fill });
      on.addEventListener("change", () => ((fill.disabled = !on.checked), set("fill", on.checked ? fill.value : null)));
      fill.addEventListener("input", () => set("fill", fill.value));
      props.append(h("label", { class: "check" }, on, " Fill"), fill);
    }
    if (["rect", "ellipse", "line", "arrow", "pen"].includes(kind)) {
      const width = h("input", { type: "range", min: "0.5", max: "12", step: "0.5", value: String(target.width) });
      const out = h("output", {}, `${target.width} pt`);
      width.addEventListener("input", () => ((out.textContent = `${width.value} pt`), set("width", Number(width.value))));
      props.append(fieldOf("Line width", h("div", { class: "range" }, width, out)));
    }
    if (kind === "text") {
      const font = h("select", {}, ...(["helvetica", "times", "courier"] as Font[]).map((f) => h("option", { value: f, selected: f === target.font }, { helvetica: "Sans (Helvetica)", times: "Serif (Times)", courier: "Mono (Courier)" }[f])));
      font.addEventListener("change", () => set("font", font.value as Font));
      const size = h("input", { type: "number", min: "4", max: "200", value: String(target.size) });
      size.addEventListener("input", () => Number(size.value) >= 4 && set("size", Math.min(200, Number(size.value))));
      const bold = h("input", { type: "checkbox", checked: target.bold, onchange: () => set("bold", bold.checked) });
      const italic = h("input", { type: "checkbox", checked: target.italic, onchange: () => set("italic", italic.checked) });
      props.append(row(fieldOf("Font", font), fieldOf("Size (pt)", size)), h("div", { class: "row" }, h("label", { class: "check" }, bold, " Bold"), h("label", { class: "check" }, italic, " Italic")));
      if (o) props.append(h("button", { class: "btn", type: "button", onclick: () => startEditing(o) }, "Edit text"));
    }
    if (kind === "note" && o) {
      const area = h("textarea", { rows: "4", placeholder: "Write your comment" });
      area.value = o.text;
      area.addEventListener("input", () => {
        o.text = area.value;
        paint(o);
      });
      props.append(fieldOf("Comment", area));
    }
    if (!["whiteout", "redact", "note", "highlight", "image"].includes(kind)) {
      const op = h("input", { type: "range", min: "0.1", max: "1", step: "0.05", value: String(target.opacity) });
      const out = h("output", {}, `${Math.round(target.opacity * 100)}%`);
      op.addEventListener("input", () => ((out.textContent = `${Math.round(Number(op.value) * 100)}%`), set("opacity", Number(op.value))));
      props.append(fieldOf("Opacity", h("div", { class: "range" }, op, out)));
    }
    if (o) props.append(h("button", { class: "btn danger", type: "button", onclick: () => remove(o) }, "Delete"));
  }
  let lastSet = "";

  // ---- pages ----

  const observer = new IntersectionObserver(
    (entries) => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        const i = Number((entry.target as HTMLElement).dataset.index);
        void renderPage(i, generation);
      }
    },
    { rootMargin: "800px 0px" },
  );
  const resize = new ResizeObserver((entries) => {
    for (const entry of entries) {
      const page = pages[Number((entry.target as HTMLElement).dataset.index)];
      if (page) page.el.style.setProperty("--s", String(page.el.clientWidth / page.w));
    }
  });

  async function renderPage(i: number, gen: number) {
    const page = pages[i];
    if (!page || page.rendered || !preview) return;
    page.rendered = true;
    const width = Math.max(300, Math.min(1000, page.el.clientWidth || 700));
    const canvas = await preview.render(i, (width * Math.max(page.w, page.h)) / page.w);
    if (gen !== generation) return;
    page.base = canvas;
    showCanvas(page, canvas);
    page.el.classList.remove("loading");
    void text?.pageShown(i);
  }

  function showCanvas(page: Page, canvas: HTMLCanvasElement) {
    canvas.className = "ed-canvas";
    page.el.querySelector(".ed-canvas")?.remove();
    page.el.prepend(canvas);
  }

  async function load(file: File | undefined) {
    const gen = ++generation;
    preview?.destroy();
    preview = null;
    for (const p of pages) {
      observer.unobserve(p.el);
      resize.unobserve(p.el);
    }
    pages = [];
    objs = [];
    history.length = 0;
    undoBtn.disabled = true;
    els.clear();
    selected = editing = null;
    text?.load(null, []);
    pageList.replaceChildren();
    main.hidden = !file;
    if (!file) return;
    pageList.append(h("p", { class: "muted" }, "Reading pages…"));
    try {
      const doc = await openPreview(file);
      if (gen !== generation) return doc.destroy();
      preview = doc;
      const sizes = await Promise.all(Array.from({ length: doc.pageCount }, (_, i) => doc.size(i)));
      if (gen !== generation) return;
      pageList.replaceChildren();
      sizes.forEach((size, i) => {
        const layer = h("div", { class: "ed-layer" });
        const el = h("div", { class: "ed-page loading", "data-index": String(i) }, layer);
        el.style.aspectRatio = `${size.width} / ${size.height}`;
        const page: Page = { el, layer, w: size.width, h: size.height, rendered: false, note: h("span", { class: "ed-page-note" }) };
        pages.push(page);
        attach(page, i);
        pageList.append(h("figure", { class: "ed-figure" }, el, h("figcaption", {}, `Page ${i + 1} of ${sizes.length}`, page.note)));
        observer.observe(el);
        resize.observe(el);
      });
      text?.load(
        file,
        pages.map((page) => ({
          layer: page.layer,
          width: page.w,
          base: () => page.base,
          show: (canvas) => showCanvas(page, canvas ?? page.base!),
          note: (message) => (page.note.textContent = message ? ` · ${message}` : ""),
        })),
      );
      setTool(tool);
      opts.onChange?.();
    } catch {
      pageList.replaceChildren(h("p", { class: "error" }, "This PDF can't be opened in the editor. It may be password protected or damaged."));
    }
  }

  function collect(form: FormData) {
    stopEditing();
    text?.commit();
    const blobs: Blob[] = [];
    const out = objs
      .filter((o) => o.kind !== "redact")
      .map((o) => {
        if (o.kind === "retext") return retextObject(o);
        let { w, h: hgt } = o;
        const el = els.get(o.id);
        const page = pages[o.page];
        if ((o.kind === "text" || o.kind === "note") && el && page) {
          w = el.offsetWidth / page.layer.clientWidth;
          hgt = el.offsetHeight / page.layer.clientHeight;
        }
        let image: number | undefined;
        if (o.image) {
          image = blobs.indexOf(o.image);
          if (image < 0) image = blobs.push(o.image) - 1;
        }
        return { page: o.page + 1, kind: o.kind, x: o.x, y: o.y, w, h: hgt, color: o.color, fill: o.fill, width: o.width, opacity: o.opacity, text: o.text, size: o.size, font: o.font, bold: o.bold, italic: o.italic, image, points: o.points };
      });
    form.append("objects", JSON.stringify(out));
    blobs.forEach((b, i) => form.append("images", b, `image-${i}.png`));
  }

  setTool("select");
  return {
    main,
    props,
    load,
    objects: () => objs,
    add,
    removeAll(kind) {
      checkpoint();
      for (const o of objs.filter((x) => !kind || x.kind === kind)) {
        els.get(o.id)?.remove();
        els.delete(o.id);
      }
      objs = objs.filter((x) => kind && x.kind !== kind);
      text?.sync();
      select(null);
      opts.onChange?.();
    },
    setTool,
    setStamp,
    pageCount: () => pages.length,
    collect,
  };
}

/** A changed line of the document in the form /api/edit takes. */
export function retextObject(o: EdObj) {
  return { page: o.page + 1, kind: o.kind, line: o.line!.line, was: o.line!.text, text: o.text, align: o.align };
}

/** Turn an image file or blob into something the stamp tool can place. */
export async function makeStamp(blob: Blob, width: number): Promise<Stamp | null> {
  const src = URL.createObjectURL(blob);
  const img = new Image();
  img.src = src;
  try {
    await img.decode();
  } catch {
    URL.revokeObjectURL(src);
    return null;
  }
  return { blob, src, aspect: img.naturalHeight / img.naturalWidth, width };
}
