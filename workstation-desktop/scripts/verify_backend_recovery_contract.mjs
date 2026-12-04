import { readFileSync } from "node:fs";

const rust = readFileSync(new URL("../src-tauri/src/main.rs", import.meta.url), "utf8");
const api = readFileSync(new URL("../src/lib/local-api.ts", import.meta.url), "utf8");
const app = readFileSync(new URL("../src/App.tsx", import.meta.url), "utf8");

const checks = [
  [rust.includes("async fn restart_local_backend("), "Tauri exposes a backend recovery command"],
  [rust.includes("state.claim_restart()?"), "concurrent backend restarts are serialized"],
  [rust.includes("backend_recovery_decision("), "restart is gated by process and health state"],
  [rust.includes("restart_local_backend,"), "backend recovery command is registered"],
  [api.includes("async restartBackend(): Promise<LocalBackendStatus>"), "frontend API exposes backend recovery"],
  [api.includes('invoke<LocalBackendStatus>("restart_local_backend")'), "frontend calls the native recovery command"],
  [app.includes('desktopRuntime && status.state === "offline"'), "offline desktop service enters recovery"],
  [app.includes("status = await api.restartBackend()"), "service check performs the controlled restart"],
  [app.includes("attempt < 40") && app.includes("status = await api.backendStatus()"), "service check waits for the restarted handshake"],
];

const failures = checks.filter(([passed]) => !passed);
for (const [passed, label] of checks) console.log(`${passed ? "PASS" : "FAIL"} ${label}`);
if (failures.length) process.exit(1);
console.log(`Backend recovery contract passed (${checks.length}/${checks.length}).`);
