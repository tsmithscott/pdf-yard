export interface Result {
  blob: Blob;
  filename: string;
}

function filenameFrom(header: string | null, fallback: string): string {
  if (!header) return fallback;
  const star = /filename\*=(?:UTF-8'')?([^;]+)/i.exec(header);
  if (star) return decodeURIComponent(star[1].trim().replace(/"/g, ""));
  const plain = /filename="?([^";]+)"?/i.exec(header);
  return plain ? plain[1] : fallback;
}

/** POST a form and resolve with the file the server sends back. Reports upload progress 0..1. */
export function submit(
  endpoint: string,
  form: FormData,
  onProgress: (fraction: number) => void,
): Promise<Result> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", endpoint);
    xhr.responseType = "blob";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded / e.total);
    xhr.onerror = () => reject(new Error("Could not reach the server"));
    xhr.onload = async () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        resolve({
          blob: xhr.response,
          filename: filenameFrom(xhr.getResponseHeader("content-disposition"), "result.pdf"),
        });
        return;
      }
      let message = `Request failed (${xhr.status})`;
      try {
        const body = JSON.parse(await (xhr.response as Blob).text());
        if (typeof body.detail === "string") message = body.detail;
        else if (Array.isArray(body.detail)) message = body.detail.map((d: { msg: string }) => d.msg).join("; ");
      } catch {
        /* keep generic message */
      }
      reject(new Error(message));
    };
    xhr.send(form);
  });
}

export interface ServerConfig {
  max_upload_mb: number;
  max_files: number;
  ocr_languages: string[];
}

/** Server limits and capabilities, fetched once. */
export const serverConfig: Promise<ServerConfig> = fetch("/api/config")
  .then((r) => r.json())
  .catch(() => ({ max_upload_mb: 200, max_files: 50, ocr_languages: ["eng"] }));
