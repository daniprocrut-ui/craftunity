// Мини-воркер для заявок на доступ к сайту Craftunity.
// Хранит заявки в том же KV (CLIENTS), ключ "apply:<id>".
// Роуты: POST /apply, GET /apply/status?id=, GET /apply/list (X-Token),
// POST /apply/decide (X-Token).

function json(body, status, cors) {
  return new Response(JSON.stringify(body), {
    status: status || 200,
    headers: Object.assign({ "Content-Type": "application/json; charset=utf-8" }, cors),
  });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "");
    const cors = {
      "Access-Control-Allow-Origin": "*",
      "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
      "Access-Control-Allow-Headers": "Content-Type, X-Token",
    };
    if (request.method === "OPTIONS") {
      return new Response(null, { headers: cors });
    }

    if (path.endsWith("/apply") && request.method === "POST") {
      let data;
      try {
        data = await request.json();
      } catch {
        return json({ ok: false, error: "bad json" }, 400, cors);
      }
      if (!data || typeof data !== "object") {
        return json({ ok: false, error: "bad json" }, 400, cors);
      }
      const nick = String(data.nick || "").trim().slice(0, 16);
      const contact = String(data.contact || "").trim().slice(0, 128);
      const age = String(data.age || "").trim().slice(0, 3);
      const exp = String(data.exp || "").trim().slice(0, 64);
      const time = String(data.time || "").trim().slice(0, 64);
      const hours = String(data.hours || "").trim().slice(0, 16);
      const motivation = String(data.motivation || "").trim().slice(0, 1500);
      const agree = data.agree === true || data.agree === "true" || data.agree === "on";
      if (!/^[A-Za-z0-9_]{3,16}$/.test(nick)) {
        return json({ ok: false, error: "nick" }, 400, cors);
      }
      if (!contact) return json({ ok: false, error: "contact" }, 400, cors);
      if (!agree) return json({ ok: false, error: "agree" }, 400, cors);

      const bytes = new Uint8Array(8);
      crypto.getRandomValues(bytes);
      const id = [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");
      const record = {
        id,
        nick,
        contact,
        age,
        exp,
        time,
        hours,
        motivation,
        status: "pending",
        created_at: Math.floor(Date.now() / 1000),
      };
      await env.CLIENTS.put("apply:" + id, JSON.stringify(record), {
        expirationTtl: 60 * 60 * 24 * 180,
      });
      return json({ ok: true, id }, 200, cors);
    }

    if (path.endsWith("/apply/status") && request.method === "GET") {
      const id = String(url.searchParams.get("id") || "").trim();
      if (!/^[a-f0-9]{8,32}$/.test(id)) {
        return json({ ok: false, error: "bad id" }, 400, cors);
      }
      const record = await env.CLIENTS.get("apply:" + id, "json");
      if (!record || typeof record !== "object") {
        return json({ ok: false, error: "not found" }, 404, cors);
      }
      return json({ ok: true, status: record.status || "pending" }, 200, cors);
    }

    if (path.endsWith("/apply/list") && request.method === "GET") {
      const token = url.searchParams.get("token") || request.headers.get("X-Token") || "";
      if (!env.READ_TOKEN || token !== env.READ_TOKEN) {
        return json({ error: "forbidden" }, 403, cors);
      }
      const listed = await env.CLIENTS.list({ prefix: "apply:", limit: 1000 });
      const items = [];
      for (const key of listed.keys) {
        const record = await env.CLIENTS.get(key.name, "json");
        if (record && typeof record === "object" && record.id) items.push(record);
      }
      items.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
      return json({ ok: true, items, count: items.length }, 200, cors);
    }

    if (path.endsWith("/apply/decide") && request.method === "POST") {
      const token = url.searchParams.get("token") || request.headers.get("X-Token") || "";
      if (!env.READ_TOKEN || token !== env.READ_TOKEN) {
        return json({ error: "forbidden" }, 403, cors);
      }
      let data;
      try {
        data = await request.json();
      } catch {
        return json({ ok: false, error: "bad json" }, 400, cors);
      }
      const id = String((data && data.id) || "").trim();
      const action = String((data && data.action) || "").trim();
      if (!/^[a-f0-9]{8,32}$/.test(id)) {
        return json({ ok: false, error: "bad id" }, 400, cors);
      }
      if (action !== "approved" && action !== "rejected") {
        return json({ ok: false, error: "bad action" }, 400, cors);
      }
      const key = "apply:" + id;
      const record = await env.CLIENTS.get(key, "json");
      if (!record || typeof record !== "object") {
        return json({ ok: false, error: "not found" }, 404, cors);
      }
      record.status = action;
      record.decided_at = Math.floor(Date.now() / 1000);
      await env.CLIENTS.put(key, JSON.stringify(record), {
        expirationTtl: 60 * 60 * 24 * 180,
      });
      return json({ ok: true, status: action }, 200, cors);
    }

    return json({ ok: true, service: "craftunity-apply" }, 200, cors);
  },
};
