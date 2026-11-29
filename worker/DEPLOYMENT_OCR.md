# Galaxite private OCR worker deployment package

This is a prepared container recipe, not a deployed service. It is intended for a
Linux x86_64 VPS with enough RAM, disk, and CPU for PaddleOCR + ONNX Runtime.
GitHub Pages cannot host this process. Do not expose port 7860 directly to the
public internet; put it behind a private network or HTTPS reverse proxy and let
only the Supabase Edge Function reach it.

## Build

From the repository root:

```bash
docker build -f worker/Dockerfile.ocr -t galaxite-ocr:dev .
```

The image installs the CPU runtimes and Noto fonts. It deliberately does not
download model weights or Argos language packs during image build or API startup.

## Required model assets on the VPS

Place these files/directories outside the Git repository, for example under
`/opt/galaxite/models`:

- LaMa ONNX: `lama_fp32.onnx` (verify SHA-256 against
  `docs/OCR_MODEL_NOTICES.md` before use).
- BubblePop ONNX: `model_fp16.onnx` from the documented upstream model release.
- PaddleOCR 3.x Korean detection model directory.
- PaddleOCR 3.x Korean recognition model directory.
- Noto Sans Arabic font file from the system font package.

The PaddleOCR detection/recognition directories must be complete local model
directories in the format expected by PaddleOCR 3.x. The API is intentionally
configured with explicit local paths and will fail startup if they are absent;
it must not download model files when a request arrives.

The supplied `Dockerfile.ocr` installs both Argos language packs
while building the image, so they are available when the container starts. If
you run the worker outside this Docker image, install them in that same runtime:

```bash
argospm update
argospm install translate-ko_en
argospm install translate-en_ar
```

English source text uses English-to-Arabic directly. Korean uses Korean-to-English
then English-to-Arabic. Missing language packs cause processing to fail closed.

## Start (example)

Create a private environment file on the VPS (never commit it):

```dotenv
GALAXITE_OCR_API_TOKEN=REPLACE_WITH_A_RANDOM_SECRET_AT_LEAST_32_CHARACTERS
GALAXITE_LAMA_MODEL=/models/lama_fp32.onnx
GALAXITE_BUBBLE_MODEL=/models/model_fp16.onnx
GALAXITE_OCR_DET_MODEL_DIR=/models/paddle-det
GALAXITE_OCR_REC_MODEL_DIR=/models/paddle-rec
GALAXITE_ARABIC_FONT=/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf
GALAXITE_OCR_BIND=0.0.0.0
GALAXITE_OCR_PORT=7860
GALAXITE_OCR_MAX_CONCURRENT=1
```

Then start with read-only model mounts and bind the port only on localhost until
a private network/reverse proxy is configured:

```bash
docker run -d --name galaxite-ocr --restart unless-stopped \
  --env-file /opt/galaxite/ocr.env \
  -p 127.0.0.1:7860:7860 \
  -v /opt/galaxite/models:/models:ro \
  galaxite-ocr:dev
```

The Argos language packages are installed into the supplied image at build time.
This example is not a complete one-command deployment until the local PaddleOCR,
LaMa, and BubblePop model directories are provisioned and verified.

## Required secrets in Supabase (server-side only)

After the worker is actually running and reachable privately, configure the
Supabase Edge Function secrets:

- `GALAXITE_OCR_WORKER_URL`: HTTPS URL reachable from Supabase Edge Functions.
- `GALAXITE_OCR_API_TOKEN`: the exact same random token configured on the worker.

The Supabase project URL and secret/service-role key are provided by Supabase
Edge Function runtime. Never add any of these secrets to frontend config or Git.


## Required Cloudflare R2 secrets (Edge Function only)

The translation gateway now has a private S3-compatible R2 adapter. Before the
persistent cache can run, create/configure an R2 bucket manually after explicit
owner approval, keep it private, and create credentials scoped only to that bucket.
Set these secrets on the Supabase Edge Function runtime:

- `GALAXITE_R2_ACCOUNT_ID`: Cloudflare account ID.
- `GALAXITE_R2_BUCKET`: exact private bucket name.
- `GALAXITE_R2_ACCESS_KEY_ID`: bucket-scoped R2 access key ID.
- `GALAXITE_R2_SECRET_ACCESS_KEY`: matching secret access key.

These values are not needed on the OCR worker and must never be committed,
placed in frontend variables, or sent to the browser. The gateway checks that
R2 is configured before claiming a translation job, so it will not spend OCR
resources when the cache destination is unavailable. The bucket must not be
public; image reads and writes are performed only by the server-side gateway.

The reader receives a short-lived (5-minute) presigned GET URL for one translated
object. The browser downloads image bytes directly from R2; the Supabase Edge
Function does not proxy every image response. Configure this CORS policy on the
private bucket before enabling the reader (the bucket itself remains private):

```json
[
  {
    "AllowedOrigins": [
      "https://galaxite-preview.pages.dev",
      "https://feature-temporary-ocr-reader.galaxite-preview.pages.dev",
      "https://galaxitescans.com",
      "https://www.galaxitescans.com",
      "https://shadi-204.github.io"
    ],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": [],
    "ExposeHeaders": ["Content-Type", "Content-Length", "Cache-Control"],
    "MaxAgeSeconds": 3600
  }
]
```

Presigned URLs are temporary browser capabilities, not permanent public object
links. Do not enable public bucket access or add R2 credentials to frontend code.

## Validation before enabling the reader

1. Confirm `GET /healthz` returns healthy only after all models and Argos pairs load.
2. Send one authorized, licensed test page through the private gateway.
3. Confirm the output is WebP, same dimensions, Arabic text, and visually acceptable.
4. Confirm source and output bytes are absent from Storage, CDN, logs, and workflow artifacts.
5. Confirm published non-premium chapters work and premium chapters remain blocked
   until subscription identity checks are implemented.
6. Only then deploy the Edge Function and migration, and only after explicit owner approval.

No service, Edge Function, migration, or production website is deployed by adding
these files.
