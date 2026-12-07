// The verify rig drives the real backend and the real app.db, so a click that writes is a real write
// (a rig run once snoozed a real ask). Only the user's own dev server (:5173) writes through this proxy;
// any other Vite, the rig's :5199 included, gets a 409 unless it fronts a scratch backend. Rules: verify skill.
export const DEV_PORT = "5173";
const READS = new Set(["GET", "HEAD", "OPTIONS"]);

export function refusesWrite({ method, host, backendPort, rigWrites }) {
  if (READS.has((method || "GET").toUpperCase())) return false;
  if ((host || "").split(":")[1] === DEV_PORT) return false;
  return !(rigWrites && backendPort !== "8788");
}

export function rigGuard({ backendPort, rigWrites }) {
  return {
    name: "rig-guard",
    apply: "serve",
    configureServer(server) {
      server.middlewares.use("/api", (req, res, next) => {
        if (!refusesWrite({ method: req.method, host: req.headers.host, backendPort, rigWrites })) return next();
        res.statusCode = 409;
        res.setHeader("content-type", "application/json");
        res.setHeader("x-kestrel-rig", "read-only");
        res.end(JSON.stringify({ detail: `rig is read-only: ${req.method} ${req.originalUrl} would write ` +
          "real data. Stub it with page.route, or front a scratch backend (verify skill)." }));
      });
    },
  };
}
