# Galaxite ingestion worker

This worker supports explicitly authorized Galaxite JSON feeds plus public catalogue adapters for Asura, Team-X, and Azora. Team-X and Azora are metadata-first Arabic sources; their chapter images are fetched only when the page is visibly public. It does not sign in, bypass access controls, unlock paid chapters, or publish automatically. New works and chapters remain unpublished until an Owner reviews them.

## Feed contract

The authorized source must serve `https://YOUR-DOMAIN/galaxite-feed.json`:

```json
{
  "schema": "galaxite-feed-v1",
  "works": [
    {
      "title": "Example title",
      "type": "مانهوا",
      "genres": ["أكشن"],
      "description": "Description",
      "cover_url": "https://YOUR-DOMAIN/images/cover.webp",
      "chapters": [
        {
          "number": 1,
          "title": "Chapter 1",
          "pages": [
            "https://YOUR-DOMAIN/pages/chapter-1/001.webp",
            "https://YOUR-DOMAIN/pages/chapter-1/002.webp"
          ]
        }
      ]
    }
  ]
}
```

Only use content you own or have written permission to ingest. The worker restricts page URLs to the same host as the registered feed, HTTPS only, public IP addresses only, images up to 18 MiB each, 200 pages per chapter, and 100 works per feed. It rejects unknown adapters and non-authorized/disabled sources.

## Public source adapters

### Asura Scans

The `asura_scans` adapter reads the public browse pages, comic detail pages, and publicly accessible chapter pages. It imports work/chapter metadata and stores only page URL metadata for its selected newest chapters. It does not download chapter image bytes in this adapter. New records remain unpublished; a page being available is not approval to publish.

### Team-X

The `teamx_html` adapter reads the public catalogue at `https://olympustaff.com/series?page=N`, public series pages at `/series/{slug}`, and public chapter pages at `/series/{slug}/{chapter}`. Chapter images are accepted only from `cdn.olympustaff.com` and only when the page exposes an episode/page image element. The parser does not use login cookies or paid-chapter purchase flows.

### Azora

The `azora` adapter reads public catalogue pages at `https://azorafly.com/?page=N`, series pages at `/series/{slug}`, and chapter pages at `/series/{slug}/chapter-{number}`. Chapter images are accepted only from `storage.azorafly.com` and visible page-image elements. A locked chapter or a page without public images is marked `locked`/ `unavailable`; it is not downloaded.

### Multi-source identity and reader routing

Each external work is recorded in `site_work_source_links`; each chapter gets a separate `site_chapter_source_links` row with language and access status. Exact normalized titles can link to an existing work. Fuzzy candidates are marked `pending_review` and are not merged until an Owner confirms the match. New works and chapters are inserted unpublished.

All chapter metadata is imported. To keep ingestion bounded, only the newest chapter per work is pre-fetched by default (`ARABIC_INITIAL_CHAPTERS=1`). Other public chapters are resolved on demand by `refresh-chapter-images`. When a verified Team-X/Azora Arabic page is selected, `translate-chapter-page` serves its original Arabic image bytes through the gateway without invoking OCR, Argos, or R2 translation caching. Asura/English pages continue through the temporary OCR pipeline.

## Run through free GitHub Actions

See [DEPLOYMENT.md](DEPLOYMENT.md). The scheduled workflow uses a bounded one-shot run, one job per invocation, and repository Actions secrets. GitHub hourly scheduling only activates when the workflow exists on the repository default branch; manual runs can target `galaxite-preview` during testing.

## Legacy continuous worker mode

Use Python 3.11+ and install:

```bash
python -m pip install -r worker/requirements.txt
python worker/ingestion_worker.py
```

Set these environment variables in the worker host's secret manager (never in GitHub or browser code):

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY` (server-side secret only)
- `SUPABASE_CHAPTERS_BUCKET=galaxite-chapters` (optional)
- `POLL_SECONDS=15` (optional)
- `ASURA_INITIAL_CHAPTERS=3` (optional; newest chapters whose page images are queued)
- `ASURA_BROWSE_PAGES=22` (optional; bounded browse pagination)

The service-role key is highly privileged. Do not paste it into chat, commit it, or expose it to frontend code. Run one worker instance initially. The existing `claim_site_ingestion_job` RPC uses row locks to prevent two workers claiming the same job.

## Enable a source

1. Register a source URL whose host you control and which serves the feed contract above.
2. Confirm you own the content or have written permission.
3. Set adapter key to `galaxite_json_feed`, authorization status to `authorized`, and only then enable it.
4. The worker queues `discover_works` automatically at the configured polling interval.
5. Review imported items in the Galaxite admin dashboard and publish manually.

The worker implements scheduled `discover_works`, `fetch_chapter`, and Asura-specific `fetch_asura_chapter`. OCR/cleaning/translation/typesetting remain separate and are not used for chapters already translated into Arabic. Private chapter images remain in the private Storage bucket and are served only through the reader gateway.


### Optional offline translation setup

The worker has a separate optional dependency file so the ingestion worker and
lightweight CI tests do not download translation runtimes or model weights:

```bash
python -m pip install -r worker/requirements-translation.txt
argospm update
argospm install translate-ko_en
argospm install translate-en_ar
```

The intended Korean-to-Arabic route is Korean → English → Arabic. English text
uses English → Arabic directly. Argos language models are separate downloads and
must be installed on the private worker before enabling this provider. Do not
download them in GitHub Actions or commit model files to the repository. If either
required pair is missing, translation fails closed and the page is not returned
as a successful Arabic result.


### Optional LaMa cleanup and Arabic lettering providers

`temporary_ocr_providers.py` contains opt-in local providers:

- `LaMaONNXInpaintingProvider` runs a preloaded ONNX Runtime session on 512×512 square crops around OCR polygons. It dilates the mask, zeros masked input pixels as required by the model, and composites the reconstruction only through the mask so the rest of the page is preserved.
- `BubblePopArabicLetteringProvider` uses the small Apache-2.0 BubblePop ONNX model to match OCR regions to segmented speech-bubble interiors, derive a safe inner rectangle, and combine multiple OCR lines into one Arabic block. Unmatched text fails closed.
- `PillowArabicLetteringProvider` uses Pillow's RAQM engine for Arabic shaping and right-to-left layout. It requires an explicit Arabic font path and refuses to render if RAQM is unavailable or the text cannot fit.

The selected model candidate is `sapienkit/LaMa-ONNX` (`lama_fp32.onnx`), whose model card documents the image/mask tensor contract and Apache-2.0 license. The model is about 208 MB and is not stored by the app, repository, or production worker. The isolated real-model smoke workflow downloads it temporarily and removes it when the job ends. Download it manually to a private worker model directory only when you are ready to test:

```bash
mkdir -p /opt/galaxite/models
curl -L 'https://huggingface.co/sapienkit/LaMa-ONNX/resolve/main/lama_fp32.onnx' -o /opt/galaxite/models/lama_fp32.onnx
echo '1faef5301d78db7dda502fe59966957ec4b79dd64e16f03ed96913c7a4eb68d6  /opt/galaxite/models/lama_fp32.onnx' | sha256sum -c -
```

Install the optional runtime separately from the ingestion worker:

```bash
python -m pip install -r worker/requirements-ocr-providers.txt
sudo apt-get install -y fonts-noto-core
fc-match -f '%{file}\n' 'Noto Sans Arabic' | head -n 1
```

Pass the verified model path to `create_lama_session(...)`, then pass the session to `LaMaONNXInpaintingProvider`. Pass the resolved Arabic font file to `PillowArabicLetteringProvider`. Do not commit the model or font files. The model card identifies the LaMa/ONNX model as Apache-2.0 and requests Places2 attribution; preserve the license/attribution notice when distributing the model.

**Bubble layout:** the temporary OCR API now expects a local BubblePop ONNX model (`GALAXITE_BUBBLE_MODEL`) to match OCR polygons to speech-bubble interiors and derive safe lettering boxes. Regions that do not match a bubble fail closed; the old expanded-OCR-box heuristic is not used by the production API. BubblePop weights are not stored or committed; the isolated smoke workflow downloads them temporarily and removes them after testing. The model still needs visual QA on real Galaxite pages, especially transparent bubbles, long tails, and sound effects. Never publish these results automatically.


## Safety and failure handling

- No automatic publishing.
- No generic HTML scraping, login, paywall bypass, or anti-bot circumvention.
- Redirects to other hosts, HTTP URLs, private-network targets, unsupported media, and oversized files are rejected.
- Failed jobs retry through the existing claim recovery flow; after three attempts they move to `needs_attention`.
- Never store secrets in source control. Keep model weights and downloaded chapter files out of the repository.


## Temporary OCR pipeline foundation

`temporary_ocr_pipeline.py` adds a fail-closed, one-page orchestration boundary:
OCR regions and confidence are validated, translations are requested through an
adapter, inpainting and Arabic lettering are mandatory provider interfaces, and
all intermediate files live in a `TemporaryDirectory` that is removed on success
or failure. It accepts image bytes only; it deliberately does not fetch URLs,
resolve chapter IDs, expose an HTTP endpoint, or persist output images.

The optional `ArgosTranslationProvider` requires Argos and an installed language
pair on the worker. The `PaddleOCRProvider` wraps an already initialized PaddleOCR
3.x engine. A separate private byte-only HTTP service now wires PaddleOCR, Argos,
LaMa, BubblePop, and Arabic lettering when all local model files and fonts are
configured. A Supabase gateway and Arabic-only reader integration also exist on the
development branch, but neither service is deployed and no real licensed manga
page has passed visual QA. A real-weight synthetic-page integration smoke test
passed in [GitHub Actions run 46196972207](https://github.com/shadi-204/galaxite-site/actions/runs/46196972207):
PaddleOCR, Argos KO→EN→AR, LaMa, BubblePop, and Arabic RAQM lettering completed
one synthetic page. Its temporary model files and images were removed at job
end; nothing was committed or uploaded as an artifact. This does not establish
visual quality on real pages or full-chapter throughput.

The OCR container recipe and deployment prerequisites are documented in
[DEPLOYMENT_OCR.md](DEPLOYMENT_OCR.md). Do not connect this module to the public
reader until a private worker is deployed and a licensed real-page test passes.

Run its lightweight tests (Pillow, NumPy, and headless OpenCV; no model download):

```bash
python -m pip install Pillow
python -m unittest discover -s worker -p 'test_*.py'
```
### Arabic source catalogue ingestion

- Team-X uses its public `/series?page=N` catalogue; the live probe confirms that page 2 contains distinct works and that public chapter image URLs can be extracted.
- Azora uses its public `/series-sitemap.xml` rather than the homepage's JavaScript pagination. The live sitemap currently exposes roughly 1,500 series URLs. The worker processes 10 series per bounded job; the number of batches is calculated from the sitemap size.
- Set `ARABIC_INITIAL_CHAPTERS=0` to import work/chapter metadata without pre-downloading chapter images. The reader fetches public Arabic page images on demand, avoiding bulk image storage.
- `ARABIC_CATALOG_MAX_PAGES` is an upper safety bound; Azora's sitemap batch count is derived dynamically and remains capped by the source configuration.
- Newly imported works and chapters remain unpublished. Exact source matches link to an existing work; uncertain fuzzy matches wait in the Owner review panel; rejected matches become separate works on the next ingestion pass.
