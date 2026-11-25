"use strict";

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  let result;
  try { result = await response.json(); }
  catch (_) { throw new Error(`The local service returned an unreadable response (HTTP ${response.status}). Restart the app or check its service status.`); }
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : JSON.stringify(result.detail || result));
  return result;
}
