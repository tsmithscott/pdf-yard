export interface Tool {
  id: string;
  name: string;
  blurb: string;
  icon: string;
  endpoint?: string; // undefined = not built yet
  multiple: boolean; // accepts several files
  minFiles: number;
}

export const TOOLS: Tool[] = [
  { id: "merge", name: "Merge PDF", blurb: "Combine several PDFs into one, in the order you choose.", icon: "⧉", endpoint: "/api/merge", multiple: true, minFiles: 2 },
  { id: "split", name: "Split PDF", blurb: "Split by page ranges, every N pages, or pull out selected pages.", icon: "✂", endpoint: "/api/split", multiple: false, minFiles: 1 },
  { id: "rotate", name: "Rotate PDF", blurb: "Turn every page, or just the ones you pick.", icon: "↻", endpoint: "/api/rotate", multiple: true, minFiles: 1 },
  { id: "compress", name: "Compress PDF", blurb: "Shrink file size while keeping quality.", icon: "⇲", multiple: true, minFiles: 1 },
  { id: "organize", name: "Organize PDF", blurb: "Reorder, delete and insert pages.", icon: "☰", multiple: false, minFiles: 1 },
  { id: "page-numbers", name: "Page numbers", blurb: "Stamp page numbers onto your PDF.", icon: "#", multiple: false, minFiles: 1 },
  { id: "watermark", name: "Watermark", blurb: "Add text or an image over your pages.", icon: "◈", multiple: false, minFiles: 1 },
  { id: "protect", name: "Protect PDF", blurb: "Lock a PDF with a password.", icon: "🔒", multiple: false, minFiles: 1 },
  { id: "unlock", name: "Unlock PDF", blurb: "Remove a password you know.", icon: "🔓", multiple: false, minFiles: 1 },
  { id: "pdf-to-jpg", name: "PDF to JPG", blurb: "Turn pages into images.", icon: "▣", multiple: false, minFiles: 1 },
  { id: "office-to-pdf", name: "Office to PDF", blurb: "Convert Word, Excel and PowerPoint files.", icon: "⇄", multiple: true, minFiles: 1 },
  { id: "ocr", name: "OCR PDF", blurb: "Make scanned PDFs searchable.", icon: "⌕", multiple: false, minFiles: 1 },
];
