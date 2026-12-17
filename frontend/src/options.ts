import { h } from "./dom";

/** Each tool's settings panel. `collect` adds the settings to the request. */
export interface Options {
  el: HTMLElement;
  collect(form: FormData): void;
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

export const OPTIONS: Record<string, () => Options> = { merge, split, rotate };
