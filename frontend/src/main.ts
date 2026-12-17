import "./style.css";
import { fetchConfig, submit } from "./api";
import { formatSize, h } from "./dom";
import { OPTIONS } from "./options";
import { TOOLS, type Tool } from "./tools";

const app = document.getElementById("app")!;
const limits = { max_upload_mb: 200, max_files: 50 };
fetchConfig().then((c) => Object.assign(limits, c)).catch(() => {});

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
    h("p", { class: "lead" }, "Merge, split, rotate and more. Nothing leaves this server and nothing is kept."),
    h(
      "div",
      { class: "grid" },
      ...TOOLS.map((t) =>
        t.endpoint
          ? h("a", { class: "card", href: `#/${t.id}` }, h("span", { class: "icon" }, t.icon), h("h2", {}, t.name), h("p", {}, t.blurb))
          : h(
              "div",
              { class: "card soon", "aria-disabled": "true" },
              h("span", { class: "icon" }, t.icon),
              h("h2", {}, t.name),
              h("p", {}, t.blurb),
              h("span", { class: "badge" }, "Coming soon"),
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
  const picker = h("input", { type: "file", accept: "application/pdf,.pdf", multiple: tool.multiple, hidden: true });
  const action = h("button", { class: "btn primary", type: "button" }, tool.name);
  const workspace = h("div", { class: "workspace", hidden: true }, h("div", { class: "file-col" }, list), h("aside", { class: "side" }, options.el, action, status));

  const addFiles = (incoming: FileList | File[]) => {
    const pdfs = [...incoming].filter((f) => f.type === "application/pdf" || f.name.toLowerCase().endsWith(".pdf"));
    if (pdfs.length < incoming.length) showError("Only PDF files can be added.");
    else status.replaceChildren();
    const tooBig = pdfs.find((f) => f.size > limits.max_upload_mb * 1024 * 1024);
    if (tooBig) return showError(`${tooBig.name} is larger than ${limits.max_upload_mb} MB.`);
    files = tool.multiple ? [...files, ...pdfs].slice(0, limits.max_files) : pdfs.slice(0, 1);
    render();
  };

  const drop = h(
    "div",
    { class: "dropzone", tabindex: "0", role: "button", onclick: () => picker.click(), onkeydown: (e) => ["Enter", " "].includes((e as KeyboardEvent).key) && picker.click() },
    h("strong", {}, tool.multiple ? "Choose PDF files" : "Choose a PDF file"),
    h("span", {}, "or drop them here"),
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
    workspace.hidden = files.length === 0;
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
          h("span", { class: "doc" }, "PDF"),
          h("span", { class: "name", title: f.name }, f.name),
          h("span", { class: "size" }, formatSize(f.size)),
          tool.multiple && h("button", { class: "icon-btn", type: "button", title: "Move up", disabled: i === 0, onclick: () => move(i - 1) }, "↑"),
          tool.multiple && h("button", { class: "icon-btn", type: "button", title: "Move down", disabled: i === files.length - 1, onclick: () => move(i + 1) }, "↓"),
          h("button", { class: "icon-btn", type: "button", title: "Remove", onclick: () => (files.splice(i, 1), render()) }, "✕"),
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
    if (tool.multiple) list.append(h("li", { class: "add" }, h("button", { class: "btn", type: "button", onclick: () => picker.click() }, "+ Add more files")));
    action.disabled = files.length < tool.minFiles;
    action.title = action.disabled ? `Add at least ${tool.minFiles} files` : "";
  }

  function showError(message: string) {
    status.replaceChildren(h("p", { class: "error" }, message));
  }

  action.addEventListener("click", async () => {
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
      const url = URL.createObjectURL(result.blob);
      const link = h("a", { class: "btn primary", href: url, download: result.filename }, `Download ${result.filename}`);
      status.replaceChildren(h("div", { class: "done" }, h("p", {}, "Done."), link, h("button", { class: "btn link", type: "button", onclick: () => (files = [], render(), status.replaceChildren()) }, "Start over")));
      link.click();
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
