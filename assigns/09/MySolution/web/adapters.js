export class DatabaseAdapter {
  async request(path, options = {}) {
    const response = await fetch(path, {cache: "no-store", ...options});
    if (!response.ok) {
      let body;
      try { body = await response.json(); } catch (_) { body = null; }
      const error = new Error(body?.error?.message || `HTTP ${response.status}`);
      error.code = body?.error?.code;
      error.currentRevision = body?.error?.current_revision;
      throw error;
    }
    if (response.status === 204) return null;
    const body = await response.json();
    const record = body.program || body.collection;
    if (record) record.etag = response.headers.get("ETag");
    return body;
  }
  jsonOptions(method, body, ifMatch) {
    const headers = {"Content-Type": "application/json"};
    if (ifMatch) headers["If-Match"] = ifMatch;
    return {method, headers, body: JSON.stringify(body)};
  }
  health() { return this.request("/api/v1/health"); }
  async listAll(path) {
    const items = [];
    let cursor = null;
    do {
      const page = await this.request(`${path}?limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`);
      items.push(...page.items);
      cursor = page.next_cursor;
    } while (cursor);
    return {items};
  }
  listPrograms() { return this.listAll("/api/v1/programs"); }
  createProgram(body) { return this.request("/api/v1/programs", this.jsonOptions("POST", body)); }
  getProgram(id) { return this.request(`/api/v1/programs/${encodeURIComponent(id)}`); }
  updateProgram({id, etag}, body) { return this.request(`/api/v1/programs/${encodeURIComponent(id)}`, this.jsonOptions("PUT", body, etag)); }
  deleteProgram({id, etag}) { return this.request(`/api/v1/programs/${encodeURIComponent(id)}`, {method:"DELETE", headers:{"If-Match":etag}}); }
  listCollections() { return this.listAll("/api/v1/collections"); }
  createCollection(body) { return this.request("/api/v1/collections", this.jsonOptions("POST", body)); }
  getCollection(id) { return this.request(`/api/v1/collections/${encodeURIComponent(id)}`); }
  updateCollection({id, etag}, body) { return this.request(`/api/v1/collections/${encodeURIComponent(id)}`, this.jsonOptions("PUT", body, etag)); }
  deleteCollection({id, etag}) { return this.request(`/api/v1/collections/${encodeURIComponent(id)}`, {method:"DELETE", headers:{"If-Match":etag}}); }
  addCase({id, etag}, body) { return this.request(`/api/v1/collections/${encodeURIComponent(id)}/cases`, this.jsonOptions("POST", body, etag)); }
  updateCase({id: collectionId, etag}, caseId, body) { return this.request(`/api/v1/collections/${encodeURIComponent(collectionId)}/cases/${encodeURIComponent(caseId)}`, this.jsonOptions("PUT", body, etag)); }
  deleteCase({id: collectionId, etag}, caseId) { return this.request(`/api/v1/collections/${encodeURIComponent(collectionId)}/cases/${encodeURIComponent(caseId)}`, {method:"DELETE", headers:{"If-Match":etag}}); }
}

// Assign07 returns language errors in a successful JSON-RPC transport response.
export async function interpret(source) {
  const id = crypto.randomUUID();
  const response = await fetch("/rpc", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({jsonrpc: "2.0", method: "lambda.interpret", params: {source}, id}),
    signal: AbortSignal.timeout(15000)
  });
  if (!response.ok) throw new Error('LAMBDA3 HTTP ' + response.status);
  const reply = await response.json();
  if (reply.jsonrpc !== "2.0" || reply.id !== id) throw new Error("Invalid LAMBDA3 response");
  if (reply.error) {
    if (reply.error.code === -32010) return {kind: "error", category: "syntax"};
    if (reply.error.code === -32011) return {kind: "error", category: "type"};
    throw new Error(reply.error.message || "Unexpected LAMBDA3 error");
  }
  if (typeof reply.result?.value !== "string") throw new Error("Missing LAMBDA3 formatted value");
  return {kind: "value", value: reply.result.value};
}
