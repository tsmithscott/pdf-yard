/** The "Create signature" dialog: draw it, type it in a handwriting font, or
 * upload a picture of it. Every route ends as a transparent PNG trimmed to the
 * ink, which the editor places like any other image. */
import "@fontsource/dancing-script/400.css";
import "@fontsource/great-vibes/400.css";
import "@fontsource/caveat/400.css";
import { h } from "./dom";

const FONTS = ["Dancing Script", "Great Vibes", "Caveat"];
const INKS: [string, string][] = [
  ["#111111", "Black"],
  ["#1a3fa8", "Blue"],
  ["#b3261e", "Red"],
];

/** Crop a canvas to its non-transparent pixels, with a little padding. */
function trim(canvas: HTMLCanvasElement): HTMLCanvasElement | null {
  const ctx = canvas.getContext("2d")!;
  const { width, height } = canvas;
  const data = ctx.getImageData(0, 0, width, height).data;
  let x0 = width;
  let y0 = height;
  let x1 = -1;
  let y1 = -1;
  for (let y = 0; y < height; y++)
    for (let x = 0; x < width; x++)
      if (data[(y * width + x) * 4 + 3] > 8) {
        if (x < x0) x0 = x;
        if (x > x1) x1 = x;
        if (y < y0) y0 = y;
        if (y > y1) y1 = y;
      }
  if (x1 < 0) return null;
  const pad = 6;
  x0 = Math.max(0, x0 - pad);
  y0 = Math.max(0, y0 - pad);
  x1 = Math.min(width - 1, x1 + pad);
  y1 = Math.min(height - 1, y1 + pad);
  const out = document.createElement("canvas");
  out.width = x1 - x0 + 1;
  out.height = y1 - y0 + 1;
  out.getContext("2d")!.drawImage(canvas, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
  return out;
}

const toBlob = (c: HTMLCanvasElement) => new Promise<Blob | null>((resolve) => c.toBlob(resolve, "image/png"));

/** Open the dialog. Resolves with a PNG, or null if cancelled. */
export function createSignature(title: string, placeholder: string): Promise<Blob | null> {
  return new Promise((resolve) => {
    let mode = "draw";
    let ink = INKS[0][0];

    // Draw
    const pad = h("canvas", { class: "sig-pad", width: "1200", height: "400", "aria-label": "Signature pad" });
    const ctx = pad.getContext("2d")!;
    let drawing = false;
    let drawn = false;
    let last: [number, number] = [0, 0];
    const at = (e: PointerEvent): [number, number] => {
      const r = pad.getBoundingClientRect();
      return [((e.clientX - r.left) / r.width) * pad.width, ((e.clientY - r.top) / r.height) * pad.height];
    };
    pad.addEventListener("pointerdown", (e) => {
      drawing = true;
      pad.setPointerCapture(e.pointerId);
      last = at(e);
      ctx.beginPath();
      ctx.arc(last[0], last[1], 3, 0, Math.PI * 2);
      ctx.fillStyle = ink;
      ctx.fill();
      drawn = true;
    });
    pad.addEventListener("pointermove", (e) => {
      if (!drawing) return;
      const p = at(e);
      ctx.strokeStyle = ink;
      ctx.lineWidth = 6;
      ctx.lineCap = ctx.lineJoin = "round";
      ctx.beginPath();
      ctx.moveTo(...last);
      ctx.lineTo(...p);
      ctx.stroke();
      last = p;
    });
    const stop = () => (drawing = false);
    pad.addEventListener("pointerup", stop);
    pad.addEventListener("pointercancel", stop);
    const clear = h("button", { class: "btn link", type: "button", onclick: () => (ctx.clearRect(0, 0, pad.width, pad.height), (drawn = false)) }, "Clear");

    // Type
    const name = h("input", { type: "text", placeholder, maxlength: "60" });
    const fontChoices = h("div", { class: "sig-fonts", role: "radiogroup" });
    let font = FONTS[0];
    const renderFonts = () =>
      fontChoices.replaceChildren(
        ...FONTS.map((f) => {
          const input = h("input", { type: "radio", name: "sig-font", value: f, onchange: () => (font = f) });
          input.checked = f === font;
          const sample = h("span", {}, name.value || placeholder);
          sample.style.fontFamily = `"${f}", cursive`;
          sample.style.color = ink;
          return h("label", {}, input, sample);
        }),
      );
    name.addEventListener("input", renderFonts);

    // Upload
    const file = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp" });
    const knockout = h("input", { type: "checkbox", checked: true });
    const uploadPreview = h("img", { class: "sig-upload-preview", alt: "", hidden: true });
    file.addEventListener("change", () => {
      const f = file.files?.[0];
      uploadPreview.hidden = !f;
      if (f) uploadPreview.src = URL.createObjectURL(f);
    });

    const inks = h(
      "div",
      { class: "segmented" },
      ...INKS.map(([value, label]) => {
        const input = h("input", { type: "radio", name: "sig-ink", value, onchange: () => ((ink = value), renderFonts()) });
        input.checked = value === ink;
        const swatch = h("span", {}, label);
        swatch.style.color = value;
        return h("label", {}, input, swatch);
      }),
    );

    const panels: Record<string, HTMLElement> = {
      draw: h("div", { class: "sig-panel" }, pad, h("div", { class: "sig-row" }, h("small", { class: "muted" }, "Draw with your mouse, finger or pen."), clear)),
      type: h("div", { class: "sig-panel" }, h("label", { class: "field" }, h("span", {}, "Your name"), name), fontChoices),
      upload: h(
        "div",
        { class: "sig-panel" },
        h("label", { class: "field" }, h("span", {}, "Picture of your signature"), file),
        h("label", { class: "check" }, knockout, " Make the paper background transparent"),
        uploadPreview,
      ),
    };
    const tabs = h(
      "div",
      { class: "segmented sig-tabs", role: "tablist" },
      ...[
        ["draw", "Draw"],
        ["type", "Type"],
        ["upload", "Upload"],
      ].map(([value, label]) => {
        const input = h("input", { type: "radio", name: "sig-mode", value, onchange: () => show(value) });
        input.checked = value === mode;
        return h("label", {}, input, h("span", {}, label));
      }),
    );
    const error = h("p", { class: "error" });
    const show = (m: string) => {
      mode = m;
      for (const [k, el] of Object.entries(panels)) el.hidden = k !== m;
      inks.hidden = m === "upload";
      error.textContent = "";
    };

    const dialog = h(
      "dialog",
      { class: "sig-dialog" },
      h("h2", {}, title),
      tabs,
      ...Object.values(panels),
      h("div", { class: "field" }, inks),
      error,
      h(
        "div",
        { class: "sig-actions" },
        h("button", { class: "btn", type: "button", onclick: () => finish(null) }, "Cancel"),
        h("button", { class: "btn primary", type: "button", onclick: () => void save() }, "Use this"),
      ),
    );

    async function save() {
      let canvas: HTMLCanvasElement | null = null;
      if (mode === "draw") {
        if (!drawn) return void (error.textContent = "Draw your signature first.");
        canvas = trim(pad);
      } else if (mode === "type") {
        const text = name.value.trim();
        if (!text) return void (error.textContent = "Type your name first.");
        await document.fonts.load(`120px "${font}"`, text);
        const c = document.createElement("canvas");
        const cx = c.getContext("2d")!;
        cx.font = `120px "${font}", cursive`;
        c.width = Math.ceil(cx.measureText(text).width) + 80;
        c.height = 220;
        cx.font = `120px "${font}", cursive`;
        cx.fillStyle = ink;
        cx.textBaseline = "middle";
        cx.fillText(text, 40, 110);
        canvas = trim(c);
      } else {
        const f = file.files?.[0];
        if (!f) return void (error.textContent = "Choose a picture first.");
        const img = new Image();
        img.src = URL.createObjectURL(f);
        try {
          await img.decode();
        } catch {
          return void (error.textContent = "That file can't be read as a picture.");
        }
        const scale = Math.min(1, 1600 / img.naturalWidth);
        const c = document.createElement("canvas");
        c.width = Math.round(img.naturalWidth * scale);
        c.height = Math.round(img.naturalHeight * scale);
        const cx = c.getContext("2d")!;
        cx.drawImage(img, 0, 0, c.width, c.height);
        if (knockout.checked) {
          // Fade light paper to transparent, keeping the darker ink.
          const d = cx.getImageData(0, 0, c.width, c.height);
          for (let i = 0; i < d.data.length; i += 4) {
            const lum = 0.299 * d.data[i] + 0.587 * d.data[i + 1] + 0.114 * d.data[i + 2];
            d.data[i + 3] = Math.min(d.data[i + 3], Math.max(0, Math.min(255, (215 - lum) * 4)));
          }
          cx.putImageData(d, 0, 0);
        }
        canvas = trim(c);
      }
      if (!canvas) return void (error.textContent = "Nothing to use. The picture may be blank.");
      finish(await toBlob(canvas));
    }

    function finish(result: Blob | null) {
      dialog.close();
      dialog.remove();
      resolve(result);
    }
    dialog.addEventListener("cancel", (e) => {
      e.preventDefault();
      finish(null);
    });

    show(mode);
    renderFonts();
    document.body.append(dialog);
    dialog.showModal();
  });
}
