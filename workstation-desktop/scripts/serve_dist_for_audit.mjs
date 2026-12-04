import fs from "node:fs";
import http from "node:http";
import path from "node:path";
import process from "node:process";

const argument = (name, fallback) => {
  const index = process.argv.indexOf(`--${name}`);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
};

const root = fs.realpathSync(path.resolve(argument("root", "dist")));
const port = Number.parseInt(argument("port", "1422"), 10);
const apiTarget = argument("api-target", "");
const apiToken = argument("api-token", "");
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("Invalid audit server port.");
if (apiTarget && !/^http:\/\/127\.0\.0\.1:\d+$/.test(apiTarget)) throw new Error("Audit API target must be loopback HTTP.");
if (apiTarget && !apiToken) throw new Error("Audit API token is required when proxying.");

const contentTypes = {
  ".css": "text/css; charset=utf-8",
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".png": "image/png",
  ".svg": "image/svg+xml",
  ".webp": "image/webp",
};

const proxyApiRequest = (request, response, url) => {
  const target = new URL(`${url.pathname}${url.search}`, apiTarget);
  const headers = {
    "content-type": request.headers["content-type"] || "application/json",
    "x-workstation-token": apiToken,
  };
  const upstream = http.request(target, { method: request.method, headers }, (upstreamResponse) => {
    response.writeHead(upstreamResponse.statusCode || 502, {
      "cache-control": "no-store",
      "content-type": upstreamResponse.headers["content-type"] || "application/json; charset=utf-8",
      "x-content-type-options": "nosniff",
    });
    upstreamResponse.pipe(response);
  });
  upstream.on("error", () => response.writeHead(502).end("Audit backend unavailable"));
  request.pipe(upstream);
};

const server = http.createServer((request, response) => {
  try {
    const url = new URL(request.url || "/", "http://127.0.0.1");
    if (apiTarget && url.pathname.startsWith("/api/v1/")) {
      proxyApiRequest(request, response, url);
      return;
    }
    const pathname = decodeURIComponent(url.pathname);
    const relative = pathname === "/" ? "index.html" : pathname.replace(/^\/+/, "");
    const candidate = path.resolve(root, relative);
    if (candidate !== root && !candidate.startsWith(`${root}${path.sep}`)) {
      response.writeHead(403).end("Forbidden");
      return;
    }
    const target = fs.existsSync(candidate) && fs.statSync(candidate).isFile() ? candidate : path.join(root, "index.html");
    const body = fs.readFileSync(target);
    response.writeHead(200, {
      "Cache-Control": "no-store",
      "Content-Length": body.length,
      "Content-Type": contentTypes[path.extname(target).toLowerCase()] || "application/octet-stream",
      "X-Content-Type-Options": "nosniff",
    });
    response.end(body);
  } catch {
    response.writeHead(400).end("Bad request");
  }
});

server.listen(port, "127.0.0.1", () => console.log(`Audit server ready on http://127.0.0.1:${port}`));
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => server.close(() => process.exit(0)));
