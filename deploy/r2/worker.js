// Crease data Worker (plan v3 W-43, deploy 9 Dec 2026). It serves the PRIVATE data files from the R2 bucket to the
// API (api/scripts/fetch_data.py) and takes uploads from deploy/r2/upload_data.py. No data is public.
//
// Bindings (Cloudflare dashboard, Worker > Settings):
//   DATA         R2 bucket binding (the bucket "crease-data")
//   READ_TOKEN   secret: the API's CREASE_DATA_TOKEN (read only)
//   WRITE_TOKEN  secret: the upload token (only on Pranav's PC, user variable CREASE_R2_WRITE_TOKEN)
//
// Bucket layout (content-addressed: a file that did not change is not uploaded again):
//   chunks/<sha256>                 one part of a file, at most 64 MB, checked by R2 with its SHA-256
//   versions/<name>/manifest.json   {"files": [{"path", "size", "sha256", "chunks": [sha256, ...]}]}
//   CURRENT                         the name of the active version (for example "v4")
//
// Read routes (READ_TOKEN or WRITE_TOKEN):
//   GET /data/manifest.json         the manifest of the CURRENT version  (CREASE_DATA_URL = https://<worker>/data/)
//   GET /data/<path>                a file of the CURRENT version, its chunks joined in order
//   GET /v/<name>/manifest.json, GET /v/<name>/<path>   the same for a named version (the 15 Dec frozen version)
// Write routes (WRITE_TOKEN only):
//   HEAD /chunks/<sha256>           200 when the chunk exists, else 404
//   PUT  /chunks/<sha256>           body = the chunk; R2 refuses it when the SHA-256 is wrong
//   PUT  /versions/<name>           body = the manifest; refused when a chunk is missing or the sizes do not add up
//   PUT  /current                   body = a version name that exists
// Nothing is ever deleted by this Worker.

const HEX64 = /^[0-9a-f]{64}$/;
const NAME = /^[A-Za-z0-9._-]{1,64}$/;
const MAX_CHUNK = 64 * 1024 * 1024;

function text(status, body) {
  return new Response(body + "\n", { status, headers: { "content-type": "text/plain; charset=utf-8", "cache-control": "no-store" } });
}

function sameSecret(a, b) {
  if (!a || !b) return false;
  const x = new TextEncoder().encode(a);
  const y = new TextEncoder().encode(b);
  if (x.byteLength !== y.byteLength) return false;
  return crypto.subtle.timingSafeEqual(x, y);
}

function access(request, env) {
  const auth = request.headers.get("authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
  if (sameSecret(token, env.WRITE_TOKEN)) return "write";
  if (sameSecret(token, env.READ_TOKEN)) return "read";
  return null;
}

async function manifestOf(env, name) {
  if (!NAME.test(name)) return null;
  const obj = await env.DATA.get(`versions/${name}/manifest.json`);
  return obj ? await obj.json() : null;
}

async function currentName(env) {
  const obj = await env.DATA.get("CURRENT");
  return obj ? (await obj.text()).trim() : null;
}

async function serve(env, name, path, method) {
  const manifest = await manifestOf(env, name);
  if (!manifest) return text(404, "no such version");
  if (path === "manifest.json") {
    // The API needs path, size and sha256 only; the chunk list stays inside the bucket.
    const files = manifest.files.map((f) => ({ path: f.path, size: f.size, sha256: f.sha256 }));
    return new Response(JSON.stringify({ version: name, files }), {
      headers: { "content-type": "application/json", "cache-control": "no-store" },
    });
  }
  const file = manifest.files.find((f) => f.path === path);
  if (!file) return text(404, "no such file");
  const headers = { "content-type": "application/octet-stream", "content-length": String(file.size), "cache-control": "no-store" };
  if (method === "HEAD") return new Response(null, { headers });
  const { readable, writable } = new FixedLengthStream(file.size);
  (async () => {
    try {
      for (const sha of file.chunks) {
        const part = await env.DATA.get(`chunks/${sha}`);
        if (!part) throw new Error(`missing chunk ${sha}`);
        await part.body.pipeTo(writable, { preventClose: true });
      }
      await writable.close();
    } catch (error) {
      await writable.abort(error);
    }
  })();
  return new Response(readable, { headers });
}

async function putVersion(env, name, request) {
  if (!NAME.test(name)) return text(400, "bad version name");
  if (await env.DATA.head(`versions/${name}/manifest.json`)) return text(409, "this version exists; versions never change");
  let manifest;
  try {
    manifest = await request.json();
  } catch {
    return text(400, "the manifest is not JSON");
  }
  if (!Array.isArray(manifest.files) || manifest.files.length === 0) return text(400, "no files");
  const seen = new Set();
  for (const f of manifest.files) {
    if (typeof f.path !== "string" || !f.path || f.path.startsWith("/") || f.path.includes("\\") || f.path.split("/").includes("..")
        || seen.has(f.path)) return text(400, `bad path: ${f.path}`);
    seen.add(f.path);
    if (!HEX64.test(f.sha256) || !Number.isSafeInteger(f.size) || f.size < 0 || !Array.isArray(f.chunks)) return text(400, `bad entry: ${f.path}`);
    let total = 0;
    for (const sha of f.chunks) {
      if (!HEX64.test(sha)) return text(400, `bad chunk id in ${f.path}`);
      const head = await env.DATA.head(`chunks/${sha}`);
      if (!head) return text(409, `missing chunk ${sha} of ${f.path}`);
      total += head.size;
    }
    if (total !== f.size) return text(409, `the chunks of ${f.path} make ${total} bytes, not ${f.size}`);
  }
  await env.DATA.put(`versions/${name}/manifest.json`, JSON.stringify(manifest), { httpMetadata: { contentType: "application/json" } });
  return text(201, `version ${name}: ${manifest.files.length} files`);
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const parts = url.pathname.split("/").filter(Boolean).map(decodeURIComponent);
    const role = access(request, env);
    if (!role) return text(401, "no access");
    const method = request.method;

    if ((method === "GET" || method === "HEAD") && parts[0] === "data" && parts.length >= 2) {
      const name = await currentName(env);
      if (!name) return text(404, "no current version");
      return serve(env, name, parts.slice(1).join("/"), method);
    }
    if ((method === "GET" || method === "HEAD") && parts[0] === "v" && parts.length >= 3) {
      return serve(env, parts[1], parts.slice(2).join("/"), method);
    }
    if (method === "GET" && parts.length === 1 && parts[0] === "current") {
      return text(200, (await currentName(env)) || "");
    }

    if (role !== "write") return text(403, "read only");

    if (parts[0] === "chunks" && parts.length === 2 && HEX64.test(parts[1])) {
      const key = `chunks/${parts[1]}`;
      if (method === "HEAD") return new Response(null, { status: (await env.DATA.head(key)) ? 200 : 404 });
      if (method === "PUT") {
        const size = Number(request.headers.get("content-length") || "-1");
        if (!(size >= 0 && size <= MAX_CHUNK)) return text(400, "a chunk needs a content-length of at most 64 MB");
        try {
          await env.DATA.put(key, request.body, { sha256: parts[1] });  // R2 checks the SHA-256
        } catch (error) {
          return text(400, `refused: ${error.message}`);
        }
        return text(201, "ok");
      }
    }
    if (method === "PUT" && parts[0] === "versions" && parts.length === 2) return putVersion(env, parts[1], request);
    if (method === "PUT" && parts.length === 1 && parts[0] === "current") {
      const name = (await request.text()).trim();
      if (!(await manifestOf(env, name))) return text(409, "no such version");
      await env.DATA.put("CURRENT", name);
      return text(200, `current = ${name}`);
    }
    return text(404, "no such route");
  },
};
