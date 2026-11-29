/**
 * Provider-agnostic LLM entry.
 *
 * LLM_PROVIDER=openrouter (default) streams via @openrouter/sdk.
 * LLM_PROVIDER=grok calls https://api.x.ai/v1/chat/completions.
 *
 * stdin: one JSON request. stdout: one JSON result. Never prints API keys.
 * smoke: `node client.mjs smoke`
 */
import { readFileSync, existsSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { OpenRouter } from "@openrouter/sdk";

const OPENROUTER_MODEL = "baidu/ernie-5.5-flash-preview:free";
const GROK_MODEL = "grok-4";
const GROK_FALLBACK_MODEL = "grok-3";
const SMOKE_PROMPT = "How many r's are in the word 'strawberry'?";
const XAI_URL = "https://api.x.ai/v1/chat/completions";

const HERE = dirname(fileURLToPath(import.meta.url));

function loadEnvFile(file) {
  if (!existsSync(file)) return;
  const text = readFileSync(file, "utf8");
  for (const raw of text.split("\n")) {
    const line = raw.trim();
    if (!line || line.startsWith("#") || !line.includes("=")) continue;
    const eq = line.indexOf("=");
    const key = line.slice(0, eq).trim();
    if (!key || Object.prototype.hasOwnProperty.call(process.env, key) && process.env[key]) {
      continue;
    }
    let val = line.slice(eq + 1).trim();
    if (val.length >= 2 && (val[0] === val[val.length - 1]) && (val[0] === '"' || val[0] === "'")) {
      val = val.slice(1, -1);
    }
    process.env[key] = val;
  }
}

loadEnvFile(resolve(HERE, "..", ".env"));

function redact(value) {
  let out = String(value ?? "");
  for (const name of ["OPENROUTER_API_KEY", "GROK_API_KEY", "XAI_API_KEY"]) {
    const secret = process.env[name];
    if (secret && secret.length > 8) out = out.split(secret).join("[REDACTED]");
  }
  out = out.replace(/sk-or-v1-[A-Za-z0-9]+/gi, "[REDACTED]");
  out = out.replace(/grok_[A-Za-z0-9_]+/gi, "[REDACTED]");
  out = out.replace(/Bearer\s+\S+/gi, "Bearer [REDACTED]");
  return out;
}

function activeProvider() {
  const provider = String(process.env.LLM_PROVIDER || "openrouter").trim().toLowerCase();
  if (provider === "grok" || provider === "xai" || provider === "x.ai") return "grok";
  return "openrouter";
}

function errorStatus(err) {
  const n = err?.statusCode ?? err?.status ?? err?.response?.status;
  return Number.isFinite(n) ? n : null;
}

function errorMessage(err) {
  const parts = [];
  if (typeof err?.error?.message === "string") parts.push(err.error.message);
  else if (typeof err?.message === "string") parts.push(err.message);
  if (typeof err?.body === "string" && err.body) parts.push(err.body);
  const text = parts.length ? parts.join(" | ") : String(err);
  return redact(text).slice(0, 600);
}

function deltaText(delta) {
  const content = delta?.content;
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content.map((part) => {
      if (typeof part === "string") return part;
      return part?.text || "";
    }).join("");
  }
  return "";
}

function messageText(message) {
  if (!message) return "";
  return deltaText(message);
}

function reasoningFromUsage(usage) {
  if (!usage) return { present: false, tokens: null };
  const details = usage.completionTokensDetails || usage.completion_tokens_details || null;
  const raw = details?.reasoningTokens ?? details?.reasoning_tokens;
  if (typeof raw === "number") return { present: true, tokens: raw };
  return { present: true, tokens: null };
}

function emit(result) {
  const safe = {
    content: result.content || "",
    provider: result.provider || activeProvider(),
    model: result.model || null,
    reasoning_tokens: typeof result.reasoning_tokens === "number" ? result.reasoning_tokens : null,
    status: Number.isFinite(result.status) ? result.status : null,
    error: result.error ? redact(result.error) : null,
    streamed: Boolean(result.streamed),
  };
  process.stdout.write(JSON.stringify(safe));
}

function responseFormat(fmt) {
  if (!fmt || typeof fmt !== "object") return undefined;
  if (fmt.type === "json_object") return { type: "json_object" };
  return undefined;
}

async function streamOpenRouter({ messages, model, maxTokens, temperature, timeoutMs, format, reasoningEffort }) {
  const apiKey = process.env.OPENROUTER_API_KEY;
  if (!apiKey) {
    return {
      content: "",
      provider: "openrouter",
      model,
      reasoning_tokens: null,
      status: null,
      error: "OPENROUTER_API_KEY is not set",
      streamed: false,
    };
  }

  const openrouter = new OpenRouter({ apiKey });
  const chatRequest = {
    model: model || process.env.OPENROUTER_MODEL || OPENROUTER_MODEL,
    messages,
    stream: true,
    streamOptions: { includeUsage: true },
    maxTokens,
    temperature,
  };
  const fmt = responseFormat(format);
  if (fmt) chatRequest.responseFormat = fmt;
  if (typeof reasoningEffort === "string" && reasoningEffort) {
    chatRequest.reasoning = { effort: reasoningEffort };
  }

  const stream = await openrouter.chat.send(chatRequest, {
    timeoutMs,
    retries: { strategy: "none" },
  });

  if (!stream || typeof stream[Symbol.asyncIterator] !== "function") {
    return {
      content: "",
      provider: "openrouter",
      model: chatRequest.model,
      reasoning_tokens: null,
      status: null,
      error: "OpenRouter SDK did not return a stream",
      streamed: false,
    };
  }

  let content = "";
  let reasoningTokens = null;
  let sawUsage = false;
  let seenModel = chatRequest.model;
  for await (const chunk of stream) {
    const data = chunk?.choices ? chunk : chunk?.data;
    if (data?.error?.message) {
      const err = new Error(data.error.message);
      err.statusCode = data.error.code;
      throw err;
    }
    if (data?.model) seenModel = data.model;
    const piece = deltaText(data?.choices?.[0]?.delta);
    if (piece) content += piece;
    const usage = reasoningFromUsage(data?.usage);
    if (usage.present) {
      sawUsage = true;
      reasoningTokens = usage.tokens;
    }
  }

  return {
    content,
    provider: "openrouter",
    model: seenModel,
    reasoning_tokens: sawUsage ? reasoningTokens : null,
    status: 200,
    error: content
      ? null
      : (sawUsage && typeof reasoningTokens === "number" && reasoningTokens > 0
        ? "OpenRouter stream returned no content; reasoning consumed the token budget"
        : "OpenRouter stream returned no content"),
    streamed: true,
  };
}

async function grokOnce({ messages, model, maxTokens, temperature, timeoutMs, format }) {
  const apiKey = process.env.XAI_API_KEY || process.env.GROK_API_KEY;
  if (!apiKey) {
    return { ok: false, status: null, message: "GROK_API_KEY / XAI_API_KEY is not set", model, content: "" };
  }
  const body = {
    model,
    messages,
    max_tokens: maxTokens,
    temperature,
    stream: false,
  };
  const fmt = responseFormat(format);
  if (fmt) body.response_format = { type: "json_object" };

  const res = await fetch(XAI_URL, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${apiKey}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  });
  const text = await res.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch {
    data = null;
  }
  if (!res.ok) {
    const raw = data?.error?.message || data?.error || text || res.statusText;
    const message = redact(typeof raw === "string" ? raw : JSON.stringify(raw)).slice(0, 600);
    return { ok: false, status: res.status, message, model, content: "" };
  }
  const content = messageText(data?.choices?.[0]?.message);
  return {
    ok: true,
    status: res.status,
    message: null,
    model: data?.model || model,
    content,
  };
}

async function completeGrok(req) {
  const primary = req.model || process.env.GROK_MODEL || GROK_MODEL;
  let attempt = await grokOnce({ ...req, model: primary });
  if (!attempt.ok && attempt.status === 404 && primary !== GROK_FALLBACK_MODEL) {
    attempt = await grokOnce({ ...req, model: GROK_FALLBACK_MODEL });
  }
  return {
    content: attempt.content || "",
    provider: "grok",
    model: attempt.model,
    reasoning_tokens: null,
    status: attempt.status,
    error: attempt.ok ? (attempt.content ? null : "Grok returned no content") : attempt.message,
    streamed: false,
  };
}

async function main() {
  const smoke = process.argv[2] === "smoke";
  let req = {};
  if (smoke) {
    req = {
      messages: [{ role: "user", content: SMOKE_PROMPT }],
      max_tokens: 200,
      temperature: 0,
      timeout_ms: 90000,
    };
  } else {
    const raw = readFileSync(0, "utf8");
    req = raw.trim() ? JSON.parse(raw) : {};
  }

  const messages = Array.isArray(req.messages) ? req.messages : [];
  const maxTokens = Number.isFinite(req.max_tokens) ? req.max_tokens : 600;
  const temperature = Number.isFinite(req.temperature) ? req.temperature : 0.3;
  const timeoutMs = Number.isFinite(req.timeout_ms) ? req.timeout_ms : 60000;
  const call = {
    messages,
    model: req.model,
    maxTokens,
    temperature,
    timeoutMs,
    format: req.response_format,
    reasoningEffort: req.reasoning_effort,
  };

  const provider = activeProvider();
  const result = provider === "grok"
    ? await completeGrok(call)
    : await streamOpenRouter(call);
  emit(result);
}

main().catch((err) => {
  emit({
    content: "",
    provider: activeProvider(),
    model: null,
    reasoning_tokens: null,
    status: errorStatus(err),
    error: errorMessage(err),
    streamed: false,
  });
});
