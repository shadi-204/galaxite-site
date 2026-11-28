import { AwsClient } from "npm:aws4fetch@1.0.20";

const MAX_TRANSLATED_PAGE_BYTES = 24 * 1024 * 1024;

function requiredEnv(name: string): string {
  const value = Deno.env.get(name)?.trim() || "";
  if (!value) throw new Error("r2_not_configured");
  return value;
}

function r2Config() {
  const accountId = requiredEnv("GALAXITE_R2_ACCOUNT_ID");
  const bucket = requiredEnv("GALAXITE_R2_BUCKET");
  if (!/^[a-z0-9][a-z0-9-]{1,61}[a-z0-9]$/.test(bucket)) {
    throw new Error("r2_bucket_invalid");
  }
  return {
    bucket,
    endpoint: `https://${accountId}.r2.cloudflarestorage.com`,
    client: new AwsClient({
      accessKeyId: requiredEnv("GALAXITE_R2_ACCESS_KEY_ID"),
      secretAccessKey: requiredEnv("GALAXITE_R2_SECRET_ACCESS_KEY"),
      service: "s3",
      region: "auto",
    }),
  };
}

function objectUrl(endpoint: string, bucket: string, key: string): string {
  if (
    !key || key.length > 1024 || key.startsWith("/") ||
    key.includes("\\") ||
    key.split("/").some((part) =>
      !part || part === "." || part === ".." ||
      Array.from(part).some((char) => {
        const code = char.charCodeAt(0);
        return code < 32 || code === 127;
      })
    )
  ) throw new Error("r2_object_key_invalid");
  const encodedKey = key.split("/").map(encodeURIComponent).join("/");
  return `${endpoint}/${encodeURIComponent(bucket)}/${encodedKey}`;
}

function asArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  return bytes.buffer.slice(
    bytes.byteOffset,
    bytes.byteOffset + bytes.byteLength,
  ) as ArrayBuffer;
}

async function readBounded(response: Response): Promise<Uint8Array> {
  const rawLength = response.headers.get("content-length");
  if (rawLength) {
    const length = Number(rawLength);
    if (!Number.isSafeInteger(length) || length < 1 || length > MAX_TRANSLATED_PAGE_BYTES) {
      throw new Error("r2_object_size_invalid");
    }
  }
  if (!response.body) throw new Error("r2_object_body_missing");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_TRANSLATED_PAGE_BYTES) {
        await reader.cancel();
        throw new Error("r2_object_size_invalid");
      }
      chunks.push(value);
    }
  } finally {
    reader.releaseLock();
  }
  if (!total) throw new Error("r2_object_empty");
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    result.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return result;
}

export function assertR2Configured(): void {
  r2Config();
}

export async function readTranslatedPageFromR2(key: string): Promise<Uint8Array | null> {
  const config = r2Config();
  const response = await config.client.fetch(
    objectUrl(config.endpoint, config.bucket, key),
    { method: "GET", redirect: "manual", headers: { "Accept": "image/webp" } },
  );
  if (response.status === 404) return null;
  if (!response.ok || response.redirected) throw new Error("r2_read_failed");
  const contentType = (response.headers.get("content-type") || "")
    .split(";", 1)[0].trim().toLowerCase();
  if (contentType !== "image/webp") throw new Error("r2_content_type_invalid");
  return await readBounded(response);
}

export async function writeTranslatedPageToR2(
  key: string,
  bytes: Uint8Array,
  sha256: string,
): Promise<void> {
  if (!(bytes instanceof Uint8Array) || bytes.length < 1 || bytes.length > MAX_TRANSLATED_PAGE_BYTES) {
    throw new Error("r2_upload_size_invalid");
  }
  if (!/^[0-9a-f]{64}$/.test(sha256)) throw new Error("r2_checksum_invalid");
  const config = r2Config();
  const response = await config.client.fetch(
    objectUrl(config.endpoint, config.bucket, key),
    {
      method: "PUT",
      redirect: "manual",
      headers: {
        "Content-Type": "image/webp",
        "Content-Length": String(bytes.byteLength),
        "Cache-Control": "private, max-age=3600",
        "x-amz-meta-sha256": sha256,
      },
      body: asArrayBuffer(bytes),
    },
  );
  if (!response.ok || response.redirected) throw new Error("r2_upload_failed");
}

export async function deleteTranslatedPageFromR2(key: string): Promise<void> {
  const config = r2Config();
  const response = await config.client.fetch(
    objectUrl(config.endpoint, config.bucket, key),
    { method: "DELETE", redirect: "manual" },
  );
  if (!response.ok && response.status !== 404) throw new Error("r2_delete_failed");
}
