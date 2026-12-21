#!/usr/bin/env node
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const DIST = process.env.KPULLA6_176_DIST || path.join(ROOT, "frontend/dist");
const BACKEND = process.env.KPULLA6_176_BACKEND_ORIGIN || "http://127.0.0.1:18196";
const PORT = Number(process.env.KPULLA6_176_FRONTEND_PORT || "18197");
const HOST = "127.0.0.1";

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".map": "application/json",
};

function sendFile(res, filePath) {
  const ext = path.extname(filePath);
  res.writeHead(200, { "Content-Type": MIME[ext] || "application/octet-stream" });
  fs.createReadStream(filePath).pipe(res);
}

function proxy(req, res) {
  const target = new URL(req.url, BACKEND);
  const headers = { ...req.headers, host: target.host };
  const upstream = http.request(
    {
      hostname: target.hostname,
      port: target.port,
      path: target.pathname + target.search,
      method: req.method,
      headers,
    },
    (up) => {
      res.writeHead(up.statusCode || 502, up.headers);
      up.pipe(res);
    }
  );
  upstream.on("error", (err) => {
    res.writeHead(502, { "Content-Type": "text/plain" });
    res.end(`proxy error: ${err.message}`);
  });
  req.pipe(upstream);
}

if (!fs.existsSync(path.join(DIST, "index.html"))) {
  console.error(`missing production build: ${DIST}`);
  process.exit(1);
}

const server = http.createServer((req, res) => {
  const url = req.url || "/";
  if (url.startsWith("/api/") || url.startsWith("/accounts/")) {
    proxy(req, res);
    return;
  }
  const clean = decodeURIComponent(url.split("?")[0]);
  const candidate = path.normalize(path.join(DIST, clean === "/" ? "/index.html" : clean));
  if (!candidate.startsWith(DIST)) {
    res.writeHead(400);
    res.end("bad path");
    return;
  }
  if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
    sendFile(res, candidate);
    return;
  }
  sendFile(res, path.join(DIST, "index.html"));
});

server.listen(PORT, HOST, () => {
  console.log(`FRONTEND_LISTEN=http://${HOST}:${PORT}`);
  console.log(`PROXY_API=${BACKEND}`);
});
