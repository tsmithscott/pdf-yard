import { serverConfig } from "./api";
import { h } from "./dom";
import { createEditor, type Editor, makeStamp, type Stamp } from "./editor";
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

function officeToPdf(kind: "word" | "excel" | "powerpoint") {
  return (): Options => {
    const singlePage = h("input", { type: "checkbox" });
    const hints = {
      word: "Layout, fonts and pictures are kept. Fonts that aren't installed on the server are swapped for ones with the same widths.",
      excel: "Every sheet is converted, in order.",
      powerpoint: "Each slide becomes a page. Speaker notes are left out.",
    };
    return {
      el: h(
        "div",
        { class: "options" },
        h("p", { class: "muted" }, hints[kind]),
        kind === "excel" && h("label", { class: "check" }, singlePage, " Fit each sheet on one page"),
        h("small", { class: "muted" }, "Several files come back together in a zip."),
      ),
      collect: (form) => form.append("one_page_per_sheet", String(singlePage.checked)),
    };
  };
}

function htmlToPdf(): Options {
  let size = "a4";
  let orientation = "portrait";
  let margin = "small";
  const url = h("input", { type: "url", placeholder: "https://example.com", inputmode: "url" });
  const screen = h("input", { type: "checkbox", checked: true });
  let hasFile = false;
  const urlField = field("Web page address", url, "Pages are rendered without running their scripts.");
  const el = h(
    "div",
    { class: "options" },
    urlField,
    h("p", { class: "or" }, "or choose an HTML file on the left"),
    field("Page size", radios("html-size", [["a4", "A4"], ["letter", "Letter"], ["a3", "A3"], ["legal", "Legal"]], size, (v) => (size = v))),
    field("Orientation", radios("html-orient", [["portrait", "Portrait"], ["landscape", "Landscape"]], orientation, (v) => (orientation = v))),
    field("Margin", radios("html-margin", [["none", "None"], ["small", "Small"], ["big", "Big"]], margin, (v) => (margin = v))),
    h("label", { class: "check" }, screen, " Look like the screen version (not the print version)"),
  );
  return {
    el,
    onFiles(files) {
      hasFile = files.length > 0;
      urlField.hidden = hasFile;
      (el.querySelector(".or") as HTMLElement).hidden = hasFile;
    },
    validate: () => (hasFile || url.value.trim() ? null : "Enter a web page address or choose an HTML file."),
    collect(form) {
      if (!hasFile) form.append("url", url.value.trim());
      form.append("page_size", size);
      form.append("orientation", orientation);
      form.append("margin", margin);
      form.append("screen", String(screen.checked));
    },
  };
}

function pdfToOffice(hint: string) {
  return (): Options => {
    const pages = pagesInput();
    return {
      el: h("div", { class: "options" }, h("p", { class: "muted" }, hint), pages.el, h("small", { class: "muted" }, "Scanned PDFs have no text to convert. Run OCR PDF on them first.")),
      collect: (form) => form.append("pages", pages.input.value),
    };
  };
}

function pdfa(): Options {
  let level = "2b";
  const hints: Record<string, string> = {
    "1b": "PDF/A-1b: the oldest level, for systems that require it. No transparency.",
    "2b": "PDF/A-2b: recommended. Keeps transparency and layers, accepted almost everywhere.",
    "3b": "PDF/A-3b: like 2b, and allows other files to be attached inside.",
  };
  const hint = h("small", { class: "muted" }, hints[level]);
  return {
    el: h(
      "div",
      { class: "options" },
      field("Conformance level", radios("pdfa-level", [["1b", "PDF/A-1b"], ["2b", "PDF/A-2b"], ["3b", "PDF/A-3b"]], level, (v) => ((level = v), (hint.textContent = hints[v])))),
      hint,
      h("small", { class: "muted" }, "Fonts are embedded and colours made device independent, so the file looks the same in any viewer, years from now."),
    ),
    collect: (form) => form.append("level", level),
  };
}

const LANGUAGE_NAMES: Record<string, string> = {
  eng: "English", deu: "German", fra: "French", spa: "Spanish", ita: "Italian", por: "Portuguese", nld: "Dutch",
  pol: "Polish", swe: "Swedish", dan: "Danish", nor: "Norwegian", fin: "Finnish", ces: "Czech", tur: "Turkish",
  rus: "Russian", ukr: "Ukrainian", ell: "Greek", ara: "Arabic", heb: "Hebrew", hin: "Hindi", jpn: "Japanese",
  kor: "Korean", chi_sim: "Chinese (simplified)", chi_tra: "Chinese (traditional)", ron: "Romanian", hun: "Hungarian",
};

function ocr(): Options {
  let mode = "skip";
  const deskew = h("input", { type: "checkbox" });
  const rotate = h("input", { type: "checkbox", checked: true });
  const list = h("div", { class: "lang-list", role: "group", "aria-label": "Languages" });
  const pages = pagesInput("Leave empty to OCR every page, or list pages like 1, 3-5.");
  serverConfig.then((c) => {
    const codes = [...(c.ocr_languages.length ? c.ocr_languages : ["eng"])].sort((a, b) => (LANGUAGE_NAMES[a] ?? a).localeCompare(LANGUAGE_NAMES[b] ?? b));
    list.replaceChildren(...codes.map((code) => h("label", {}, h("input", { type: "checkbox", value: code, checked: code === "eng" }), LANGUAGE_NAMES[code] ?? code)));
  });
  const hints: Record<string, string> = {
    skip: "Pages that already have text are left as they are.",
    redo: "Replaces text recognised earlier by another OCR program.",
    force: "Every page is turned into an image and recognised again. Use when existing text is garbled.",
  };
  const hint = h("small", { class: "muted" }, hints[mode]);
  const el = h(
    "div",
    { class: "options" },
    field("Document language", list, "Pick every language the text is written in."),
    field("Pages with text", radios("ocr-mode", [["skip", "Skip"], ["redo", "Redo OCR"], ["force", "Redo all"]], mode, (v) => ((mode = v), (hint.textContent = hints[v]), (deskew.disabled = v === "redo"))), undefined),
    hint,
    h("label", { class: "check" }, rotate, " Turn sideways and upside-down pages"),
    h("label", { class: "check" }, deskew, " Straighten crooked scans"),
    pages.el,
  );
  const chosen = () => [...list.querySelectorAll<HTMLInputElement>("input:checked")].map((i) => i.value);
  return {
    el,
    validate: () => (chosen().length ? null : "Pick at least one language."),
    collect(form) {
      form.append("languages", chosen().join("+"));
      form.append("mode", mode);
      form.append("deskew", String(deskew.checked && mode !== "redo"));
      form.append("rotate", String(rotate.checked));
      form.append("pages", pages.input.value);
    },
  };
}

function editorOptions(ed: Editor, extra: HTMLElement[], empty: string): Options {
  return {
    el: h("div", { class: "options" }, ...extra, ed.props),
    main: ed.main,
    onFiles: (files) => void ed.load(files[0]),
    validate: () => (ed.objects().length ? null : empty),
    collect: (form) => ed.collect(form),
  };
}

function editPdf(): Options {
  const ed = createEditor({ editText: true, tools: ["select", "text", "image", "rect", "ellipse", "line", "arrow", "pen", "highlight", "note", "whiteout"] });
  return editorOptions(
    ed,
    [h("small", { class: "muted" }, "Click any text in the document to change it. Text, pictures, shapes and drawings you add become part of the page. Highlights and notes are kept as comments that other PDF readers can still edit.")],
    "Change some text or add something to a page first.",
  );
}

function sign(): Options {
  const ed = createEditor({ tools: ["select", "text", "date"] });
  const slot = (title: string, placeholder: string, width: number) => {
    let stamp: Stamp | null = null;
    const img = h("img", { alt: `Your ${title.toLowerCase()}`, hidden: true });
    const empty = h("span", { class: "muted" }, "Not created yet");
    const place = h("button", { class: "btn", type: "button", disabled: true, onclick: () => stamp && ed.setStamp(stamp) }, "Place");
    const create = h(
      "button",
      {
        class: "btn",
        type: "button",
        onclick: async () => {
          const { createSignature } = await import("./signature");
          const blob = await createSignature(`Create your ${title.toLowerCase()}`, placeholder);
          if (!blob) return;
          stamp = await makeStamp(blob, width);
          if (!stamp) return;
          img.src = stamp.src;
          img.hidden = false;
          empty.hidden = true;
          create.textContent = "Change";
          place.disabled = false;
          ed.setStamp(stamp);
        },
      },
      "Create",
    );
    return h(
      "div",
      { class: "sig-slot" },
      h("span", { class: "sig-slot-title" }, title),
      h("button", { class: "sig-preview", type: "button", title: `Place your ${title.toLowerCase()}`, onclick: () => (stamp ? ed.setStamp(stamp) : create.click()) }, img, empty),
      h("div", { class: "row" }, create, place),
    );
  };
  return editorOptions(
    ed,
    [
      slot("Signature", "Jane Smith", 0.28),
      slot("Initials", "JS", 0.1),
      h("small", { class: "muted" }, "Create your signature, then click the page where it goes. Drag it to move it, or its corner to resize. Place it on as many pages as you need. Use Text and Date for your name or the date."),
    ],
    "Place your signature on a page first.",
  );
}

function redact(): Options {
  let file: File | undefined;
  const count = h("p", { class: "muted" });
  const ed = createEditor({
    tools: ["select", "redact"],
    onChange: () => {
      const n = ed.objects().length;
      count.textContent = n ? `${n} area${n > 1 ? "s" : ""} marked.` : "Nothing marked yet.";
    },
  });
  ed.setTool("redact");
  const terms = h("textarea", { rows: "3", placeholder: "One per line: names, numbers, emails…" });
  const caseBox = h("input", { type: "checkbox" });
  const wholeBox = h("input", { type: "checkbox" });
  const findStatus = h("small", { class: "muted", "aria-live": "polite" });
  const find = h(
    "button",
    {
      class: "btn",
      type: "button",
      onclick: async () => {
        if (!file) return;
        if (!terms.value.trim()) return void (findStatus.textContent = "Type something to search for.");
        find.disabled = true;
        findStatus.textContent = "Searching…";
        try {
          const form = new FormData();
          form.append("file", file, file.name);
          form.append("terms", terms.value);
          form.append("case_sensitive", String(caseBox.checked));
          form.append("whole_words", String(wholeBox.checked));
          const r = await fetch("/api/redact/find", { method: "POST", body: form });
          const body = await r.json();
          if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Search failed");
          const matches = body.matches as { page: number; x: number; y: number; w: number; h: number }[];
          for (const m of matches) ed.add({ page: m.page - 1, kind: "redact", x: m.x, y: m.y, w: m.w, h: m.h });
          const pages = new Set(matches.map((m) => m.page)).size;
          findStatus.textContent = matches.length ? `Marked ${matches.length} match${matches.length > 1 ? "es" : ""} on ${pages} page${pages > 1 ? "s" : ""}. Check them below.` : "Not found. Scanned pages need OCR first.";
        } catch (err) {
          findStatus.textContent = (err as Error).message;
        } finally {
          find.disabled = false;
        }
      },
    },
    "Find and mark",
  );
  let dpi = "200";
  const ocrBox = h("input", { type: "checkbox" });
  const lang = select([["eng", "English"]], "eng");
  serverConfig.then((c) => {
    const codes = c.ocr_languages.length ? c.ocr_languages : ["eng"];
    lang.replaceChildren(...codes.map((code) => h("option", { value: code, selected: code === "eng" }, LANGUAGE_NAMES[code] ?? code)));
  });
  const langField = field("OCR language", lang);
  langField.hidden = true;
  ocrBox.addEventListener("change", () => (langField.hidden = !ocrBox.checked));
  const scrub = h("input", { type: "checkbox", checked: true });
  const opts = editorOptions(
    ed,
    [
      h("small", { class: "muted" }, "Drag over anything that must go, or search for it. Pages with redactions are rebuilt as images, so the text, pictures and links underneath are removed for good."),
      field("Find text", terms),
      h("div", { class: "checks" }, h("label", { class: "check" }, caseBox, " Match case"), h("label", { class: "check" }, wholeBox, " Whole words")),
      find,
      findStatus,
      count,
      h("button", { class: "btn link", type: "button", onclick: () => ed.removeAll() }, "Clear all marks"),
      h("details", {}, h("summary", {}, "More options"), h("div", { class: "options" },
        field("Quality of redacted pages", radios("redact-dpi", [["150", "150 dpi"], ["200", "200 dpi"], ["300", "300 dpi"]], dpi, (v) => (dpi = v))),
        h("label", { class: "check" }, ocrBox, " Make redacted pages searchable again (OCR)"),
        langField,
        h("label", { class: "check" }, scrub, " Also remove metadata, attachments and scripts"),
      )),
    ],
    "Mark at least one area to redact.",
  );
  return {
    ...opts,
    onFiles(files) {
      file = files[0];
      findStatus.textContent = "";
      void ed.load(file);
    },
    collect(form) {
      const boxes = ed.objects().filter((o) => o.kind === "redact").map((o) => ({ page: o.page + 1, x: o.x, y: o.y, w: o.w, h: o.h, color: o.color }));
      form.append("boxes", JSON.stringify(boxes));
      form.append("dpi", dpi);
      form.append("ocr", String(ocrBox.checked));
      form.append("languages", lang.value);
      form.append("scrub", String(scrub.checked));
    },
  };
}

function compare(): Options {
  return {
    el: h(
      "div",
      { class: "options" },
      h("p", { class: "muted" }, "Add the original first, then the changed version. Use the arrows to swap them."),
      h("ul", { class: "legend" }, h("li", { class: "removed" }, "Removed text"), h("li", { class: "added" }, "Added text"), h("li", { class: "visual" }, "Other changes (pictures, layout)")),
      h("small", { class: "muted" }, "You get a PDF report: a list of every text change, then each page side by side. Scanned pages are compared by how they look; run OCR on them first to compare their text."),
    ),
    collect() {},
  };
}

export const OPTIONS: Record<string, () => Options> = {
  edit: editPdf,
  sign,
  redact,
  compare,
  "word-to-pdf": officeToPdf("word"),
  "excel-to-pdf": officeToPdf("excel"),
  "powerpoint-to-pdf": officeToPdf("powerpoint"),
  "html-to-pdf": htmlToPdf,
  "pdf-to-word": pdfToOffice("Text is turned into paragraphs you can edit, keeping fonts, sizes and colours. Tables and pictures are kept in place."),
  "pdf-to-excel": pdfToOffice("Every page becomes a sheet holding the tables found on it. Numbers become real numbers you can add up."),
  "pdf-to-powerpoint": pdfToOffice("Every page becomes a slide that looks like the original, with each line of text in its own editable box."),
  pdfa,
  ocr,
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
