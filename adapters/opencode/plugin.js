// _owner: meta-pc-corp | harness: opencode | format: 1
// Native OpenCode (v2.5.1+) thin plugin adapter for meta-pc-corp ("Чердак").
//
// Design guarantees (W4):
// 1. Outside any initialized attic: pure-JS marker check returns immediately —
//    zero Python spawns, zero file reads/writes, zero prompt injections.
// 2. Dynamic root re-evaluation on every event (never caches absence of a root).
// 3. Trust gate: never executes code from an unregistered directory carrying
//    fake .attic/ markers; checks the user-profile trust registry first.
// 4. Per-session + per-root isolation; stops old attic hints when switching dirs.
// 5. Stricter-decision merge and redacted errors (never logs raw args/stderr/tokens).

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";

const OWNER = "meta-pc-corp";
const DEFAULT_TIMEOUT_MS = 10000;
const FALLBACK_BRIDGE_PATH = "__META_PC_CORP_BRIDGE_PATH__";
const DEFAULT_RED_POLICY = "__META_PC_CORP_RED_POLICY__";

// Built-in operator dialog tools remain reachable even when policy denies
// actions or required-mode Python verification fails (prevents self-lockout).
const OPERATOR_DIALOG_TOOLS = new Set([
  "question",
  "ask_question",
  "ask_user",
  "askuserquestion",
  "request_user_input",
  "prompt_user",
  "notify_user",
]);

function isOperatorDialogTool(name) {
  if (!name || typeof name !== "string") return false;
  return OPERATOR_DIALOG_TOOLS.has(name.trim().toLowerCase());
}

function isInitialInitInProgress(atticRoot) {
  try {
    const statePath = path.join(atticRoot, ".attic", "runtime", "init-state.json");
    if (!fs.existsSync(statePath)) return false;
    const raw = JSON.parse(fs.readFileSync(statePath, "utf8"));
    return Boolean(raw && typeof raw === "object" && raw.state_before === "NONE" && raw.stage !== "completed");
  } catch {
    return false;
  }
}

function canonicalKey(dirPath) {
  const resolved = path.resolve(dirPath).replace(/\\/g, "/");
  return process.platform === "win32" ? resolved.toLowerCase() : resolved;
}

function findAtticRoot(startDir) {
  if (!startDir || typeof startDir !== "string") return null;
  let cur;
  try {
    cur = path.resolve(startDir);
  } catch {
    return null;
  }
  while (true) {
    const atticJson = path.join(cur, ".attic", "attic.json");
    const boundaries = path.join(cur, "policies", "boundaries.md");
    if (fs.existsSync(atticJson) && fs.existsSync(boundaries)) {
      return cur;
    }
    const parent = path.dirname(cur);
    if (parent === cur) return null;
    cur = parent;
  }
}

function trustRegistryPath() {
  const override = (process.env.META_PC_CORP_TRUST_REGISTRY || "").trim();
  if (override) return path.resolve(override);
  const xdg = (process.env.XDG_CONFIG_HOME || "").trim();
  const base = xdg ? path.resolve(xdg) : path.join(os.homedir(), ".config");
  return path.join(base, OWNER, "trusted-attics.json");
}

function isTrustedAttic(atticRoot) {
  try {
    const regPath = trustRegistryPath();
    if (!fs.existsSync(regPath)) return false;
    const raw = JSON.parse(fs.readFileSync(regPath, "utf8"));
    if (!raw || typeof raw !== "object" || !raw.attics || typeof raw.attics !== "object") {
      return false;
    }
    const key = canonicalKey(atticRoot);
    return Object.prototype.hasOwnProperty.call(raw.attics, key);
  } catch {
    return false;
  }
}

function readHooksMode(atticRoot) {
  try {
    const raw = JSON.parse(
      fs.readFileSync(path.join(atticRoot, ".attic", "attic.json"), "utf8"),
    );
    const mode = String(raw.hooks_mode || "optional").trim().toLowerCase();
    return mode === "required" || mode === "disabled" ? mode : "optional";
  } catch {
    return "optional";
  }
}

function resolveBridgeScript(atticRoot) {
  const localBridge = path.join(atticRoot, ".attic", "adapters", "opencode", "bridge.py");
  if (fs.existsSync(localBridge)) {
    return { script: localBridge, trustedLocal: true };
  }
  if (
    FALLBACK_BRIDGE_PATH &&
    !FALLBACK_BRIDGE_PATH.startsWith("__") &&
    fs.existsSync(FALLBACK_BRIDGE_PATH)
  ) {
    return { script: FALLBACK_BRIDGE_PATH, trustedLocal: false };
  }
  return null;
}

function resolvePythonBin() {
  const custom = (process.env.META_PC_CORP_PYTHON || "").trim();
  if (custom) return custom;
  return process.platform === "win32" ? "python" : "python3";
}

function invokeBridge(atticRoot, event, cwd, payload) {
  const resolved = resolveBridgeScript(atticRoot);
  if (!resolved) {
    return { ok: false, category: "bridge_missing" };
  }
  const redPolicy =
    DEFAULT_RED_POLICY && !DEFAULT_RED_POLICY.startsWith("__")
      ? DEFAULT_RED_POLICY
      : "ask";
  const args = [
    "-B",
    resolved.script,
    "--event",
    event,
    "--cwd",
    cwd,
    "--red-policy",
    redPolicy,
  ];
  if (resolved.trustedLocal) {
    args.push("--trusted-local");
  }
  const timeoutMs = Number(process.env.META_PC_CORP_HOOK_TIMEOUT_MS || DEFAULT_TIMEOUT_MS);
  const res = spawnSync(resolvePythonBin(), args, {
    input: JSON.stringify(payload || {}),
    encoding: "utf8",
    timeout: Number.isFinite(timeoutMs) && timeoutMs > 0 ? timeoutMs : DEFAULT_TIMEOUT_MS,
    windowsHide: true,
  });
  if (res.error) {
    const timedOut = res.error.code === "ETIMEDOUT";
    return { ok: false, category: timedOut ? "bridge_timeout" : "python_unavailable" };
  }
  if (res.status !== 0) {
    return { ok: false, category: "bridge_nonzero_exit" };
  }
  try {
    const parsed = JSON.parse((res.stdout || "{}").trim() || "{}");
    if (!parsed || typeof parsed !== "object") {
      return { ok: false, category: "bridge_malformed_json" };
    }
    return { ok: true, data: parsed };
  } catch {
    return { ok: false, category: "bridge_malformed_json" };
  }
}

export const MetaPcCorpPlugin = async (ctx = {}) => {
  // Per-session root tracker ONLY for honest directory-switch transitions.
  // Absence of an attic is NEVER cached (W4 #2).
  const sessionLastRoot = new Map();

  function resolveCwd(input) {
    return (
      (input && (input.cwd || input.workingDirectory || input.directory)) ||
      (ctx && (ctx.directory || ctx.worktree)) ||
      process.cwd()
    );
  }

  function sessionKey(input) {
    return String((input && (input.sessionID || input.sessionId || input.session_id)) || "default");
  }

  return {
    "experimental.chat.system.transform": async (input, output) => {
      const cwd = resolveCwd(input);
      const sKey = sessionKey(input);
      const atticRoot = findAtticRoot(cwd);
      const prevRoot = sessionLastRoot.get(sKey) || null;

      if (!atticRoot) {
        if (prevRoot) {
          sessionLastRoot.delete(sKey);
          if (output && Array.isArray(output.system)) {
            output.system.push(
              "[meta-pc-corp] Left attic directory; attic context injection stopped. " +
                "Start a new chat if you need full conversation history isolation.",
            );
          }
        }
        return;
      }

      if (!isTrustedAttic(atticRoot) || isInitialInitInProgress(atticRoot)) {
        return;
      }

      sessionLastRoot.set(sKey, canonicalKey(atticRoot));
      const call = invokeBridge(atticRoot, "session-context", cwd, {
        cwd,
        session_id: sKey,
        model: input && input.model,
        endpoint: input && input.endpoint,
      });
      if (call.ok && call.data && call.data.additionalContext && output && Array.isArray(output.system)) {
        if (prevRoot && prevRoot !== canonicalKey(atticRoot)) {
          output.system.push(
            "[meta-pc-corp] Switched to a different attic workspace; prior session messages may " +
              "still reflect the previous directory — start a fresh chat for strict context separation.",
          );
        }
        output.system.push(String(call.data.additionalContext));
      }
    },

    "tool.execute.before": async (input, output) => {
      const toolName = (input && (input.tool || input.tool_name || input.name)) || "";
      // Operator dialog tools NEVER block even in required mode or on access refusal.
      if (isOperatorDialogTool(toolName)) {
        return;
      }
      const cwd = resolveCwd(input);
      const atticRoot = findAtticRoot(cwd);
      if (!atticRoot) {
        return;
      }
      if (!isTrustedAttic(atticRoot) || isInitialInitInProgress(atticRoot)) {
        return;
      }
      const mode = readHooksMode(atticRoot);
      if (mode === "disabled") {
        return;
      }
      const sKey = sessionKey(input);
      const call = invokeBridge(atticRoot, "pre-tool-use", cwd, {
        cwd,
        session_id: sKey,
        model: input && input.model,
        endpoint: input && input.endpoint,
        tool_name: toolName,
        tool_input: (output && output.args) || (input && (input.args || input.tool_input)) || {},
        client_decision: input && input.clientDecision,
      });
      if (!call.ok) {
        if (mode === "required") {
          throw new Error(
            `[meta-pc-corp] Required attic verification failed (${call.category}); action blocked fail-closed. ` +
              "Ask the operator (dialog tools remain available); do not bypass via other tools or models.",
          );
        }
        return;
      }
      const decision = String((call.data && call.data.decision) || "allow").toLowerCase();
      if (decision === "deny") {
        const category = String((call.data && call.data.category) || "policy");
        const reason = String((call.data && call.data.reason) || "Action denied by attic policy.");
        throw new Error(`[meta-pc-corp] ${reason} (category=${category})`);
      }
    },

    "tool.execute.after": async (input) => {
      const cwd = resolveCwd(input);
      const atticRoot = findAtticRoot(cwd);
      if (!atticRoot || !isTrustedAttic(atticRoot)) {
        return;
      }
      if (!input || (!input.error && !input.isError && !input.is_error)) {
        return;
      }
      invokeBridge(atticRoot, "post-tool-use", cwd, {
        cwd,
        session_id: sessionKey(input),
        tool_name: (input && (input.tool || input.tool_name || input.name)) || "",
        is_error: true,
      });
    },

    "experimental.session.compacting": async (input, output) => {
      const cwd = resolveCwd(input);
      const atticRoot = findAtticRoot(cwd);
      if (!atticRoot || !isTrustedAttic(atticRoot)) {
        return;
      }
      const call = invokeBridge(atticRoot, "pre-compact", cwd, {
        cwd,
        session_id: sessionKey(input),
      });
      if (call.ok && call.data && call.data.additionalContext && output && Array.isArray(output.context)) {
        output.context.push(String(call.data.additionalContext));
      }
    },
  };
};

export default MetaPcCorpPlugin;
