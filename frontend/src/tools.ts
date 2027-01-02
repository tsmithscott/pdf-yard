/** What a tool takes as input. */
export interface FileKind {
  noun: string; // "PDF file"
  plural: string; // "PDF files"
  accept: string; // the file picker's accept attribute
  extensions: string[]; // lowercase, with dot
  badge: string; // shown in the file list
  images?: boolean; // show thumbnails
}

export const PDF: FileKind = { noun: "PDF file", plural: "PDF files", accept: "application/pdf,.pdf", extensions: [".pdf"], badge: "PDF" };
export const IMAGE: FileKind = {
  noun: "image",
  plural: "images",
  accept: "image/*",
  extensions: [".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".tif", ".tiff"],
  badge: "IMG",
  images: true,
};
const WORD_EXT = [".docx", ".doc", ".odt", ".rtf", ".txt"];
const EXCEL_EXT = [".xlsx", ".xls", ".xlsm", ".ods", ".csv"];
const POWERPOINT_EXT = [".pptx", ".ppt", ".ppsx", ".pps", ".odp"];
const kind = (noun: string, plural: string, extensions: string[], badge: string): FileKind => ({ noun, plural, accept: extensions.join(","), extensions, badge });
export const WORD = kind("Word document", "Word documents", WORD_EXT, "DOC");
export const EXCEL = kind("spreadsheet", "spreadsheets", EXCEL_EXT, "XLS");
export const POWERPOINT = kind("presentation", "presentations", POWERPOINT_EXT, "PPT");
export const HTML = kind("HTML file", "HTML files", [".html", ".htm", ".xhtml"], "HTML");

export interface Tool {
  id: string;
  name: string;
  blurb: string;
  icon: string;
  endpoint?: string; // undefined = not built yet
  multiple: boolean; // accepts several files
  minFiles: number; // 0 = files are optional (the options can stand in for them)
  maxFiles?: number;
  /** Names for the files by position, e.g. ["Original", "Changed"]. */
  fileLabels?: string[];
  /** How many pages of a PDF result to preview. Default 1. */
  previewPages?: number;
  accepts?: FileKind; // default PDF
  /** Show how much smaller the result is than the upload. */
  showSavings?: boolean;
  group: "organize" | "optimize" | "convert-to" | "convert-from" | "edit" | "security";
}

export const GROUPS: [Tool["group"], string][] = [
  ["organize", "Organize"],
  ["optimize", "Optimize"],
  ["convert-to", "Convert to PDF"],
  ["convert-from", "Convert from PDF"],
  ["edit", "Edit"],
  ["security", "Security"],
];

export const TOOLS: Tool[] = [
  { id: "merge", name: "Merge PDF", blurb: "Combine several PDFs into one, in the order you choose.", icon: "⧉", endpoint: "/api/merge", multiple: true, minFiles: 2, group: "organize" },
  { id: "split", name: "Split PDF", blurb: "Split by page ranges, every N pages, or pull out selected pages.", icon: "✂", endpoint: "/api/split", multiple: false, minFiles: 1, group: "organize" },
  { id: "organize", name: "Organize PDF", blurb: "Reorder, rotate, delete and duplicate pages, or add blank ones.", icon: "☰", endpoint: "/api/organize", multiple: false, minFiles: 1, group: "organize" },
  { id: "rotate", name: "Rotate PDF", blurb: "Turn every page, or just the ones you pick.", icon: "↻", endpoint: "/api/rotate", multiple: true, minFiles: 1, group: "organize" },
  { id: "compress", name: "Compress PDF", blurb: "Shrink file size while keeping the quality you need.", icon: "⇲", endpoint: "/api/compress", multiple: true, minFiles: 1, showSavings: true, group: "optimize" },
  { id: "repair", name: "Repair PDF", blurb: "Rebuild damaged or truncated PDFs that won't open.", icon: "✚", endpoint: "/api/repair", multiple: true, minFiles: 1, group: "optimize" },
  { id: "ocr", name: "OCR PDF", blurb: "Make scanned PDFs searchable, with text you can select and copy.", icon: "⌕", endpoint: "/api/ocr", multiple: false, minFiles: 1, group: "optimize" },
  { id: "pdfa", name: "PDF to PDF/A", blurb: "Convert to PDF/A, the ISO standard for long term archiving.", icon: "⌂", endpoint: "/api/pdfa", multiple: true, minFiles: 1, group: "optimize" },
  { id: "word-to-pdf", name: "Word to PDF", blurb: "Convert DOCX, DOC, ODT and RTF documents to PDF.", icon: "W", endpoint: "/api/office-to-pdf", multiple: true, minFiles: 1, accepts: WORD, group: "convert-to" },
  { id: "powerpoint-to-pdf", name: "PowerPoint to PDF", blurb: "Convert PPTX, PPT and ODP slideshows to PDF.", icon: "P", endpoint: "/api/office-to-pdf", multiple: true, minFiles: 1, accepts: POWERPOINT, group: "convert-to" },
  { id: "excel-to-pdf", name: "Excel to PDF", blurb: "Convert XLSX, XLS, ODS and CSV spreadsheets to PDF.", icon: "X", endpoint: "/api/office-to-pdf", multiple: true, minFiles: 1, accepts: EXCEL, group: "convert-to" },
  { id: "html-to-pdf", name: "HTML to PDF", blurb: "Turn a web page or an HTML file into a PDF.", icon: "</>", endpoint: "/api/html-to-pdf", multiple: false, minFiles: 0, accepts: HTML, group: "convert-to" },
  { id: "images-to-pdf", name: "Images to PDF", blurb: "Turn JPG, PNG and other images into a PDF.", icon: "⬒", endpoint: "/api/images-to-pdf", multiple: true, minFiles: 1, accepts: IMAGE, group: "convert-to" },
  { id: "pdf-to-word", name: "PDF to Word", blurb: "Turn a PDF into a Word document you can edit.", icon: "W", endpoint: "/api/pdf-to-word", multiple: false, minFiles: 1, group: "convert-from" },
  { id: "pdf-to-powerpoint", name: "PDF to PowerPoint", blurb: "Turn each page into a slide, with text you can edit.", icon: "P", endpoint: "/api/pdf-to-powerpoint", multiple: false, minFiles: 1, group: "convert-from" },
  { id: "pdf-to-excel", name: "PDF to Excel", blurb: "Pull the tables out of a PDF into a spreadsheet.", icon: "X", endpoint: "/api/pdf-to-excel", multiple: false, minFiles: 1, group: "convert-from" },
  { id: "pdf-to-images", name: "PDF to images", blurb: "Turn pages into JPG or PNG, or pull out the pictures inside.", icon: "▣", endpoint: "/api/pdf-to-images", multiple: false, minFiles: 1, group: "convert-from" },
  { id: "page-numbers", name: "Page numbers", blurb: "Stamp page numbers where you want them, in your own format.", icon: "#", endpoint: "/api/page-numbers", multiple: false, minFiles: 1, group: "edit" },
  { id: "watermark", name: "Watermark", blurb: "Put text or an image over or under your pages.", icon: "◈", endpoint: "/api/watermark", multiple: false, minFiles: 1, group: "edit" },
  { id: "crop", name: "Crop PDF", blurb: "Trim margins, or cut away the white space automatically.", icon: "⛶", endpoint: "/api/crop", multiple: false, minFiles: 1, group: "edit" },
  { id: "edit", name: "Edit PDF", blurb: "Click text to change it, or add text, pictures, shapes and notes.", icon: "✎", endpoint: "/api/edit", multiple: false, minFiles: 1, group: "edit" },
  { id: "compare", name: "Compare PDF", blurb: "See what changed between two versions, side by side.", icon: "⇆", endpoint: "/api/compare", multiple: true, minFiles: 2, maxFiles: 2, fileLabels: ["Original", "Changed"], previewPages: 2, group: "edit" },
  { id: "sign", name: "Sign PDF", blurb: "Draw, type or upload your signature and place it on the pages.", icon: "✍", endpoint: "/api/sign", multiple: false, minFiles: 1, group: "security" },
  { id: "redact", name: "Redact PDF", blurb: "Black out text and areas for good. Nothing underneath can be recovered.", icon: "▇", endpoint: "/api/redact", multiple: false, minFiles: 1, group: "security" },
  { id: "protect", name: "Protect PDF", blurb: "Lock a PDF with a password and AES-256 encryption.", icon: "🔒", endpoint: "/api/protect", multiple: false, minFiles: 1, group: "security" },
  { id: "unlock", name: "Unlock PDF", blurb: "Remove a password you know, and any restrictions.", icon: "🔓", endpoint: "/api/unlock", multiple: false, minFiles: 1, group: "security" },
];
