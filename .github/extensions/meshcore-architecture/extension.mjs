import http from "node:http";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { CanvasError, createCanvas, joinSession } from "@github/copilot-sdk/extension";
import declaration from "./extension.json" with { type: "json" };

const here = path.dirname(fileURLToPath(import.meta.url));
const instances = new Map();

function sendJson(response, status, value) {
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store"
  });
  response.end(JSON.stringify(value));
}

async function serveAsset(requestPath, response) {
  const assets = new Set(["/index.html", "/styles.css", "/diagram.js"]);
  if (!assets.has(requestPath)) {
    response.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
    response.end("Not found");
    return;
  }

  const fileName = requestPath === "/index.html" ? "index.html" : requestPath.slice(1);
  const content = await readFile(path.join(here, "assets", fileName));
  const contentType = fileName.endsWith(".css")
    ? "text/css; charset=utf-8"
    : fileName.endsWith(".js")
      ? "text/javascript; charset=utf-8"
      : "text/html; charset=utf-8";
  response.writeHead(200, {
    "content-type": contentType,
    "cache-control": "no-store"
  });
  response.end(content);
}

const actionHandlers = {
  set_view: async ({ instanceId, input }) => {
    const instance = instances.get(instanceId);
    if (!instance) {
      throw new CanvasError("INSTANCE_NOT_FOUND", "Open the MeshCore architecture canvas before setting its view.");
    }
    if (!["overview", "runtime", "build"].includes(input.view)) {
      throw new CanvasError("INVALID_VIEW", "View must be overview, runtime, or build.");
    }
    instance.view = input.view;
    return { view: instance.view };
  },
  reset_view: async ({ instanceId }) => {
    const instance = instances.get(instanceId);
    if (!instance) {
      throw new CanvasError("INSTANCE_NOT_FOUND", "Open the MeshCore architecture canvas before resetting its view.");
    }
    instance.view = "overview";
    return { view: "overview" };
  }
};

await joinSession({
  canvases: declaration.canvases.map((canvas) => createCanvas({
    ...canvas,
    actions: canvas.actions?.map((action) => ({
      ...action,
      handler: actionHandlers[action.name]
    })),
    open: async ({ instanceId }) => {
      let instance = instances.get(instanceId);
      if (!instance) {
        const server = http.createServer(async (request, response) => {
          const url = new URL(request.url || "/", "http://127.0.0.1");
          if (url.pathname === "/api/state") {
            sendJson(response, 200, { view: instance.view });
            return;
          }
          if (url.pathname === "/api/view" && request.method === "POST") {
            let body = "";
            for await (const chunk of request) body += chunk;
            if (body.length > 1024) {
              sendJson(response, 413, { error: "Request too large" });
              return;
            }
            try {
              const parsed = JSON.parse(body || "{}");
              if (!["overview", "runtime", "build"].includes(parsed.view)) {
                sendJson(response, 400, { error: "Invalid view" });
                return;
              }
              instance.view = parsed.view;
              sendJson(response, 200, { view: instance.view });
            } catch {
              sendJson(response, 400, { error: "Invalid JSON" });
            }
            return;
          }
          try {
            await serveAsset(url.pathname === "/" ? "/index.html" : url.pathname, response);
          } catch {
            response.writeHead(500, { "content-type": "text/plain; charset=utf-8" });
            response.end("Unable to load canvas asset");
          }
        });
        server.listen(0, "127.0.0.1");
        await new Promise((resolve, reject) => {
          server.once("listening", resolve);
          server.once("error", reject);
        });
        instance = {
          server,
          view: "overview"
        };
        instances.set(instanceId, instance);
      }

      const address = instance.server.address();
      return `http://127.0.0.1:${address.port}/`;
    },
    onClose: async ({ instanceId }) => {
      const instance = instances.get(instanceId);
      if (instance) {
        instance.server.close();
        instances.delete(instanceId);
      }
    }
  }))
});
