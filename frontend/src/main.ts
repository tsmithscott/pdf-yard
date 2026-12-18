import "./style.css";
import { serverConfig, submit } from "./api";
import { formatSize, h } from "./dom";
import { OPTIONS } from "./options";
import { GROUPS, PDF, TOOLS, type Tool } from "./tools";

const app = document.getElementById("app")!;
const limits = { max_upload_mb: 200, max_files: 50 };
serverConfig.then((c) => Object.assign(limits, c));

function route() {
  const id = location.hash.replace(/^#\/?/, "");
  const tool = TOOLS.find((t) => t.id === id && t.endpoint);
  app.replaceChildren(tool ? toolPage(tool) : home());
  window.scrollTo(0, 0);
}

function home(): HTMLElement {
  return h(
    "section",
    { class: "home" },
    h("h1", {}, "Every PDF tool you need, on your own server"),
    h("p", { class: "lead" }, "Merge, split, compress, convert and more. Nothing leaves this server and nothing is kept."),
    ...GROUPS.map(([group, title]) =>
      h(
        "section",
        { class: "group" },
        h("h2", { class: "group-title" }, title),
        h(
          "div",
          { class: "grid" },
          ...TOOLS.filter((t) => t.group === group).map((t) =>
            t.endpoint
              ? h("a", { class: "card", href: `#/${t.id}` }, h("span", { class: "icon" }, t.icon), h("h3", {}, t.name), h("p", {}, t.blurb))
              : h(
                  "div",
                  { class: "card soon", "aria-disabled": "true" },
                  h("span", { class: "icon" }, t.icon),
                  h("h3", {}, t.name),
                  h("p", {}, t.blurb),
                  h("span", { class: "badge" }, "Coming soon"),
                ),
          ),
        ),
      ),
    ),
  );
}

function toolPage(tool: Tool): HTMLElement {
  let files: File[] = [];
  const options = OPTIONS[tool.id]();
  const list = h("ol", { class: "files" });
  const status = h("div", { class: "status", "aria-live": "polite" });
  const kind = tool.accepts ?? PDF;
  const images = !!kind.images;
  const picker = h("input", { type: "file", accept: kind.accept, multiple: tool.multiple, hidden: true });
  const action = h("button", { class: "btn primary", type: "button" }, tool.name);
  const resultView = h("figure", { class: "result-preview", hidden: true });
  const workspace = h("div", { class: "workspace", hidden: true }, h("div", { class: "file-col" }, list, options.main, resultView), h("aside", { class: "side" }, options.el, action, status));
  const previews = new Map<File, string>();

  const accepted = (f: File) => {
    const name = f.name.toLowerCase();
    return kind.extensions.some((ext) => name.endsWith(ext)) || (images && f.type.startsWith("image/")) || (kind === PDF && f.type === "application/pdf");
  };

  /** The set of files changed (not just their order). */
  const changed = () => {
    resultView.hidden = true;
    render();
    options.onFiles?.(files);
  };

  const addFiles = (incoming: FileList | File[]) => {
    const ok = [...incoming].filter(accepted);
    if (ok.length < incoming.length) showError(`Only ${kind.plural} can be added here.`);
    else status.replaceChildren();
    const tooBig = ok.find((f) => f.size > limits.max_upload_mb * 1024 * 1024);
    if (tooBig) return showError(`${tooBig.name} is larger than ${limits.max_upload_mb} MB.`);
    if (!ok.length) return;
    files = tool.multiple ? [...files, ...ok].slice(0, Math.min(limits.max_files, tool.maxFiles ?? Infinity)) : ok.slice(0, 1);
    changed();
  };

  const drop = h(
    "div",
    { class: "dropzone", tabindex: "0", role: "button", onclick: () => picker.click(), onkeydown: (e) => ["Enter", " "].includes((e as KeyboardEvent).key) && picker.click() },
    h("strong", {}, tool.multiple ? `Choose ${kind.plural}` : `Choose ${/^([aeiou]|html)/i.test(kind.noun) ? "an" : "a"} ${kind.noun}`),
    h("span", {}, tool.multiple ? "or drop them here" : "or drop it here"),
  );
  for (const target of [drop, workspace]) {
    target.addEventListener("dragover", (e) => {
      if (!(e as DragEvent).dataTransfer?.types.includes("Files")) return;
      e.preventDefault();
      drop.classList.add("over");
    });
    target.addEventListener("dragleave", () => drop.classList.remove("over"));
    target.addEventListener("drop", (e) => {
      const dt = (e as DragEvent).dataTransfer;
      if (!dt?.files.length) return;
      e.preventDefault();
      drop.classList.remove("over");
      addFiles(dt.files);
    });
  }
  picker.addEventListener("change", () => {
    if (picker.files) addFiles(picker.files);
    picker.value = "";
  });

  let dragIndex = -1;
  function render() {
    workspace.hidden = files.length === 0 && tool.minFiles > 0;
    drop.classList.toggle("compact", files.length > 0);
    list.replaceChildren(
      ...files.map((f, i) => {
        const move = (to: number) => {
          files.splice(to, 0, ...files.splice(i, 1));
          render();
        };
        const item = h(
          "li",
          { draggable: tool.multiple ? "true" : "false" },
          images ? h("img", { class: "thumb-sm", alt: "", src: previewOf(f) }) : h("span", { class: `doc doc-${kind.badge.toLowerCase()}` }, kind.badge),
          tool.fileLabels?.[i] ? h("span", { class: `file-label file-label-${i}` }, tool.fileLabels[i]) : null,
          h("span", { class: "name", title: f.name }, f.name),
          h("span", { class: "size" }, formatSize(f.size)),
          tool.multiple && h("button", { class: "icon-btn", type: "button", title: "Move up", disabled: i === 0, onclick: () => move(i - 1) }, "↑"),
          tool.multiple && h("button", { class: "icon-btn", type: "button", title: "Move down", disabled: i === files.length - 1, onclick: () => move(i + 1) }, "↓"),
          h("button", { class: "icon-btn", type: "button", title: "Remove", onclick: () => (files.splice(i, 1), changed()) }, "✕"),
        );
        item.addEventListener("dragstart", () => (dragIndex = i));
        item.addEventListener("dragover", (e) => dragIndex >= 0 && e.preventDefault());
        item.addEventListener("drop", (e) => {
          if (dragIndex < 0) return;
          e.preventDefault();
          e.stopPropagation();
          files.splice(i, 0, ...files.splice(dragIndex, 1));
          dragIndex = -1;
          render();
        });
        return item;
      }),
    );
    if (tool.multiple && files.length < (tool.maxFiles ?? Infinity)) list.append(h("li", { class: "add" }, h("button", { class: "btn", type: "button", onclick: () => picker.click() }, `+ Add more ${kind.plural}`)));
    action.disabled = files.length < tool.minFiles;
    action.title = action.disabled ? `Add at least ${tool.minFiles} ${tool.minFiles > 1 ? kind.plural : kind.noun}` : "";
  }

  /** Render the first page(s) of a PDF result next to the settings. */
  async function showResult(blob: Blob, name: string) {
    try {
      const { openPreview } = await import("./preview");
      const doc = await openPreview(new File([blob], name, { type: "application/pdf" }));
      const shown = Math.min(doc.pageCount, tool.previewPages ?? 1);
      const canvases = [];
      for (let i = 0; i < shown; i++) canvases.push(await doc.render(i, shown > 1 ? 640 : 460));
      const pages = doc.pageCount;
      doc.destroy();
      resultView.replaceChildren(h("figcaption", {}, shown > 1 ? `Result: first ${shown} of ${pages} pages` : `Result: page 1 of ${pages}`), ...canvases);
      resultView.hidden = false;
    } catch {
      resultView.hidden = true; // e.g. a protected result can't be previewed without its password
    }
  }

  function previewOf(f: File): string {
    if (!previews.has(f)) previews.set(f, URL.createObjectURL(f));
    return previews.get(f)!;
  }

  function showError(message: string) {
    status.replaceChildren(h("p", { class: "error" }, message));
  }

  let resultUrl = "";
  action.addEventListener("click", async () => {
    const problem = options.validate?.();
    if (problem) return showError(problem);
    const form = new FormData();
    for (const f of files) form.append(tool.multiple ? "files" : "file", f, f.name);
    options.collect(form);
    action.disabled = true;
    const bar = h("progress", { max: "1", value: "0" });
    const label = h("span", {}, "Uploading…");
    status.replaceChildren(h("div", { class: "working" }, label, bar));
    try {
      const result = await submit(tool.endpoint!, form, (p) => {
        bar.value = p;
        if (p >= 1) {
          label.textContent = "Processing…";
          bar.removeAttribute("value");
        }
      });
      if (resultUrl) URL.revokeObjectURL(resultUrl); // free the previous result's memory
      const url = (resultUrl = URL.createObjectURL(result.blob));
      const link = h("a", { class: "btn primary", href: url, download: result.filename }, `Download ${result.filename}`);
      const before = files.reduce((n, f) => n + f.size, 0);
      const saved = tool.showSavings && result.blob.size < before ? Math.round((1 - result.blob.size / before) * 100) : 0;
      const summary = tool.showSavings
        ? h("p", { class: "savings" }, saved ? `${formatSize(before)} → ${formatSize(result.blob.size)}, ${saved}% smaller.` : "This file is already as small as it can get without losing quality.")
        : null;
      status.replaceChildren(h("div", { class: "done" }, h("p", {}, "Done."), summary, link, h("button", { class: "btn link", type: "button", onclick: () => ((files = []), changed(), status.replaceChildren()) }, "Start over")));
      link.click();
      if (result.blob.type === "application/pdf") void showResult(result.blob, result.filename);
    } catch (err) {
      showError((err as Error).message);
    } finally {
      action.disabled = files.length < tool.minFiles;
    }
  });

  render();
  return h(
    "section",
    { class: "tool" },
    h("a", { class: "back", href: "#/" }, "← All tools"),
    h("h1", {}, tool.name),
    h("p", { class: "lead" }, tool.blurb),
    drop,
    picker,
    workspace,
  );
}

window.addEventListener("hashchange", route);
route();
