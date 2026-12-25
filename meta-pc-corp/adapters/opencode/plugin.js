// _owner: meta-pc-corp | harness: opencode | format: 2
// Native OpenCode V2 (v2.5.1+) thin plugin adapter for meta-pc-corp ("Чердак").
//
// Design guarantees (W4 + v1.4.2 V2 migration):
// 1. OpenCode V2 plugin definition ({ id: "meta-pc-corp", apiVersion: 2, setup(ctx) })
//    with zero external npm dependencies (Node built-ins only).
// 2. Outside any initialized attic: pure-JS marker check returns immediately —
//    zero Python spawns, zero file reads/writes, zero prompt injections.
// 3. Dynamic root re-evaluation on every event (never caches absence of a root).
// 4. Trust gate: never executes code from an unregistered directory carrying
//    fake .attic/ markers; checks the user-profile trust registry first.
// 5. Per-session + per-root isolation: carries observed (model, endpoint) from
//    session context into compaction for the SAME (session, atticRoot), resets
//    on root/model switch, and preserves unknown_model_policy when model is absent.
// 6. Co-installation deduplication (global + local): shared id + in-process
//    event/call dedup ensures each hook invocation is evaluated strictly once.
// 7. Stricter-decision merge (never weakens deny -> ask/allow) and redacted errors.

import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";

const OWNER = "meta-pc-corp";
const PLUGIN_ID = "meta-pc-corp";
const DEFAULT_TIMEOUT_MS = 10000;
const FALLBACK_BRIDGE_PATH = "__META_PC_CORP_BRIDGE_PATH__";
const DEFAULT_RED_POLICY = "__META_PC_CORP_RED_POLICY__";
const DEDUP_STATE_SYM = Symbol.for("meta-pc-corp.opencode.v2.dedup");
const DEDUP_TTL_MS = 1500;

const EFFECT_RANK = {
  allow: 0,
  ask: 1,
  force_ask: 2,
  deny: 3,
};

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

function getDedupStore() {
  if (!globalThis[DEDUP_STATE_SYM]) {
    globalThis[DEDUP_STATE_SYM] = {
      events: new WeakMap(),
      calls: new Map(),
    };
  }
  return globalThis[DEDUP_STATE_SYM];
}

function claimEventOnce(hookName, ev, callId) {
  const store = getDedupStore();
  if (ev && typeof ev === "object") {
    let seenHooks = store.events.get(ev);
    if (!seenHooks) {
      seenHooks = new Set();
      store.events.set(ev, seenHooks);
    }
    if (seenHooks.has(hookName)) {
      return false;
    }
    seenHooks.add(hookName);
  }
  if (callId && typeof callId === "string") {
    const now = Date.now();
    if (store.calls.size > 256) {
      for (const [k, ts] of store.calls.entries()) {
        if (now - ts > DEDUP_TTL_MS) store.calls.delete(k);
      }
    }
    const key = `${hookName}:${callId}`;
    const prev = store.calls.get(key);
    if (prev !== undefined && now - prev <= DEDUP_TTL_MS) {
      return false;
    }
    store.calls.set(key, now);
  }
  return true;
}

function normalizeEffect(raw) {
  const norm = String(raw || "").trim().toLowerCase();
  if (norm === "deny") return "deny";
  if (norm === "ask" || norm === "force_ask") return "ask";
  if (norm === "allow") return "allow";
  return null;
}

function stricterEffect(currentEffect, atticDecision) {
  const cur = normalizeEffect(currentEffect) || "allow";
  const next = normalizeEffect(atticDecision) || "deny";
  return EFFECT_RANK[next] >= EFFECT_RANK[cur] ? next : cur;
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

function normalizeModelValue(raw) {
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    return trimmed || null;
  }
  if (!raw || typeof raw !== "object") return null;
  if (raw.data && typeof raw.data === "object") {
    const unwrapped = normalizeModelValue(raw.data);
    if (unwrapped) return unwrapped;
  }
  let provider = "";
  for (const pk of ["providerID", "providerId", "provider_id", "provider"]) {
    const pv = raw[pk];
    if (typeof pv === "string" && pv.trim()) {
      provider = pv.trim();
      break;
    }
    if (pv && typeof pv === "object") {
      const sub = pv.id || pv.providerID || pv.name;
      if (typeof sub === "string" && sub.trim()) {
        provider = sub.trim();
        break;
      }
    }
  }
  let modelId = "";
  for (const mk of ["modelID", "modelId", "model_id", "id", "name", "model"]) {
    const mv = raw[mk];
    if (typeof mv === "string" && mv.trim()) {
      modelId = mv.trim();
      break;
    }
    if (mk === "model" && mv && typeof mv === "object") {
      const nested = normalizeModelValue(mv);
      if (nested) {
        modelId = nested;
        break;
      }
    }
  }
  if (!modelId) return null;
  if (provider && !modelId.startsWith(`${provider}/`)) {
    return `${provider}/${modelId}`;
  }
  return modelId;
}

function extractModelFromEvent(ev) {
  if (!ev || typeof ev !== "object") return { present: false, value: null };
  const hasExplicitKey =
    Object.prototype.hasOwnProperty.call(ev, "model") ||
    Object.prototype.hasOwnProperty.call(ev, "modelID") ||
    Object.prototype.hasOwnProperty.call(ev, "modelId") ||
    Object.prototype.hasOwnProperty.call(ev, "model_id");

  const direct = normalizeModelValue(ev.model);
  if (direct) return { present: true, value: direct };

  if (ev.providerID || ev.providerId || ev.provider_id || ev.modelID || ev.modelId || ev.model_id) {
    const flat = normalizeModelValue({
      providerID: ev.providerID || ev.providerId || ev.provider_id,
      modelID: ev.modelID || ev.modelId || ev.model_id || ev.model_name || ev.modelName,
    });
    if (flat) return { present: true, value: flat };
  }

  for (const nestedKey of ["session", "message", "request", "context", "meta"]) {
    const container = ev[nestedKey];
    if (container && typeof container === "object") {
      const m = normalizeModelValue(container.model) || normalizeModelValue(container);
      if (m) return { present: true, value: m };
    }
  }

  return { present: hasExplicitKey, value: null };
}

function extractEndpointFromObject(obj) {
  if (!obj || typeof obj !== "object") return null;
  const target = obj.data && typeof obj.data === "object" ? obj.data : obj;
  for (const k of ["endpoint", "baseURL", "base_url", "providerEndpoint", "url"]) {
    if (typeof target[k] === "string" && target[k].trim()) {
      return target[k].trim();
    }
  }
  if (target.settings && typeof target.settings === "object") {
    for (const k of ["baseURL", "base_url", "endpoint", "url"]) {
      if (typeof target.settings[k] === "string" && target.settings[k].trim()) {
        return target.settings[k].trim();
      }
    }
  }
  if (target.provider && typeof target.provider === "object") {
    for (const k of ["baseURL", "base_url", "endpoint", "url"]) {
      if (typeof target.provider[k] === "string" && target.provider[k].trim()) {
        return target.provider[k].trim();
      }
    }
  }
  if (target.model && typeof target.model === "object") {
    const fromModel = extractEndpointFromObject(target.model);
    if (fromModel) return fromModel;
  }
  return null;
}

function pushTextEntry(arr, text) {
  if (!Array.isArray(arr) || !text) return;
  const msg = String(text);
  const usesTextParts = arr.some((item) => item && typeof item === "object" && item.type === "text");
  if (usesTextParts) {
    arr.push({ type: "text", text: msg });
  } else {
    arr.push(msg);
  }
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

export const MetaPcCorpPlugin = {
  id: PLUGIN_ID,
  apiVersion: 2,

  async setup(ctx = {}) {
    // Per-session root + model tracker strictly scoped to (sessionID, atticRoot).
    // Absence of an attic is NEVER cached (W4 #2); switching roots clears prior state.
    const sessionLastRoot = new Map();
    const sessionIdentity = new Map();
    const disposers = [];

    function sessionKey(ev) {
      return String(
        (ev && (ev.sessionID || ev.sessionId || ev.session_id || (ev.session && ev.session.id))) ||
          "default",
      );
    }

    function callKey(ev) {
      const sKey = sessionKey(ev);
      const cid = ev && (ev.callID || ev.callId || ev.call_id || ev.requestID || ev.id);
      return cid ? `${sKey}:${String(cid)}` : null;
    }

    async function fetchSessionMeta(ev) {
      const sid = ev && (ev.sessionID || ev.sessionId || ev.session_id);
      if (!sid || !ctx || !ctx.session || typeof ctx.session.get !== "function") {
        return null;
      }
      try {
        return await ctx.session.get({ sessionID: sid });
      } catch {
        return null;
      }
    }

    async function resolveCwd(ev) {
      const direct =
        (ev &&
          (ev.cwd ||
            ev.workingDirectory ||
            ev.directory ||
            (ev.location && ev.location.directory))) ||
        null;
      if (direct && typeof direct === "string") return direct;
      const meta = await fetchSessionMeta(ev);
      if (meta && meta.location && typeof meta.location.directory === "string" && meta.location.directory) {
        return meta.location.directory;
      }
      const fromCtx =
        (ctx &&
          ((ctx.location && ctx.location.directory) ||
            (ctx.location && ctx.location.project && ctx.location.project.directory) ||
            ctx.directory ||
            ctx.worktree)) ||
        null;
      return fromCtx || process.cwd();
    }

    function syncSessionRoot(sKey, rootKey) {
      const prev = sessionIdentity.get(sKey);
      if (prev && prev.rootKey !== rootKey) {
        sessionIdentity.delete(sKey);
      }
    }

    async function resolveIdentity(ev, sKey, rootKey, { allowClientDefault = false } = {}) {
      syncSessionRoot(sKey, rootKey);
      const extracted = extractModelFromEvent(ev);
      let model = extracted.value;
      let endpoint = extractEndpointFromObject(ev);

      if (model) {
        const prev = sessionIdentity.get(sKey);
        const keptEndpoint =
          endpoint || (prev && prev.rootKey === rootKey && prev.model === model ? prev.endpoint : null);
        sessionIdentity.set(sKey, { rootKey, model, endpoint: keptEndpoint });
        return { model, endpoint: keptEndpoint };
      }

      if (extracted.present) {
        // Explicit empty/null model clears cached model so unknown_model_policy applies honestly.
        sessionIdentity.delete(sKey);
        return { model: null, endpoint };
      }

      const cached = sessionIdentity.get(sKey);
      if (cached && cached.rootKey === rootKey && cached.model) {
        return { model: cached.model, endpoint: endpoint || cached.endpoint || null };
      }

      const meta = await fetchSessionMeta(ev);
      if (meta) {
        const metaModel = normalizeModelValue(meta.model);
        const metaEp = extractEndpointFromObject(meta);
        if (metaModel) {
          sessionIdentity.set(sKey, { rootKey, model: metaModel, endpoint: endpoint || metaEp });
          return { model: metaModel, endpoint: endpoint || metaEp };
        }
      }

      if (allowClientDefault && ctx && ctx.model && typeof ctx.model.default === "function") {
        try {
          const def = await ctx.model.default();
          const defModel = normalizeModelValue(def);
          const defEp = extractEndpointFromObject(def);
          if (defModel) {
            return { model: defModel, endpoint: endpoint || defEp };
          }
        } catch {
          // Leave model null so unknown_model_policy applies fail-closed.
        }
      }

      return { model: null, endpoint };
    }

    async function register(target, eventName, handler) {
      if (!target || typeof target.hook !== "function") return;
      const reg = await target.hook(eventName, handler);
      if (reg && typeof reg.dispose === "function") {
        disposers.push(reg);
      }
    }

    // 1. Permission evaluation hook (OpenCode V2 native permission gate)
    await register(ctx.permission, "evaluate", async (ev) => {
      if (!claimEventOnce("permission.evaluate", ev, callKey(ev))) return;
      const action = String((ev && (ev.action || ev.permission || ev.tool)) || "").trim();
      if (isOperatorDialogTool(action)) {
        return;
      }
      const cwd = await resolveCwd(ev);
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
      const sKey = sessionKey(ev);
      const rootKey = canonicalKey(atticRoot);
      const { model, endpoint } = await resolveIdentity(ev, sKey, rootKey, {
        allowClientDefault: true,
      });
      const call = invokeBridge(atticRoot, "permission-evaluate", cwd, {
        cwd,
        session_id: sKey,
        model,
        endpoint,
        action,
        tool_name: action,
        resources: Array.isArray(ev && ev.resources) ? ev.resources : [],
        tool_input: (ev && (ev.input || ev.args)) || {},
        client_decision: ev && ev.effect,
      });
      if (!call.ok) {
        if (mode === "required" && ev && typeof ev === "object") {
          ev.effect = stricterEffect(ev.effect, "deny");
        }
        return;
      }
      if (ev && typeof ev === "object") {
        const atticEffect = (call.data && (call.data.effect || call.data.decision)) || "allow";
        ev.effect = stricterEffect(ev.effect, atticEffect);
      }
    });

    // 2. Session context hook (injects Orient digest + avatar reminder + no-bypass footer)
    await register(ctx.session, "context", async (ev, legacyOut) => {
      if (!claimEventOnce("session.context", ev, callKey(ev))) return;
      const cwd = await resolveCwd(ev);
      const sKey = sessionKey(ev);
      const atticRoot = findAtticRoot(cwd);
      const prevRoot = sessionLastRoot.get(sKey) || null;
      const systemArr =
        (ev && Array.isArray(ev.system) && ev.system) ||
        (legacyOut && Array.isArray(legacyOut.system) && legacyOut.system) ||
        null;

      if (!atticRoot) {
        if (prevRoot) {
          sessionLastRoot.delete(sKey);
          sessionIdentity.delete(sKey);
          pushTextEntry(
            systemArr,
            "[meta-pc-corp] Left attic directory; attic context injection stopped. " +
              "Start a new chat if you need full conversation history isolation.",
          );
        }
        return;
      }

      if (!isTrustedAttic(atticRoot) || isInitialInitInProgress(atticRoot)) {
        return;
      }

      const rootKey = canonicalKey(atticRoot);
      syncSessionRoot(sKey, rootKey);
      sessionLastRoot.set(sKey, rootKey);
      const { model, endpoint } = await resolveIdentity(ev, sKey, rootKey, {
        allowClientDefault: false,
      });
      const call = invokeBridge(atticRoot, "session-context", cwd, {
        cwd,
        session_id: sKey,
        model,
        endpoint,
      });
      if (call.ok && call.data && call.data.additionalContext && systemArr) {
        if (prevRoot && prevRoot !== rootKey) {
          pushTextEntry(
            systemArr,
            "[meta-pc-corp] Switched to a different attic workspace; prior session messages may " +
              "still reflect the previous directory — start a fresh chat for strict context separation.",
          );
        }
        pushTextEntry(systemArr, String(call.data.additionalContext));
      }
    });

    // 3. Session compaction hook (forwards active session model/endpoint for access-gated avatar reminder)
    await register(ctx.session, "compaction", async (ev, legacyOut) => {
      if (!claimEventOnce("session.compaction", ev, callKey(ev))) return;
      const cwd = await resolveCwd(ev);
      const atticRoot = findAtticRoot(cwd);
      if (!atticRoot || !isTrustedAttic(atticRoot) || isInitialInitInProgress(atticRoot)) {
        return;
      }
      if (readHooksMode(atticRoot) === "disabled") {
        return;
      }
      const sKey = sessionKey(ev);
      const rootKey = canonicalKey(atticRoot);
      const { model, endpoint } = await resolveIdentity(ev, sKey, rootKey, {
        allowClientDefault: false,
      });
      const call = invokeBridge(atticRoot, "pre-compact", cwd, {
        cwd,
        session_id: sKey,
        model,
        endpoint,
      });
      if (call.ok && call.data && call.data.additionalContext) {
        const targetArr =
          (ev && Array.isArray(ev.context) && ev.context) ||
          (legacyOut && Array.isArray(legacyOut.context) && legacyOut.context) ||
          (ev && Array.isArray(ev.system) && ev.system) ||
          null;
        pushTextEntry(targetArr, String(call.data.additionalContext));
      }
    });

    // 4. Tool execution before hook (defense-in-depth alongside permission.evaluate)
    await register(ctx.tool, "execute.before", async (ev, legacyOut) => {
      if (!claimEventOnce("tool.execute.before", ev, callKey(ev))) return;
      const toolName = String((ev && (ev.tool || ev.tool_name || ev.name)) || "").trim();
      if (isOperatorDialogTool(toolName)) {
        return;
      }
      const cwd = await resolveCwd(ev);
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
      const sKey = sessionKey(ev);
      const rootKey = canonicalKey(atticRoot);
      const { model, endpoint } = await resolveIdentity(ev, sKey, rootKey, {
        allowClientDefault: false,
      });
      const call = invokeBridge(atticRoot, "pre-tool-use", cwd, {
        cwd,
        session_id: sKey,
        model,
        endpoint,
        tool_name: toolName,
        tool_input:
          (legacyOut && legacyOut.args) ||
          (ev && (ev.input || ev.args || ev.tool_input)) ||
          {},
        client_decision: ev && (ev.clientDecision || ev.effect),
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
    });

    // 5. Tool execution after hook (per-session + per-root Circuit Breaker tracking)
    await register(ctx.tool, "execute.after", async (ev) => {
      if (!claimEventOnce("tool.execute.after", ev, callKey(ev))) return;
      const cwd = await resolveCwd(ev);
      const atticRoot = findAtticRoot(cwd);
      if (!atticRoot || !isTrustedAttic(atticRoot) || isInitialInitInProgress(atticRoot)) {
        return;
      }
      const hasErr = Boolean(
        ev &&
          (ev.error ||
            ev.isError ||
            ev.is_error ||
            (ev.output && (ev.output.isError || ev.output.error))),
      );
      if (!hasErr) {
        return;
      }
      invokeBridge(atticRoot, "post-tool-use", cwd, {
        cwd,
        session_id: sessionKey(ev),
        tool_name: (ev && (ev.tool || ev.tool_name || ev.name)) || "",
        is_error: true,
      });
    });

    return async () => {
      for (const reg of disposers) {
        try {
          await reg.dispose();
        } catch {
          // Ignore individual dispose errors on shutdown
        }
      }
    };
  },
};

export default MetaPcCorpPlugin;
