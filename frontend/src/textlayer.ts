/** Editing text that is already in the document. The server finds the lines on
 * a page (/api/edit/text); each gets an invisible box over it that turns into
 * a text field when clicked. While typing, and until the server has redrawn
 * the page, the new text is shown in a similar font on a patch of the page's
 * background. Then the page picture is replaced by one rendered from the real
 * result, so what is on screen is what will be downloaded. */
import { h } from "./dom";
import { FONT_CSS, retextObject, type Align, type EdObj, type Font } from "./editor";
import { openPreview } from "./preview";

/** A line as the server describes it. Lengths are fractions of the page width,
 * y of its height; (x, y) is the corner the line is turned around. */
export interface SourceLine {
  line: number;
  text: string;
  x: number;
  y: number;
  w: number;
  h: number;
  size: number;
  angle: number; // degrees clockwise
  font: Font;
  font_name: string;
  bold: boolean;
  italic: boolean;
}

export interface TextPage {
  layer: HTMLElement;
  width: number; // points
  base(): HTMLCanvasElement | undefined;
  /** Show this picture of the page, or the original one. */
  show(canvas: HTMLCanvasElement | null): void;
  note(message: string): void;
}

interface Host {
  edits(page: number): EdObj[];
  set(page: number, line: SourceLine, text: string, align: Align): void;
  /** The selection changed: redraw the property panel. */
  props(): void;
}

interface Box {
  page: number;
  line: SourceLine;
  el: HTMLElement;
  body: HTMLElement;
  align: Align;
  stretch: number; // makes the browser's font as wide as the document's
  sampled: boolean;
}

export interface TextLayer {
  load(file: File | null, pages: TextPage[]): void;
  pageShown(index: number): Promise<void>;
  at(target: Element): Box | null;
  isEditing(target: Element): boolean;
  edit(box: Box, at?: { clientX: number; clientY: number }): void;
  /** Finish typing and keep the change. */
  commit(): void;
  select(box: Box | null): void;
  selected(): Box | null;
  /** Remove the selected line's text from the document. */
  clear(): void;
  panel(): HTMLElement[];
  /** The list of edits changed (undo): bring every page up to date. */
  sync(): void;
}

/** Pages are asked for in groups, so the file isn't uploaded once per page. */
const GROUP = 10;

export function createTextLayer(host: Host): TextLayer {
  let file: File | null = null;
  let pages: TextPage[] = [];
  let boxes: Box[][] = [];
  let current: Box | null = null;
  let editing: Box | null = null;
  let generation = 0;
  const groups = new Map<number, Promise<void>>();
  const shown: string[] = []; // the edits each page's picture includes
  const redraws: number[] = [];

  const editOf = (b: Box) => host.edits(b.page).find((o) => o.line === b.line);
  const textOf = (b: Box) => editOf(b)?.text ?? b.line.text;
  const alignOf = (b: Box): Align => editOf(b)?.align ?? b.align;
  const typed = (b: Box) => (b.body.textContent ?? "").replace(/\s+/g, " ").trim();

  function load(f: File | null, p: TextPage[]) {
    generation++;
    file = f;
    pages = p;
    boxes = p.map(() => []);
    current = editing = null;
    groups.clear();
    shown.length = redraws.length = 0;
  }

  async function post(url: string, form: FormData): Promise<Response> {
    const r = await fetch(url, { method: "POST", body: form });
    if (r.ok) return r;
    const body = await r.json().catch(() => null);
    throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${r.status})`);
  }

  function pageShown(index: number): Promise<void> {
    const group = Math.floor(index / GROUP);
    let job = groups.get(group);
    if (!job) {
      job = fetchLines(group * GROUP, Math.min(pages.length, (group + 1) * GROUP));
      groups.set(group, job);
    }
    return job;
  }

  async function fetchLines(from: number, to: number) {
    if (!file) return;
    const gen = generation;
    const form = new FormData();
    form.append("file", file, file.name);
    form.append("pages", `${from + 1}-${to}`);
    try {
      const body = await (await post("/api/edit/text", form)).json();
      if (gen !== generation) return;
      for (const p of body.pages as { page: number; lines: SourceLine[] }[]) addLines(p.page - 1, p.lines);
    } catch (err) {
      if (gen !== generation) return;
      for (let i = from; i < to; i++) pages[i].note(`text can't be edited: ${(err as Error).message}`);
    }
  }

  function addLines(index: number, lines: SourceLine[]) {
    const page = pages[index];
    if (!lines.length) page.note("no editable text here; scans are pictures, so cover the words with Whiteout and add Text");
    const holder = h("div", { class: "ed-srcs" });
    page.layer.prepend(holder);
    boxes[index] = lines.map((line) => {
      const body = h("span", { class: "ed-src-text", spellcheck: "false" }, line.text);
      const el = h("div", { class: "ed-src", role: "button", tabindex: "0", "aria-label": `Edit text: ${line.text}` }, body);
      const px = (v: number) => `calc(var(--s) * ${v * page.width}px)`;
      Object.assign(el.style, {
        left: `${line.x * 100}%`,
        top: `${line.y * 100}%`,
        height: px(line.h),
        fontFamily: `"${line.font_name}", ${FONT_CSS[line.font]}`,
        fontSize: px(line.size),
        fontWeight: line.bold ? "700" : "400",
        fontStyle: line.italic ? "italic" : "normal",
      });
      const box: Box = { page: index, line, el, body, align: "left", stretch: 1, sampled: false };
      el.addEventListener("keydown", (e) => onKey(box, e));
      holder.append(el);
      place(box);
      return box;
    });
  }

  /** Size the box to its text and keep the aligned end where it was. */
  function place(b: Box) {
    const px = (v: number) => `calc(var(--s) * ${v * pages[b.page].width}px)`;
    const text = editing === b ? typed(b) : textOf(b);
    let width = b.line.w;
    if (text !== b.line.text && b.body.textContent !== b.line.text) {
      const pageWidth = pages[b.page].layer.clientWidth || 1;
      width = (b.body.offsetWidth * b.stretch) / pageWidth;
    }
    const spare = (b.line.w - width) * { left: 0, center: 0.5, right: 1 }[alignOf(b)];
    b.el.style.transform = `rotate(${b.line.angle}deg) translateX(${px(spare)})`;
    b.el.style.width = px(Math.max(width, text ? 0 : b.line.w));
  }

  /** Fit the browser's font to the document's and pick up the line's colours. */
  function prepare(b: Box) {
    if (b.sampled) return;
    b.sampled = true;
    const before = b.body.textContent;
    b.body.textContent = b.line.text;
    const natural = b.body.offsetWidth / (pages[b.page].layer.clientWidth || 1);
    b.stretch = natural ? Math.min(2, Math.max(0.5, b.line.w / natural)) : 1;
    b.body.style.transform = `scaleX(${b.stretch})`;
    b.body.textContent = before;
    const [paper, ink] = colours(pages[b.page].base(), b.line);
    b.el.style.setProperty("--paper", paper);
    b.el.style.color = ink;
  }

  function edit(b: Box, at?: { clientX: number; clientY: number }) {
    if (editing === b) return;
    commit();
    prepare(b);
    editing = current = b;
    b.body.textContent = textOf(b);
    b.el.classList.add("live", "editing", "selected");
    try {
      b.body.contentEditable = "plaintext-only";
    } catch {
      b.body.contentEditable = "true";
    }
    b.body.focus({ preventScroll: true });
    place(b);
    putCaret(b.body, at);
    b.body.oninput = () => place(b);
    b.body.onblur = () => commit();
    host.props();
  }

  function finish(): Box | null {
    const b = editing;
    if (!b) return null;
    editing = null;
    b.body.oninput = b.body.onblur = null;
    b.body.contentEditable = "false";
    b.el.classList.remove("editing");
    return b;
  }

  function commit() {
    const text = editing ? typed(editing) : "";
    const b = finish();
    if (!b) return;
    if (text !== textOf(b)) host.set(b.page, b.line, text, alignOf(b));
    refresh(b.page);
  }

  function cancel() {
    const b = finish();
    if (b) refresh(b.page);
  }

  function onKey(b: Box, e: KeyboardEvent) {
    if (editing === b) {
      if (e.key === "Enter" && !e.isComposing) {
        e.preventDefault();
        commit();
        b.el.focus({ preventScroll: true });
      } else if (e.key === "Escape") {
        e.stopPropagation();
        cancel();
        b.el.focus({ preventScroll: true });
      }
    } else if (e.key === "Enter") {
      e.preventDefault();
      edit(b);
    }
  }

  function select(b: Box | null) {
    if (editing && editing !== b) commit();
    current?.el.classList.remove("selected");
    current = b;
    b?.el.classList.add("selected");
  }

  function change(b: Box, text: string, align: Align) {
    finish();
    host.set(b.page, b.line, text, align);
    refresh(b.page);
    host.props();
  }

  function panel(): HTMLElement[] {
    const b = current!;
    const align = h(
      "select",
      {},
      ...(["left", "center", "right"] as Align[]).map((a) => h("option", { value: a, selected: a === alignOf(b) }, { left: "Start of the line", center: "Middle", right: "End of the line" }[a])),
    );
    align.addEventListener("change", () => {
      b.align = align.value as Align;
      if (editOf(b)) change(b, textOf(b), b.align);
    });
    return [
      h("h3", { class: "ed-props-title" }, "Document text"),
      h("small", { class: "muted" }, "Type on the page, then press Enter. Esc cancels. The rest of the page stays where it is, so long text doesn't wrap onto the next line."),
      h("label", { class: "field" }, h("span", {}, "Keep in place"), align),
      h("button", { class: "btn", type: "button", onclick: () => editOf(b) && change(b, b.line.text, b.align) }, "Restore original"),
      h("button", { class: "btn danger", type: "button", onclick: () => clear() }, "Delete text"),
    ];
  }

  function clear() {
    if (current) change(current, "", alignOf(current));
  }

  function sync() {
    for (let i = 0; i < pages.length; i++) refresh(i);
  }

  /** Bring a page's boxes and picture in line with its edits. */
  function refresh(index: number) {
    const edits = host.edits(index);
    const key = JSON.stringify(edits.map(retextObject));
    const uptodate = (shown[index] ?? "[]") === key;
    const inPicture = new Set((JSON.parse(shown[index] ?? "[]") as { line: number }[]).map((o) => o.line));
    for (const b of boxes[index]) {
      if (b === editing) continue;
      const text = textOf(b);
      const edited = text !== b.line.text;
      // Until the picture is redrawn, show the line's text over the old picture.
      const live = !uptodate && (edited || inPicture.has(b.line.line));
      if (live || edited) prepare(b);
      if (b.body.textContent !== text) b.body.textContent = text;
      b.el.classList.toggle("live", live);
      b.el.setAttribute("aria-label", `Edit text: ${text || b.line.text}`);
      place(b);
    }
    const turn = (redraws[index] = (redraws[index] ?? 0) + 1);
    if (!uptodate) void redraw(index, key, turn);
    else if (boxes[index].length) pages[index].note("");
  }

  async function redraw(index: number, key: string, turn: number) {
    const gen = generation;
    const page = pages[index];
    const base = page.base();
    if (!file || !base) return;
    const stale = () => gen !== generation || turn !== redraws[index];
    try {
      let canvas: HTMLCanvasElement | null = null;
      if (key !== "[]") {
        const form = new FormData();
        form.append("file", file, file.name);
        form.append("objects", key);
        const blob = await (await post("/api/edit", form)).blob();
        if (stale()) return;
        const preview = await openPreview(new File([blob], file.name));
        try {
          canvas = await preview.render(index, Math.max(parseFloat(base.style.width), parseFloat(base.style.height)));
        } finally {
          preview.destroy();
        }
        if (stale()) return;
      }
      page.show(canvas);
      shown[index] = key;
      page.note("");
      for (const b of boxes[index]) if (b !== editing) b.el.classList.remove("live");
    } catch (err) {
      if (!stale()) page.note((err as Error).message);
    }
  }

  return {
    load,
    pageShown,
    at(target) {
      const el = target.closest(".ed-src");
      return el ? (boxes.flat().find((b) => b.el === el) ?? null) : null;
    },
    isEditing: (target) => !!editing && editing.el.contains(target),
    edit,
    commit,
    select,
    selected: () => current,
    clear,
    panel,
    sync,
  };
}

/** Put the caret where the reader clicked, or at the end. */
function putCaret(el: HTMLElement, at?: { clientX: number; clientY: number }) {
  let range: Range | null = null;
  if (at) {
    if (document.caretPositionFromPoint) {
      const pos = document.caretPositionFromPoint(at.clientX, at.clientY);
      if (pos && el.contains(pos.offsetNode)) {
        range = document.createRange();
        range.setStart(pos.offsetNode, pos.offset);
      }
    } else if (document.caretRangeFromPoint) {
      const r = document.caretRangeFromPoint(at.clientX, at.clientY);
      if (r && el.contains(r.startContainer)) range = r;
    }
  }
  if (!range) {
    range = document.createRange();
    range.selectNodeContents(el);
    range.collapse(false);
  }
  const selection = getSelection();
  selection?.removeAllRanges();
  selection?.addRange(range);
}

/** The background behind a line (its most common colour) and the colour of its
 * letters (the one furthest from that), read off the page picture. */
function colours(canvas: HTMLCanvasElement | undefined, line: SourceLine): [paper: string, ink: string] {
  const fallback: [string, string] = ["#fff", "#000"];
  const ctx = canvas?.getContext("2d");
  if (!canvas || !ctx) return fallback;
  const a = (line.angle * Math.PI) / 180;
  const at = (p: number, q: number) => [
    Math.round(line.x * canvas.width + (p * Math.cos(a) - q * Math.sin(a)) * canvas.width),
    Math.round(line.y * canvas.height + (p * Math.sin(a) + q * Math.cos(a)) * canvas.width),
  ];
  const corners = [at(0, 0), at(line.w, 0), at(0, line.h), at(line.w, line.h)];
  const x0 = Math.max(0, Math.min(...corners.map((c) => c[0])));
  const y0 = Math.max(0, Math.min(...corners.map((c) => c[1])));
  const x1 = Math.min(canvas.width, Math.max(...corners.map((c) => c[0])));
  const y1 = Math.min(canvas.height, Math.max(...corners.map((c) => c[1])));
  if (x1 - x0 < 1 || y1 - y0 < 1) return fallback;
  const { data, width } = ctx.getImageData(x0, y0, x1 - x0, y1 - y0);
  const counts = new Map<number, number>();
  const pixels: number[] = [];
  const steps = Math.ceil((line.w * canvas.width) / 1);
  const rows = Math.ceil(line.h * canvas.width);
  // Walk along the line itself, so a turned line doesn't pick up its neighbours.
  for (let q = 0; q < rows; q++) {
    for (let p = 0; p < steps; p++) {
      const [x, y] = at(p / canvas.width, q / canvas.width);
      if (x < x0 || x >= x1 || y < y0 || y >= y1) continue;
      const i = ((y - y0) * width + (x - x0)) * 4;
      const rgb = (data[i] << 16) | (data[i + 1] << 8) | data[i + 2];
      counts.set(rgb, (counts.get(rgb) ?? 0) + 1);
      pixels.push(rgb);
    }
  }
  if (!pixels.length) return fallback;
  const paper = [...counts].reduce((m, c) => (c[1] > m[1] ? c : m))[0];
  const far = (v: number) => Math.abs((v >> 16) - (paper >> 16)) + Math.abs(((v >> 8) & 255) - ((paper >> 8) & 255)) + Math.abs((v & 255) - (paper & 255));
  const ink = [...counts.keys()].reduce((m, v) => (far(v) > far(m) ? v : m), paper);
  const css = (v: number) => `#${v.toString(16).padStart(6, "0")}`;
  return [css(paper), css(ink)];
}
