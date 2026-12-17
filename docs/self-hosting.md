# Self-hosting PDFYard

PDFYard is one Docker image with everything inside: the web app, the API and the programs it drives (qpdf, Ghostscript, Poppler, LibreOffice, Tesseract). It needs no database and keeps no state, so running it is a single container.

## Quick start

```sh
docker run -d --name pdfyard -p 8080:8080 --restart unless-stopped \
  --tmpfs /tmp/pdfyard \
  tsmithscott/pdfyard:latest
```

Open http://localhost:8080.

The same image is also published to GitHub as `ghcr.io/tsmithscott/pdf-yard`. Besides `latest`, every release is tagged with its full version (`1.0.0`), minor (`1.0`) and major (`1`), so you can pin as tightly as you like.

Or with Docker Compose, using the [docker-compose.yml](../docker-compose.yml) in the repository:

```sh
docker compose up -d
```

Images are published for `linux/amd64` and `linux/arm64` (Raspberry Pi 4/5, Apple silicon, Graviton).

## Which tag to use

| Tag | What it is |
| --- | --- |
| `latest` | The newest build of `main`. Updated on every merge. |
| `1.0.0` | One exact release. Never changes. |
| `1.0` | The newest patch release of 1.0. |
| `sha-abc1234` | One exact commit. |

Pin a version tag (`1.0`) on servers you don't want to change without you.

## Settings

All settings are environment variables.

| Variable | Default | Meaning |
| --- | --- | --- |
| `PDFYARD_MAX_UPLOAD_MB` | `200` | Largest single upload, in MB |
| `PDFYARD_MAX_FILES` | `50` | Most files in one request (merge, images to PDF) |
| `PDFYARD_WORK_DIR` | `/tmp/pdfyard` | Scratch space for uploads while they're processed |
| `PDFYARD_ALLOW_PRIVATE_URLS` | `false` | Let HTML to PDF fetch pages on private networks (LAN, localhost, cloud metadata addresses) |
| `PDFYARD_OCR_JOBS` | up to 4 | CPU cores one OCR or PDF/A job may use |

## Where files go

Each request gets its own folder under `PDFYARD_WORK_DIR`. The folder is deleted as soon as the result has been sent, or when the request fails. Folders left by a crash are removed when the container starts.

To keep uploads off disk entirely, mount a tmpfs there (as in the examples above). Give it room for the largest job you expect, roughly three times your largest upload:

```sh
--tmpfs /tmp/pdfyard:size=1g
```

## Resources

| | Minimum | Comfortable |
| --- | --- | --- |
| Memory | 1 GB | 2 to 4 GB for OCR, Office conversion and large files |
| CPU | 1 core | 2 to 4 cores; OCR uses up to `PDFYARD_OCR_JOBS` cores per job |
| Disk | about 1.5 GB for the image | |

Cap them with `--memory 2g --cpus 2` (or `deploy.resources.limits` in Compose) on a shared machine.

## Put it behind a reverse proxy

PDFYard has **no login**. Anyone who can reach it can use it and the server's CPU. On anything other than a trusted home network, put it behind a reverse proxy that adds HTTPS and authentication.

Two things to set on any proxy:

- **Upload size.** Allow bodies at least as large as `PDFYARD_MAX_UPLOAD_MB` times the number of files you merge at once. A too-small limit shows up as "Request failed (413)".
- **Timeouts.** OCR of a long scan or a big Office conversion can take minutes. Allow 10 minutes or more for reading the response.

### Caddy

Caddy gets a certificate for you. Generate the password hash with `caddy hash-password`.

```caddyfile
pdf.example.com {
	basic_auth {
		admin $2a$14$replace.with.your.hash
	}
	request_body {
		max_size 500MB
	}
	reverse_proxy pdfyard:8080 {
		transport http {
			read_timeout 15m
		}
	}
}
```

### nginx

```nginx
server {
    listen 443 ssl;
    server_name pdf.example.com;
    # ssl_certificate ... ;

    auth_basic "PDFYard";
    auth_basic_user_file /etc/nginx/pdfyard.htpasswd;   # htpasswd -c ... admin

    client_max_body_size 500m;
    proxy_request_buffering off;   # stream uploads straight through
    proxy_read_timeout 900s;
    proxy_send_timeout 900s;

    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

For single sign-on, put an identity-aware proxy such as Authelia, Authentik or oauth2-proxy in front instead of basic auth.

PDFYard can be served at the root of a host name. Serving it under a sub-path (`example.com/pdf/`) isn't supported yet.

## Health check

`GET /api/health` answers `{"status": "ok", "version": "..."}`. The image has a Docker `HEALTHCHECK` that uses it, so `docker ps` shows whether the container is healthy.

## Upgrading

```sh
docker pull tsmithscott/pdfyard:latest
docker rm -f pdfyard
docker run -d ... # the same command as before
```

With Compose: `docker compose pull && docker compose up -d`. There's no data to migrate.

## Building your own image

OCR languages are Tesseract language packs. The image includes English, German, French, Spanish, Italian, Portuguese, Dutch and Polish. Build with others (codes from the [Tesseract list](https://tesseract-ocr.github.io/tessdoc/Data-Files-in-different-versions.html)):

```sh
git clone https://github.com/tsmithscott/pdf-yard.git
cd pdf-yard
docker build --build-arg OCR_LANGUAGES="eng jpn chi_sim ara" -t pdfyard:custom .
```

## Privacy and security notes

- Nothing is stored. Uploads and results exist only for the length of the request.
- PDFYard makes no outgoing connections, except HTML to PDF fetching the web page a user asks for. That fetch refuses private and local addresses unless `PDFYARD_ALLOW_PRIVATE_URLS` is set, so the server can't be used to reach machines on your network.
- Redact PDF rebuilds every page that has a redaction as an image, so the text, images and links under the boxes are gone from the file, not just covered. It also removes the document's metadata, attachments and scripts unless you turn that off. Pages without redactions are left as they were.
- Sign PDF places a picture of a signature. It isn't a certificate-based digital signature.
- The container runs as an unprivileged user (uid 10001).
