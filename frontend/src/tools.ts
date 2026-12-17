export interface Tool {
  id: string;
  name: string;
  blurb: string;
  icon: string;
  endpoint?: string; // undefined = not built yet
  multiple: boolean; // accepts several files
  minFiles: number;
  accepts?: "pdf" | "image"; // default pdf
  /** Show how much smaller the result is than the upload. */
  showSavings?: boolean;
}

export const TOOLS: Tool[] = [
  { id: "merge", name: "Merge PDF", blurb: "Combine several PDFs into one, in the order you choose.", icon: "⧉", endpoint: "/api/merge", multiple: true, minFiles: 2 },
  { id: "split", name: "Split PDF", blurb: "Split by page ranges, every N pages, or pull out selected pages.", icon: "✂", endpoint: "/api/split", multiple: false, minFiles: 1 },
  { id: "compress", name: "Compress PDF", blurb: "Shrink file size while keeping the quality you need.", icon: "⇲", endpoint: "/api/compress", multiple: true, minFiles: 1, showSavings: true },
  { id: "organize", name: "Organize PDF", blurb: "Reorder, rotate, delete and duplicate pages, or add blank ones.", icon: "☰", endpoint: "/api/organize", multiple: false, minFiles: 1 },
  { id: "rotate", name: "Rotate PDF", blurb: "Turn every page, or just the ones you pick.", icon: "↻", endpoint: "/api/rotate", multiple: true, minFiles: 1 },
  { id: "page-numbers", name: "Page numbers", blurb: "Stamp page numbers where you want them, in your own format.", icon: "#", endpoint: "/api/page-numbers", multiple: false, minFiles: 1 },
  { id: "watermark", name: "Watermark", blurb: "Put text or an image over or under your pages.", icon: "◈", endpoint: "/api/watermark", multiple: false, minFiles: 1 },
  { id: "crop", name: "Crop PDF", blurb: "Trim margins, or cut away the white space automatically.", icon: "⛶", endpoint: "/api/crop", multiple: false, minFiles: 1 },
  { id: "protect", name: "Protect PDF", blurb: "Lock a PDF with a password and AES-256 encryption.", icon: "🔒", endpoint: "/api/protect", multiple: false, minFiles: 1 },
  { id: "unlock", name: "Unlock PDF", blurb: "Remove a password you know, and any restrictions.", icon: "🔓", endpoint: "/api/unlock", multiple: false, minFiles: 1 },
  { id: "repair", name: "Repair PDF", blurb: "Rebuild damaged or truncated PDFs that won't open.", icon: "✚", endpoint: "/api/repair", multiple: true, minFiles: 1 },
  { id: "pdf-to-images", name: "PDF to images", blurb: "Turn pages into JPG or PNG, or pull out the pictures inside.", icon: "▣", endpoint: "/api/pdf-to-images", multiple: false, minFiles: 1 },
  { id: "images-to-pdf", name: "Images to PDF", blurb: "Turn JPG, PNG and other images into a PDF.", icon: "⬒", endpoint: "/api/images-to-pdf", multiple: true, minFiles: 1, accepts: "image" },
  { id: "office-to-pdf", name: "Office to PDF", blurb: "Convert Word, Excel and PowerPoint files.", icon: "⇄", multiple: true, minFiles: 1 },
  { id: "pdf-to-office", name: "PDF to Office", blurb: "Turn PDFs into editable Word documents.", icon: "⇆", multiple: false, minFiles: 1 },
  { id: "pdfa", name: "PDF to PDF/A", blurb: "Convert to the archival PDF/A format.", icon: "⌂", multiple: true, minFiles: 1 },
  { id: "ocr", name: "OCR PDF", blurb: "Make scanned PDFs searchable.", icon: "⌕", multiple: false, minFiles: 1 },
  { id: "sign", name: "Sign PDF", blurb: "Add your signature to a document.", icon: "✍", multiple: false, minFiles: 1 },
  { id: "edit", name: "Edit PDF", blurb: "Add text, shapes and notes.", icon: "✎", multiple: false, minFiles: 1 },
];
