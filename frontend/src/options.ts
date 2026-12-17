import { h } from "./dom";
import { cropPreview, pageGrid } from "./pages";

/** Each tool's settings panel. `collect` adds the settings to the request. */
export interface Options {
  el: HTMLElement;
  collect(form: FormData): void;
  /** Extra view shown under the file list (page thumbnails, previews). */
  main?: HTMLElement;
  /** Called whenever the chosen files change. */
  onFiles?(files: File[]): void;
  /** Return a message to stop the request before it is sent. */
  validate?(): string | null;
}

function field(label: string, input: HTMLElement, hint?: string): HTMLElement {
  return h("label", { class: "field" }, h("span", {}, label), input, hint ? h("small", {}, hint) : null);
}

function radios(name: string, choices: [string, string][], initial: string, onChange: (v: string) => void) {
  const group = h("div", { class: "segmented", role: "radiogroup" });
  for (const [value, label] of choices) {
    const input = h("input", { type: "radio", name, value, onchange: () => onChange(value) });
    input.checked = value === initial;
    group.append(h("label", {}, input, h("span", {}, label)));
  }
  return group;
}

function merge(): Options {
  return {
    el: h("p", { class: "muted" }, "Drag files in the list to set their order. The first file comes first."),
    collect() {},
  };
}

function split(): Options {
  let mode = "ranges";
  const ranges = h("input", { type: "text", placeholder: "e.g. 1-3, 4-6, 9-", value: "" });
  const every = h("input", { type: "number", min: "1", value: "1" });
  const mergeBox = h("input", { type: "checkbox" });
  const rangesField = field("Page ranges", ranges, "Each range becomes its own PDF. Open-ended ranges like 9- run to the end.");
  const mergeField = h("label", { class: "check" }, mergeBox, " Put all ranges into one PDF");
  const everyField = field("Pages per file", every, "1 puts every page in its own PDF.");
  const extractHint = h("small", { class: "muted" }, "The listed pages are copied into a single new PDF.");

  const sync = () => {
    rangesField.hidden = mode === "every";
    mergeField.hidden = mode !== "ranges";
    everyField.hidden = mode !== "every";
    extractHint.hidden = mode !== "extract";
    (rangesField.querySelector("span") as HTMLElement).textContent = mode === "extract" ? "Pages to extract" : "Page ranges";
  };
  const el = h(
    "div",
    { class: "options" },
    radios("split-mode", [["ranges", "By ranges"], ["every", "Every N pages"], ["extract", "Extract pages"]], mode, (v) => {
      mode = v;
      sync();
    }),
    rangesField,
    mergeField,
    everyField,
    extractHint,
  );
  sync();
  return {
    el,
    collect(form) {
      form.append("mode", mode);
      form.append("ranges", ranges.value);
      form.append("every", every.value || "1");
      form.append("merge_ranges", String(mergeBox.checked));
    },
  };
}

function rotate(): Options {
  let angle = "90";
  const pages = h("input", { type: "text", placeholder: "All pages" });
  const el = h(
    "div",
    { class: "options" },
    radios("rotate-angle", [["270", "↺ Left 90°"], ["90", "↻ Right 90°"], ["180", "180°"]], angle, (v) => (angle = v)),
    field("Pages", pages, "Leave empty to rotate every page, or list pages like 1, 3-5."),
  );
  return {
    el,
    collect(form) {
      form.append("angle", angle);
      form.append("pages", pages.value);
    },
  };
}

function select(choices: [string, string][], initial: string) {
  const el = h("select", {});
  for (const [value, label] of choices) {
    const opt = h("option", { value }, label);
    opt.selected = value === initial;
    el.append(opt);
  }
  return el;
}

/** A grid of radio buttons for picking a spot on the page. */
function positionGrid(name: string, rows: string[], initial: string, onChange: (v: string) => void) {
  const grid = h("div", { class: "position-grid", role: "radiogroup", "aria-label": "Position" });
  for (const row of rows)
    for (const col of ["left", "center", "right"]) {
      const value = `${row}-${col}`;
      const input = h("input", { type: "radio", name, value, "aria-label": value.replace("-", " "), onchange: () => onChange(value) });
      input.checked = value === initial;
      grid.append(h("label", {}, input, h("span", {})));
    }
  grid.style.gridTemplateRows = `repeat(${rows.length}, 1fr)`;
  return grid;
}

function pagesInput(hint = "Leave empty for every page, or list pages like 1, 3-5.") {
  const input = h("input", { type: "text", placeholder: "All pages" });
  return { input, el: field("Pages", input, hint) };
}

function compress(): Options {
  let level = "recommended";
  const hints: Record<string, string> = {
    extreme: "Smallest file. Images drop to 72 dpi, fine for screens.",
    recommended: "Good balance. Images at 150 dpi, sharp on screen and fine to print.",
    low: "Best quality. Images kept at 300 dpi, smaller savings.",
  };
  const hint = h("small", { class: "muted" }, hints[level]);
  const el = h(
    "div",
    { class: "options" },
    field(
      "Compression",
      radios("compress-level", [["extreme", "Extreme"], ["recommended", "Recommended"], ["low", "Low"]], level, (v) => {
        level = v;
        hint.textContent = hints[v];
      }),
    ),
    hint,
    h("small", { class: "muted" }, "If a file can't be made smaller you get the original back."),
  );
  return { el, collect: (form) => form.append("level", level) };
}

function organize(): Options {
  const grid = pageGrid();
  return {
    el: h(
      "div",
      { class: "options" },
      h("p", { class: "muted" }, "Drag pages to reorder them. Use the buttons on each page to rotate, duplicate or delete it, or to add a blank page after it."),
      h("button", { class: "btn", type: "button", onclick: () => grid.reset() }, "Reset changes"),
    ),
    main: grid.el,
    onFiles: (files) => grid.load(files[0]),
    validate: () => (grid.layout().length ? null : "Keep at least one page."),
    collect: (form) => form.append("layout", JSON.stringify(grid.layout())),
  };
}

function pageNumbers(): Options {
  let position = "bottom-center";
  const text = h("input", { type: "text", value: "{n}" });
  const first = h("input", { type: "number", min: "0", value: "1" });
  const size = h("input", { type: "number", min: "4", max: "96", value: "11" });
  const margin = select([["14", "Small"], ["28", "Normal"], ["48", "Big"]], "28");
  const color = h("input", { type: "color", value: "#000000" });
  const pages = pagesInput("Leave empty to number every page. Numbering counts only these pages.");
  const presets = select(
    [["{n}", "1"], ["Page {n}", "Page 1"], ["Page {n} of {total}", "Page 1 of 10"], ["{n} / {total}", "1 / 10"], ["- {n} -", "- 1 -"]],
    "{n}",
  );
  presets.addEventListener("change", () => (text.value = presets.value));
  const el = h(
    "div",
    { class: "options" },
    field("Position", positionGrid("num-pos", ["top", "bottom"], position, (v) => (position = v))),
    field("Format", presets),
    field("Custom text", text, "{n} is the page number, {total} the last number."),
    h("div", { class: "row" }, field("First number", first), field("Font size", size)),
    h("div", { class: "row" }, field("Margin", margin), field("Colour", color)),
    pages.el,
  );
  return {
    el,
    validate: () => (text.value.includes("{n}") ? null : "The text needs {n} where the number goes."),
    collect(form) {
      form.append("position", position);
      form.append("text", text.value);
      form.append("first_number", first.value || "1");
      form.append("font_size", size.value || "11");
      form.append("margin", margin.value);
      form.append("color", color.value);
      form.append("pages", pages.input.value);
    },
  };
}

function watermark(): Options {
  let kind = "text";
  let position = "middle-center";
  const text = h("input", { type: "text", value: "CONFIDENTIAL" });
  const font = select([["helvetica", "Sans serif"], ["times", "Serif"], ["courier", "Monospace"]], "helvetica");
  const size = h("input", { type: "number", min: "4", max: "400", value: "48" });
  const color = h("input", { type: "color", value: "#cc0000" });
  const image = h("input", { type: "file", accept: "image/png,image/jpeg,image/webp,image/gif" });
  const scale = h("input", { type: "range", min: "5", max: "100", value: "40" });
  const scaleOut = h("output", {}, "40%");
  scale.addEventListener("input", () => (scaleOut.textContent = `${scale.value}%`));
  const opacity = h("input", { type: "range", min: "5", max: "100", value: "30" });
  const opacityOut = h("output", {}, "30%");
  opacity.addEventListener("input", () => (opacityOut.textContent = `${opacity.value}%`));
  const rotation = select([["0", "None"], ["45", "45°"], ["90", "90°"], ["-45", "−45°"]], "45");
  const tile = h("input", { type: "checkbox" });
  let layer = "over";
  const pages = pagesInput();
  const grid = positionGrid("wm-pos", ["top", "middle", "bottom"], position, (v) => (position = v));

  const textGroup = h("div", { class: "options" }, field("Text", text), h("div", { class: "row" }, field("Font", font), field("Size", size)), field("Colour", color));
  const imageGroup = h("div", { class: "options" }, field("Image", image, "PNG with transparency works best."), field("Width", h("div", { class: "range" }, scale, scaleOut), "Share of the page width."));
  const sync = () => {
    textGroup.hidden = kind !== "text";
    imageGroup.hidden = kind !== "image";
    grid.classList.toggle("disabled", tile.checked);
  };
  tile.addEventListener("change", sync);
  const el = h(
    "div",
    { class: "options" },
    radios("wm-kind", [["text", "Text"], ["image", "Image"]], kind, (v) => ((kind = v), sync())),
    textGroup,
    imageGroup,
    field("Position", grid),
    h("label", { class: "check" }, tile, " Repeat across the page"),
    h("div", { class: "row" }, field("Opacity", h("div", { class: "range" }, opacity, opacityOut)), field("Rotation", rotation)),
    field("Layer", radios("wm-layer", [["over", "Over content"], ["under", "Under content"]], layer, (v) => (layer = v))),
    pages.el,
  );
  sync();
  return {
    el,
    validate() {
      if (kind === "text" && !text.value.trim()) return "Enter the watermark text.";
      if (kind === "image" && !image.files?.length) return "Choose an image for the watermark.";
      return null;
    },
    collect(form) {
      if (kind === "text") {
        form.append("text", text.value);
        form.append("font", font.value);
        form.append("font_size", size.value || "48");
        form.append("color", color.value);
      } else {
        form.append("image", image.files![0]);
        form.append("scale", String(Number(scale.value) / 100));
      }
      form.append("opacity", String(Number(opacity.value) / 100));
      form.append("rotation", rotation.value);
      form.append("position", position);
      form.append("tile", String(tile.checked));
      form.append("layer", layer);
      form.append("pages", pages.input.value);
    },
  };
}

function crop(): Options {
  let mode = "margins";
  const sides = ["top", "right", "bottom", "left"] as const;
  const inputs = Object.fromEntries(sides.map((s) => [s, h("input", { type: "number", min: "0", step: "1", value: "10" })])) as Record<(typeof sides)[number], HTMLInputElement>;
  const padding = h("input", { type: "number", min: "0", step: "1", value: "5" });
  const pages = pagesInput("Leave empty to crop every page.");
  const preview = cropPreview();
  const margins = () => Object.fromEntries(sides.map((s) => [s, Math.max(0, Number(inputs[s].value) || 0)])) as Record<(typeof sides)[number], number>;
  const update = () => preview.show(mode === "margins" ? margins() : null);
  for (const s of sides) inputs[s].addEventListener("input", update);

  const marginGroup = h(
    "div",
    { class: "crop-inputs" },
    field("Top (mm)", inputs.top),
    h("div", { class: "row" }, field("Left (mm)", inputs.left), field("Right (mm)", inputs.right)),
    field("Bottom (mm)", inputs.bottom),
  );
  const autoGroup = h("div", { class: "options" }, field("Keep around content (mm)", padding), h("small", { class: "muted" }, "Each page is trimmed to its own content. Blank pages are left as they are."));
  const sync = () => {
    marginGroup.hidden = mode !== "margins";
    autoGroup.hidden = mode !== "auto";
    update();
  };
  const el = h(
    "div",
    { class: "options" },
    radios("crop-mode", [["margins", "Set margins"], ["auto", "Trim white space"]], mode, (v) => ((mode = v), sync())),
    marginGroup,
    autoGroup,
    pages.el,
  );
  sync();
  return {
    el,
    main: preview.el,
    onFiles: (files) => preview.load(files[0]).then(update),
    collect(form) {
      form.append("mode", mode);
      for (const s of sides) form.append(s, String(margins()[s]));
      form.append("padding", padding.value || "0");
      form.append("pages", pages.input.value);
    },
  };
}

function protect(): Options {
  const password = h("input", { type: "password", autocomplete: "new-password" });
  const confirm = h("input", { type: "password", autocomplete: "new-password" });
  const owner = h("input", { type: "password", autocomplete: "new-password", placeholder: "Same as above" });
  const print = h("input", { type: "checkbox", checked: true });
  const copy = h("input", { type: "checkbox", checked: true });
  const modify = h("input", { type: "checkbox", checked: true });
  const el = h(
    "div",
    { class: "options" },
    field("Password", password, "Needed to open the PDF."),
    field("Repeat password", confirm),
    h(
      "details",
      {},
      h("summary", {}, "Restrictions"),
      h(
        "div",
        { class: "options" },
        h("label", { class: "check" }, print, " Allow printing"),
        h("label", { class: "check" }, copy, " Allow copying text and images"),
        h("label", { class: "check" }, modify, " Allow editing"),
        field("Owner password", owner, "Lets you lift the restrictions later. Restrictions only apply to people who don't know it, and only in apps that honour them."),
      ),
    ),
  );
  return {
    el,
    validate() {
      if (!password.value) return "Enter a password.";
      if (password.value !== confirm.value) return "The passwords don't match.";
      return null;
    },
    collect(form) {
      form.append("password", password.value);
      form.append("owner_password", owner.value);
      form.append("allow_print", String(print.checked));
      form.append("allow_copy", String(copy.checked));
      form.append("allow_modify", String(modify.checked));
    },
  };
}

function unlock(): Options {
  const password = h("input", { type: "password", autocomplete: "off" });
  return {
    el: h("div", { class: "options" }, field("Password", password, "Leave empty if the PDF opens without one but is restricted from printing or copying.")),
    collect: (form) => form.append("password", password.value),
  };
}

function repair(): Options {
  return {
    el: h("p", { class: "muted" }, "Rebuilds the file's internal structure. If that isn't enough, the pages are re-rendered from whatever can still be read."),
    collect() {},
  };
}

function pdfToImages(): Options {
  let mode = "pages";
  let format = "jpg";
  let dpi = "150";
  const pages = pagesInput();
  const renderGroup = h(
    "div",
    { class: "options" },
    field("Format", radios("img-format", [["jpg", "JPG"], ["png", "PNG"]], format, (v) => (format = v))),
    field("Quality", radios("img-dpi", [["72", "Low"], ["150", "Normal"], ["300", "High"]], dpi, (v) => (dpi = v)), "72, 150 or 300 dpi."),
  );
  const extractHint = h("small", { class: "muted" }, "Saves each picture in the PDF at its original quality.");
  const sync = () => {
    renderGroup.hidden = mode !== "pages";
    extractHint.hidden = mode !== "extract";
  };
  const el = h(
    "div",
    { class: "options" },
    radios("img-mode", [["pages", "Page to image"], ["extract", "Extract images"]], mode, (v) => ((mode = v), sync())),
    renderGroup,
    extractHint,
    pages.el,
  );
  sync();
  return {
    el,
    collect(form) {
      form.append("mode", mode);
      form.append("format", format);
      form.append("dpi", dpi);
      form.append("pages", pages.input.value);
    },
  };
}

function imagesToPdf(): Options {
  let size = "a4";
  let orientation = "auto";
  let margin = "none";
  const merge = h("input", { type: "checkbox", checked: true });
  const orientationField = field("Orientation", radios("i2p-orient", [["auto", "Auto"], ["portrait", "Portrait"], ["landscape", "Landscape"]], orientation, (v) => (orientation = v)));
  const el = h(
    "div",
    { class: "options" },
    field(
      "Page size",
      radios("i2p-size", [["fit", "Same as image"], ["a4", "A4"], ["letter", "Letter"]], size, (v) => {
        size = v;
        orientationField.hidden = v === "fit";
      }),
    ),
    orientationField,
    field("Margin", radios("i2p-margin", [["none", "None"], ["small", "Small"], ["big", "Big"]], margin, (v) => (margin = v))),
    h("label", { class: "check" }, merge, " Put all images in one PDF"),
    h("small", { class: "muted" }, "Drag images in the list to set the page order. JPGs are embedded without any loss of quality."),
  );
  return {
    el,
    collect(form) {
      form.append("page_size", size);
      form.append("orientation", orientation);
      form.append("margin", margin);
      form.append("merge", String(merge.checked));
    },
  };
}

export const OPTIONS: Record<string, () => Options> = {
  merge,
  split,
  rotate,
  compress,
  organize,
  "page-numbers": pageNumbers,
  watermark,
  crop,
  protect,
  unlock,
  repair,
  "pdf-to-images": pdfToImages,
  "images-to-pdf": imagesToPdf,
};
