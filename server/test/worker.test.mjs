// اختبارات خادم التفعيل — تشغّل ``worker.js`` نفسه على KV ومحفظة وهميّتين.
//
//     cd server && node --test test/*.test.mjs
//
// لا تبعيات: ``node:test`` وحده (Node 22+). ما لا يُختبر هنا: سلوك منصّة
// Cloudflare نفسها (اتساق KV النهائي، إلغاء الطلب عند انقطاع العميل) —
// يُحاكى أثره فقط.
import assert from "node:assert/strict";
import { afterEach, beforeEach, test } from "node:test";

import worker, { Wallet } from "../worker.js";

// ── بدائل المنصّة ────────────────────────────────────────────────────
class FakeKV {
  constructor() {
    this.map = new Map();
    this.puts = [];
    this.pageSize = 1000;
    this.stale = new Map();          // مفتاح ← قيمة قديمة تعيدها القراءة
    this.failGet = null;
  }
  async get(key, type) {
    if (this.failGet) throw this.failGet;
    const value = this.stale.has(key) ? this.stale.get(key) : this.map.get(key);
    if (value === undefined) return null;
    return type === "json" ? JSON.parse(value) : value;
  }
  async put(key, value) { this.puts.push(key); this.map.set(key, String(value)); }
  async delete(key) { this.map.delete(key); }
  async list({ limit = 1000, cursor, prefix } = {}) {
    const all = [...this.map.keys()].filter((k) => !prefix || k.startsWith(prefix)).sort();
    const start = cursor ? Number(cursor) : 0;
    const end = start + Math.min(limit, this.pageSize);
    return {
      keys: all.slice(start, end).map((name) => ({ name })),
      list_complete: end >= all.length,
      cursor: end >= all.length ? undefined : String(end),
    };
  }
  record(code) { return JSON.parse(this.map.get(code)); }
}

class FakeStorage {                  // ينسخ القيم كما يفعل تخزين Durable Objects
  constructor() { this.map = new Map(); }
  async get(keys) {
    if (Array.isArray(keys)) {
      const out = new Map();
      for (const key of keys) {
        if (this.map.has(key)) out.set(key, structuredClone(this.map.get(key)));
      }
      return out;
    }
    return this.map.has(keys) ? structuredClone(this.map.get(keys)) : undefined;
  }
  async put(key, value) {
    if (typeof key === "object") {
      for (const [k, v] of Object.entries(key)) this.map.set(k, structuredClone(v));
    } else {
      this.map.set(key, structuredClone(value));
    }
  }
  async delete(key) {
    for (const k of Array.isArray(key) ? key : [key]) this.map.delete(k);
  }
}

// الكائن الدائم لا يسلّم حدثًا جديدًا وعمليةُ تخزينٍ جارية («بوّابة الدخل»)، فمعالجٌ
// لا ينتظر إلا التخزين يُنفَّذ ذرّيًّا. البديل يحاكي ذلك بطابور لكل كائن — وبدونه
// تتداخل الطلبات المتزامنة هنا بما لا يحدث على المنصّة.
class FakeWallets {
  constructor() { this.objects = new Map(); this.queues = new Map(); }
  idFromName(name) { return name; }
  get(id) {
    if (!this.objects.has(id)) this.objects.set(id, new Wallet({ storage: new FakeStorage() }));
    const object = this.objects.get(id);
    return {
      fetch: (url, init) => {
        const run = () => object.fetch(new Request(url, init));
        const next = (this.queues.get(id) || Promise.resolve()).then(run, run);
        this.queues.set(id, next.then(() => {}, () => {}));
        return next;
      },
    };
  }
}

const ADMIN = "admin-token-for-tests";
const DEVICE = "0123456789abcdef0123";
const OTHER = "fedcba98765432100000";

function makeEnv(extra = {}) {
  return {
    LICENSES: new FakeKV(),
    WALLET: new FakeWallets(),
    LICENSE_PRIVATE_KEY: Buffer.from(crypto.getRandomValues(new Uint8Array(32))).toString("base64"),
    ADMIN_TOKEN: ADMIN,
    ANTHROPIC_API_KEY: "sk-test",
    UNITS_PER_MINUTE: "8000",
    ...extra,
  };
}

async function call(env, method, path, { body, headers = {}, admin = false, ctx } = {}) {
  const init = { method, headers: { ...headers } };
  if (admin) init.headers.authorization = "Bearer " + ADMIN;
  if (body !== undefined) {
    init.body = typeof body === "string" ? body : JSON.stringify(body);
    init.headers["content-type"] = "application/json";
  }
  const response = await worker.fetch(new Request("https://server.test" + path, init), env, ctx);
  const text = await response.text();
  let data = null;
  try { data = JSON.parse(text); } catch (err) { /* صفحة HTML */ }
  return { status: response.status, headers: response.headers, text, data };
}

const walletOp = async (env, name, payload) =>
  (await env.WALLET.get(name).fetch("https://wallet/", {
    method: "POST", body: JSON.stringify(payload) })).json();

async function newCode(env, options = {}) {
  const made = await call(env, "POST", "/admin/codes",
    { admin: true, body: { days: 30, max_devices: 1, ...options } });
  assert.equal(made.status, 200, made.text);
  return made.data.codes[0];
}

async function managedCode(env, minutes = 10) {
  const code = await newCode(env, { managed: true, tier: "managed", credit_minutes: minutes });
  const activated = await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  assert.equal(activated.status, 200, activated.text);
  return code;
}

const messages = (env, code, extra = {}) => call(env, "POST", "/v1/messages", {
  headers: { "x-api-key": code, "x-device": DEVICE },
  body: { max_tokens: 1000, messages: [{ role: "user", content: "مرحبا" }] },
  ...extra,
});

const realFetch = globalThis.fetch;
const realNow = Date.now;
let now;
beforeEach(() => { now = 1_800_000_000_000; Date.now = () => now; });
afterEach(() => { globalThis.fetch = realFetch; Date.now = realNow; });

const upstreamOk = (usage = { input_tokens: 1000, output_tokens: 200 }) =>
  new Response(JSON.stringify({ content: [{ type: "text", text: "تم" }], usage }), { status: 200 });

// ══ ① المحفظة: الحجز العالق يُردّ، ومرّة واحدة ═══════════════════════
test("حجزٌ عالق يبقى مخصومًا بالتقدير ولا يُردّ تلقائيًّا", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  assert.equal(hold.ok, true);
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 6000);

  now += 9 * 60 * 1000;                               // ما زال ضمن المهلة
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 6000);

  now += 2 * 60 * 1000;                               // 11 دقيقة: عالق
  // لا ردّ تلقائي: النداء قد يكون خُصم عند المزوّد ثم انقطع الطريق.
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 6000);
});

test("الحجز العالق لا يحجب التزامن لكنه لا يحرّر الرصيد", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 3000 });
  await walletOp(env, "C", { op: "reserve", want: 3000 });       // أخذ الرصيد كله ومات
  assert.equal((await walletOp(env, "C", { op: "reserve", want: 100 })).reason, "empty");
  now += 11 * 60 * 1000;
  // خانة التزامن تحرّرت، لكن الرصيد بقي مخصومًا بالتقدير.
  assert.equal((await walletOp(env, "C", { op: "reserve", want: 100 })).reason, "empty");
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 0);
});

test("تسويةٌ متأخرة بعد العالق تردّ الفرق بين التقدير والفعلي فقط", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  now += 11 * 60 * 1000;
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 6000);
  const settled = await walletOp(env, "C", {
    op: "settle", id: hold.id, take: hold.take, actual: 1500, counted: true });
  assert.equal(settled.units, 8500);
});

test("التسوية العادية: يُردّ المحجوز ويُخصم الفعلي، وتكرارها لا يردّ ثانيةً", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  const first = await walletOp(env, "C", { op: "settle", id: hold.id, take: 4000, actual: 1000 });
  assert.equal(first.units, 9000);
  const again = await walletOp(env, "C", { op: "settle", id: hold.id, take: 4000, actual: 0 });
  assert.equal(again.units, 9000);
});

test("المحجوز يُؤخذ من سجلّ المحفظة لا من قول المنادي", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  const settled = await walletOp(env, "C", { op: "settle", id: hold.id, take: 999999, actual: 0 });
  assert.equal(settled.units, 10000);
});

test("حجوزات بالصيغة القديمة (رقم) تُسوّى كما كانت وتُنظَّف بلا ردّ مجهول", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 6000 });
  const storage = env.WALLET.objects.get("C").state.storage;
  await storage.put("inflight", { old1: now, old2: now });
  const settled = await walletOp(env, "C", { op: "settle", id: "old1", take: 4000, actual: 1000 });
  assert.equal(settled.units, 9000);
  now += 11 * 60 * 1000;
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 9000);
  assert.deepEqual(await storage.get("inflight"), {});
});

// ══ ① النداء المُدار: خصم الفعلي، وميزانية زمنية ═════════════════════
test("نداءٌ ناجح يخصم الاستهلاك الفعلي ويعيد الرصيد في الترويسة", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);                       // 80000 نقطة
  globalThis.fetch = async () => upstreamOk();                   // 1000 + 5×200 = 2000
  const reply = await messages(env, code);
  assert.equal(reply.status, 200, reply.text);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 78000);
  assert.equal(reply.headers.get("x-maeen-credit-minutes"), "9.75");  // تقريب للأسفل لا تضخيم
});

test("انقطاع بعد إرسال الطلب يُسوّى بالتقدير لا بصفر", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  globalThis.fetch = async () => { throw new Error("network down"); };
  const reply = await messages(env, code);
  assert.equal(reply.status, 502);
  // التقدير: دخل «مرحبا» (3) + 5×1000 خرج = 5003 خُصمت، لا صفر.
  assert.equal((await walletOp(env, code, { op: "get" })).units, 80000 - 5003);
});

test("لا إعادة محاولة حين لا يبقى من الميزانية ما يكفي — يعود الخطأ العابر فورًا", async () => {
  const env = makeEnv({ MANAGED_BUDGET_MS: "100" });
  const code = await managedCode(env, 10);
  let calls = 0;
  globalThis.fetch = async () => {
    calls += 1;
    return new Response('{"type":"error"}', { status: 529, headers: { "retry-after": "1" } });
  };
  const reply = await messages(env, code);
  assert.equal(calls, 1);
  assert.equal(reply.status, 529);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 80000);
});

test("الميزانية لا تُرفع من الإعداد فوق ما يفترضه التطبيق", async () => {
  const env = makeEnv({ MANAGED_BUDGET_MS: "99999999" });
  const code = await managedCode(env, 10);
  let timeoutMs = null;
  const realTimeout = AbortSignal.timeout;
  AbortSignal.timeout = (ms) => { timeoutMs = ms; return realTimeout.call(AbortSignal, ms); };
  try {
    globalThis.fetch = async () => upstreamOk();
    await messages(env, code);
  } finally {
    AbortSignal.timeout = realTimeout;
  }
  assert.ok(timeoutMs <= 280000, String(timeoutMs));
});

test("النداء المُدار يُسلَّم إلى waitUntil ليُسوّى إن انقطع العميل", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  globalThis.fetch = async () => upstreamOk();
  const waited = [];
  await messages(env, code, { ctx: { waitUntil: (promise) => waited.push(promise) } });
  assert.ok(waited.length >= 1);
  await Promise.all(waited);
});

// ══ ② سجلّ الترخيص لا يُكتب من التطبيق إلا عند ربط جهاز جديد ═════════
test("الإحصاءات تُحفظ في مفتاحها ولا تمسّ سجلّ الترخيص", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  const before = env.LICENSES.map.get(code);
  env.LICENSES.puts.length = 0;

  const reply = await call(env, "POST", "/stats", {
    body: { code, device: DEVICE, app_version: "1.22.4", stats: { jobs_total: 3 } } });
  assert.equal(reply.status, 200, reply.text);
  assert.deepEqual(env.LICENSES.puts, [`usage:${code}:${DEVICE.slice(0, 12)}`]);
  assert.equal(env.LICENSES.map.get(code), before);
});

test("إحصاءاتٌ أو إعادة تحقّق بنسخةٍ قديمة من السجلّ لا تمحو الإلغاء", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  const stale = env.LICENSES.map.get(code);                  // قبل الإلغاء
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });
  assert.equal(env.LICENSES.record(code).revoked, true);

  env.LICENSES.stale.set(code, stale);                       // KV يعيد القديم لثوانٍ
  await call(env, "POST", "/stats", { body: { code, device: DEVICE, stats: { jobs_total: 1 } } });
  await call(env, "POST", "/recheck", { body: { code, device: DEVICE } });
  env.LICENSES.stale.clear();

  assert.equal(env.LICENSES.record(code).revoked, true);
});

test("إعادة تحقّقٍ لجهاز معروف لا تكتب شيئًا، وجهازٌ جديد يُكتب مرّة", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 2 });
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  env.LICENSES.puts.length = 0;
  const recheck = await call(env, "POST", "/recheck", { body: { code, device: DEVICE } });
  assert.equal(recheck.status, 200, recheck.text);
  assert.match(recheck.data.lease, /^VTAW1\./);
  assert.deepEqual(env.LICENSES.puts, []);

  await call(env, "POST", "/activate", { body: { code, device: OTHER } });
  assert.deepEqual(env.LICENSES.puts, [code]);
  assert.deepEqual(env.LICENSES.record(code).devices, [DEVICE, OTHER]);
});

test("حدّ الأجهزة والإلغاء ما زالا يُرفضان", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  assert.equal((await call(env, "POST", "/activate", { body: { code, device: OTHER } })).status, 403);
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });
  assert.equal((await call(env, "POST", "/recheck", { body: { code, device: DEVICE } })).status, 403);
});

test("الكود يُقبل بأحرف صغيرة ومسافات حوله", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  const reply = await call(env, "POST", "/activate",
    { body: { code: `  ${code.toLowerCase()} `, device: DEVICE } });
  assert.equal(reply.status, 200, reply.text);
});

// ══ ③ المدخلات ولوحة الإدارة ═════════════════════════════════════════
test("شكل الكود والجهاز يُفحص قبل أي قراءة من KV", async () => {
  const env = makeEnv();
  env.LICENSES.failGet = new Error("KV must not be reached");
  for (const body of [
    { code: "usage:VTAW-AAAA:0123", device: DEVICE },
    { code: "VTAW-<b>", device: DEVICE },
    { code: "VTAW-AAAA-BBBB", device: { $ne: 1 } },
    { code: "VTAW-AAAA-BBBB", device: "x".repeat(200) },
    { code: ["VTAW-AAAA"], device: DEVICE },
    "not json",
  ]) {
    for (const path of ["/activate", "/recheck", "/stats"]) {
      const reply = await call(env, "POST", path, { body });
      assert.equal(reply.status, 400, `${path} ${JSON.stringify(body)} → ${reply.text}`);
    }
  }
});

test("app_version من العميل: شكل رقم إصدار أو لا شيء", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  const key = `usage:${code}:${DEVICE.slice(0, 12)}`;
  for (const [sent, kept] of [["<iframe src=//x.io>", ""], ["1.22.4", "1.22.4"],
                              ["1.22.4-beta+7", "1.22.4-beta+7"], ['"><b>', ""]]) {
    await call(env, "POST", "/stats",
      { body: { code, device: DEVICE, app_version: sent, stats: { jobs_total: 1 } } });
    assert.equal(env.LICENSES.record(key).app_version, kept, sent);
  }
});

test("صفحة الإدارة تهرّب كل قيمة ولا تركّب الكود داخل onclick", async () => {
  const env = makeEnv();
  const page = await call(env, "GET", "/admin/page", { admin: true });
  assert.equal(page.status, 200);
  assert.match(page.text, /const esc = /);
  for (const unsafe of ["'${row.code}'", '<td>${row.note || ""}</td>',
                        '${u.app_version || "—"}', "<td>${row.plan || \"—\"}</td>",
                        "<code>${row.code}</code>"]) {
    assert.ok(!page.text.includes(unsafe), unsafe);
  }
  assert.ok(!/onclick="(copyCode|topup|calibrate|resetDevice|revoke)\(/.test(page.text));
  assert.match(page.text, /data-act="revoke" data-code="\$\{code\}"/);
});

test("دالة التهريب في الصفحة تعطّل الوسوم وعلامات الاقتباس", async () => {
  const page = (await call(makeEnv(), "GET", "/admin/page", { admin: true })).text;
  const source = page.match(/const ESC = [^\n]+\nconst esc = [^\n]+/)[0];
  const esc = new Function(source + "; return esc;")();
  assert.equal(esc(`<img src=x onerror="a('b')">&`),
    "&lt;img src=x onerror=&quot;a(&#39;b&#39;)&quot;&gt;&amp;");
  assert.equal(esc(null), "");
  assert.equal(esc(0), "0");
});

test("صفحات HTML تحمل ترويسات تمنع التضمين وتحميل أي شيء خارجي", async () => {
  const env = makeEnv({ CONTACT_INFO: '<script src="//x.io"></script>' });
  for (const path of ["/admin", "/privacy", "/terms"]) {
    const page = await call(env, "GET", path);
    const csp = page.headers.get("content-security-policy");
    assert.match(csp, /default-src 'none'/, path);
    assert.match(csp, /frame-ancestors 'none'/, path);
    assert.equal(page.headers.get("x-frame-options"), "DENY", path);
    assert.ok(!page.text.includes('<script src="//x.io">'), path);
  }
});

test("P-06: /admin بلا رمز هيكل دخول فقط وصفحة الإدارة بعد اعتماد", async () => {
  const env = makeEnv();
  const shell = await call(env, "GET", "/admin");
  assert.equal(shell.status, 200);
  assert.match(shell.text, /رمز الإدارة/);
  for (const hidden of ["أكواد التفعيل", "cost_sar", "balance_usd",
                        "usd_sar", "ر.س", "قبل البيع", "الأساسية 70"]) {
    assert.ok(!shell.text.includes(hidden), hidden);
  }
  assert.equal((await call(env, "GET", "/admin/page")).status, 401);
  const page = await call(env, "GET", "/admin/page", { admin: true });
  assert.equal(page.status, 200);
  assert.match(page.text, /أكواد التفعيل/);
  assert.ok(!page.text.includes("ر.س") && !page.text.includes("قبل البيع"));
  const terms = (await call(env, "GET", "/terms")).text;
  for (const hidden of ["نقدًا", "حدود الإنفاق", "بيعه", "ريال", "ر.س"]) {
    assert.ok(!terms.includes(hidden), hidden);
  }
});

test("أوامر الإدارة ترفض الرمز الخاطئ وتقبل الصحيح", async () => {
  const env = makeEnv();
  for (const token of ["", "wrong", ADMIN + "x", ADMIN.slice(0, -1)]) {
    const reply = await call(env, "GET", "/admin/codes",
      { headers: { authorization: "Bearer " + token } });
    assert.equal(reply.status, 401, token);
  }
  assert.equal((await call(env, "GET", "/admin/codes", { admin: true })).status, 200);
});

test("/admin/status بلا رمز لا يكشف النموذج ولا التسعير", async () => {
  const env = makeEnv();
  const open = (await call(env, "GET", "/admin/status")).data;
  assert.equal(open.anthropic_key_set, true);                 // تحتاجه أدوات النشر
  for (const hidden of ["managed_model", "units_per_minute", "alerts_configured"]) {
    assert.ok(!(hidden in open), hidden);
  }
  const full = (await call(env, "GET", "/admin/status", { admin: true })).data;
  assert.equal(full.units_per_minute, 8000);
  assert.ok(full.managed_model);
});

test("عطلٌ داخلي لا يُعيد نصّ الاستثناء إلا للمشرف", async () => {
  const env = makeEnv();
  env.LICENSES.failGet = new Error("internal-detail-xyz");
  const body = { code: "VTAW-AAAA-BBBB-CCCC-DDDD", device: DEVICE };
  const client = await call(env, "POST", "/activate", { body });
  assert.equal(client.status, 500);
  assert.ok(!client.text.includes("internal-detail-xyz"));
  assert.match(client.data.error, /مرجع [0-9a-f]{8}/);
  const admin = await call(env, "POST", "/admin/revoke", { admin: true, body });
  assert.ok(admin.text.includes("internal-detail-xyz"));
});

test("كودٌ مخصّص: شكله يُفحص ولا يُكتب فوق كودٍ قائم", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  const again = await call(env, "POST", "/admin/codes", { admin: true, body: { code, days: 365 } });
  assert.equal(again.status, 409);
  assert.deepEqual(env.LICENSES.record(code).devices, [DEVICE]);
  const bad = await call(env, "POST", "/admin/codes",
    { admin: true, body: { code: "<img src=x>", days: 7 } });
  assert.equal(bad.status, 400);
});

test("حقول الكود تُضبط أنواعها وحدودها عند الإصدار", async () => {
  const env = makeEnv();
  const code = await newCode(env, {
    days: "<b>", max_devices: 9999, note: "ن".repeat(500), plan: 42, recheck_days: -3 });
  const record = env.LICENSES.record(code);
  assert.equal(record.days, 7);
  assert.equal(record.max_days, 7);
  assert.equal(record.max_devices, 50);
  assert.equal(record.note.length, 120);
  assert.equal(record.plan, "42");
  assert.equal(record.recheck_days, 0);
});

// ══ قائمة الأكواد: كل الصفحات + إحصاءات المفاتيح المستقلة ═════════════
test("قائمة الإدارة تجمع كل صفحات KV وتضمّ إحصاءات كل جهاز إلى كوده", async () => {
  const env = makeEnv();
  env.LICENSES.pageSize = 7;
  const codes = [];
  for (let i = 0; i < 20; i += 1) codes.push(await newCode(env));
  await call(env, "POST", "/activate", { body: { code: codes[3], device: DEVICE } });
  await call(env, "POST", "/stats",
    { body: { code: codes[3], device: DEVICE, app_version: "1.22.4",
              stats: { jobs_total: 5, completed: 4 } } });
  // سجلٌّ من قبل 1.22.4 يحمل إحصاءاته بداخله
  const legacy = env.LICENSES.record(codes[5]);
  legacy.usage = { aaaaaaaaaaaa: { jobs_total: 2, completed: 2, reported_at: 1 } };
  env.LICENSES.map.set(codes[5], JSON.stringify(legacy));

  const list = await call(env, "GET", "/admin/codes", { admin: true });
  assert.equal(list.status, 200, list.text);
  assert.equal(list.data.codes.length, 20);
  assert.ok(list.data.codes.every((row) => !row.code.startsWith("usage:")));
  const row = list.data.codes.find((item) => item.code === codes[3]);
  assert.equal(row.usage[DEVICE.slice(0, 12)].jobs_total, 5);
  assert.equal(list.data.codes.find((item) => item.code === codes[5]).usage.aaaaaaaaaaaa.jobs_total, 2);
  assert.equal(list.data.usage_totals.users, 2);
  assert.equal(list.data.usage_totals.jobs_total, 7);
});

test("حذف كودٍ يحذف إحصاءاته معه", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  await call(env, "POST", "/stats", { body: { code, device: DEVICE, stats: { jobs_total: 1 } } });
  await call(env, "POST", "/admin/delete", { admin: true, body: { code } });
  assert.deepEqual([...env.LICENSES.map.keys()], []);
});

// ══ صفحة الإدارة تعمل فعلًا: سكربتها يُشغَّل على DOM وهمي ════════════
// ``node --check`` لا يرى داخل القالب النصّي: علامة اقتباس مائلة في تعليقٍ
// داخل السكربت أنهت القالب مرّة وأسقطت الخادم كله عند التحميل.
function runAdminPage(pageText, payload) {
  const script = pageText.match(/<script>([\s\S]*)<\/script>/)[1];
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) {
      elements.set(id, {
        id, innerHTML: "", textContent: "", value: "", style: {}, listeners: {},
        options: [], selectedIndex: 0, disabled: false,
        addEventListener(type, handler) { this.listeners[type] = handler; },
      });
    }
    return elements.get(id);
  };
  const copied = [];
  const scope = {
    document: { getElementById: element, activeElement: null },
    localStorage: { getItem: () => "tok", setItem() {} },
    fetch: async () => ({ ok: true, json: async () => payload }),
    navigator: { clipboard: { writeText: async (text) => { copied.push(text); } } },
    alert() {}, confirm: () => false, prompt: () => null,
  };
  const api = new Function(...Object.keys(scope),
    script + "; return { loadCodes };")(...Object.values(scope));
  return { api, element, copied };
}

test("سكربت صفحة الإدارة يُحلَّل ويعرض القيم العدائية نصًّا لا HTML", async () => {
  const page = (await call(makeEnv(), "GET", "/admin/page", { admin: true })).text;
  const hostile = '<img src=x onerror="alert(1)">';
  const { api, element, copied } = runAdminPage(page, {
    codes: [{
      code: "VTAW-AAAA-BBBB-CCCC-DDDD", note: hostile, plan: "<q>خطة</q>", days: 30,
      max_devices: "<i>2</i>", managed: true, credit_minutes: 5, calls: 1, cost_sar: 2,
      units_used: 100, devices: ["d"], activated_at: 1_700_000_000,
      usage: { d: { jobs_total: 1, completed: 1, app_version: "<u>v</u>",
                    last_job_day: "<s>day</s>", reported_at: 1_700_000_000 } },
    }, { code: "VTAW-EEEE-FFFF-GGGG-HHHH", days: 7,
         usage: { d: { jobs_total: 1, app_version: hostile } } }],
    usage_totals: { users: "<em>2</em>" }, managed_ready: false,
  });
  await api.loadCodes();

  const html = element("rows").innerHTML + element("usageRows").innerHTML
    + element("usageTotals").innerHTML;
  for (const tag of ["<img", "<q>", "<i>", "<u>", "<s>", "<em>"]) {
    assert.ok(!html.includes(tag), tag);
  }
  assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"));
  assert.ok(!/onclick=/.test(html));

  // الأزرار تعمل من مستمعٍ واحد يقرأ data-code
  const button = { dataset: { act: "copy", code: "VTAW-AAAA-BBBB-CCCC-DDDD" } };
  element("rows").listeners.click({ target: { closest: () => button } });
  assert.deepEqual(copied, ["VTAW-AAAA-BBBB-CCCC-DDDD"]);
});

// ══ 1.22.6: حالة الترخيص في كائن الكود — ذرّية، و KV مرآة ═════════════
const activate = (env, code, device, path = "/activate") =>
  call(env, "POST", path, { body: { code, device } });
const licState = (env, code) => walletOp(env, code, { op: "lic_state" });

test("جهازان يفعّلان كودًا بجهاز واحد في اللحظة نفسها: واحد فقط ينجح", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 1 });
  const replies = await Promise.all([activate(env, code, DEVICE), activate(env, code, OTHER)]);
  assert.deepEqual(replies.map((r) => r.status).sort(), [200, 403]);
  assert.equal((await licState(env, code)).devices.length, 1);
  assert.equal(env.LICENSES.record(code).devices.length, 1);
});

test("عشرة أجهزة تتسابق على كود بثلاثة: ثلاثة فقط", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 3 });
  const devices = Array.from({ length: 10 }, (_, i) => `device-number-${i}`);
  const replies = await Promise.all(devices.map((d) => activate(env, code, d)));
  assert.equal(replies.filter((r) => r.status === 200).length, 3);
  assert.equal((await licState(env, code)).devices.length, 3);
});

test("جهازٌ جديد يُربط بنسخةٍ من KV تسبق الإلغاء: يُرفض ولا يُمحى الإلغاء", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 2 });
  await activate(env, code, DEVICE);
  const stale = env.LICENSES.map.get(code);                  // غير ملغى، وفيه مكان لجهاز ثانٍ
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });

  env.LICENSES.stale.set(code, stale);
  const reply = await activate(env, code, OTHER);
  env.LICENSES.stale.clear();

  assert.equal(reply.status, 403);
  assert.match(reply.data.error, /أُلغي/);
  assert.equal(env.LICENSES.record(code).revoked, true);
  assert.deepEqual((await licState(env, code)).devices, [DEVICE]);
});

test("كودٌ أُلغي للتوّ لا يواصل استهلاك «المُدار» ولو تأخرت مرآة KV", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  const stale = env.LICENSES.map.get(code);
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });
  env.LICENSES.stale.set(code, stale);
  let upstreamCalls = 0;
  globalThis.fetch = async () => { upstreamCalls += 1; return upstreamOk(); };
  const reply = await messages(env, code);
  assert.equal(reply.status, 403);
  assert.equal(upstreamCalls, 0);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 80000);
});

test("التصفير يفكّ الأجهزة ولا يجدّد المدّة، والجهاز القديم يُرفض برسالته", async () => {
  const env = makeEnv();
  const code = await newCode(env, { days: 30 });
  await activate(env, code, DEVICE);
  const started = (await licState(env, code)).activated_at;
  now += 10 * 86400 * 1000;
  const reset = await call(env, "POST", "/admin/reset-device", { admin: true, body: { code } });
  assert.equal(reset.data.resets, 1);

  const old = await activate(env, code, DEVICE, "/recheck");
  assert.equal(old.status, 403);
  assert.match(old.data.error, /أُعيد ضبط/);

  assert.equal((await activate(env, code, OTHER)).status, 200);
  const state = await licState(env, code);
  assert.deepEqual(state.devices, [OTHER]);
  assert.equal(state.activated_at, started);                 // المدّة من أول تفعيل
  const record = env.LICENSES.record(code);
  assert.deepEqual(record.devices, [OTHER]);
  assert.equal(record.device, OTHER);
  assert.equal(record.resets, 1);
});

test("المدّة تنتهي من أول تفعيل ولو أُعيد التحقّق أو صُفّر الجهاز", async () => {
  const env = makeEnv();
  const code = await newCode(env, { days: 7 });
  await activate(env, code, DEVICE);
  now += 8 * 86400 * 1000;
  assert.equal((await activate(env, code, DEVICE, "/recheck")).status, 403);
  await call(env, "POST", "/admin/reset-device", { admin: true, body: { code } });
  const again = await activate(env, code, OTHER);
  assert.equal(again.status, 403);
  assert.match(again.data.error, /انتهت/);
});

test("كودٌ من قبل الترقية: حالته في KV تُعتمد عند أول وصول ولا يُطلب تفعيل جديد", async () => {
  const env = makeEnv();
  const started = Math.floor(now / 1000) - 5 * 86400;
  env.LICENSES.map.set("VTAW-OLD1-OLD1-OLD1-OLD1", JSON.stringify({
    days: 30, max_days: 30, max_devices: 1, plan: "شهر",
    device: DEVICE, activated_at: started }));                // صيغة قديمة: device مفرد
  env.LICENSES.puts.length = 0;

  const recheck = await activate(env, "VTAW-OLD1-OLD1-OLD1-OLD1", DEVICE, "/recheck");
  assert.equal(recheck.status, 200, recheck.text);
  assert.deepEqual(env.LICENSES.puts, []);                    // المرآة مطابقة: لا كتابة
  const state = await licState(env, "VTAW-OLD1-OLD1-OLD1-OLD1");
  assert.deepEqual(state.devices, [DEVICE]);
  assert.equal(state.activated_at, started);
  assert.equal((await activate(env, "VTAW-OLD1-OLD1-OLD1-OLD1", OTHER)).status, 403);
});

test("كودٌ ملغى من قبل الترقية يبقى ملغى", async () => {
  const env = makeEnv();
  env.LICENSES.map.set("VTAW-DEAD-DEAD-DEAD-DEAD", JSON.stringify({
    days: 30, max_devices: 1, devices: [DEVICE], activated_at: 1, revoked: true }));
  const reply = await activate(env, "VTAW-DEAD-DEAD-DEAD-DEAD", DEVICE, "/recheck");
  assert.equal(reply.status, 403);
  assert.equal((await licState(env, "VTAW-DEAD-DEAD-DEAD-DEAD")).revoked, true);
});

test("الإلغاء لا يُمحى: حالةٌ في الكائن غير ملغاة و KV يقول ملغى ⇒ ملغى", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await activate(env, code, DEVICE);
  const record = env.LICENSES.record(code);
  env.LICENSES.map.set(code, JSON.stringify({ ...record, revoked: true }));   // إلغاء بنسخة أقدم من الخادم
  assert.equal((await activate(env, code, DEVICE, "/recheck")).status, 403);
  assert.equal((await licState(env, code)).revoked, true);
});

test("مرآة KV التي فاتتها كتابة تُصلَح عند أول إعادة تحقّق", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 2 });
  const before = env.LICENSES.map.get(code);
  await activate(env, code, DEVICE);
  env.LICENSES.map.set(code, before);                         // كأن الكتابة لم تكتمل
  const recheck = await activate(env, code, DEVICE, "/recheck");
  assert.equal(recheck.status, 200);
  assert.deepEqual(env.LICENSES.record(code).devices, [DEVICE]);
});

test("حذف كودٍ يمسح حالته: الاسم نفسه يُصدر من جديد بلا أجهزة", async () => {
  const env = makeEnv();
  const code = await newCode(env, { code: "VTAW-CUST-CUST-CUST-CUST" });
  await activate(env, code, DEVICE);
  await call(env, "POST", "/admin/delete", { admin: true, body: { code } });
  await newCode(env, { code });
  assert.equal((await activate(env, code, OTHER)).status, 200);
  assert.deepEqual((await licState(env, code)).devices, [OTHER]);
});

test("بلا محفظة مربوطة: التفعيل والإلغاء يعملان على KV كما كانا", async () => {
  const env = makeEnv({ WALLET: undefined });
  const code = await newCode(env);
  assert.equal((await activate(env, code, DEVICE)).status, 200);
  assert.equal((await activate(env, code, OTHER)).status, 403);
  assert.equal((await activate(env, code, DEVICE, "/recheck")).status, 200);
  await call(env, "POST", "/admin/reset-device", { admin: true, body: { code } });
  assert.equal((await activate(env, code, OTHER)).status, 200);
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });
  assert.equal((await activate(env, code, OTHER, "/recheck")).status, 403);
  assert.equal(env.LICENSES.record(code).revoked, true);
});

test("عقد التفعيل يحمل نهاية المدّة من حالة الكائن", async () => {
  const env = makeEnv();
  const code = await newCode(env, { days: 30 });
  const first = await activate(env, code, DEVICE);
  now += 3 * 86400 * 1000;
  const second = await activate(env, code, DEVICE, "/recheck");
  const payload = (lease) => JSON.parse(Buffer.from(lease.split(".")[1], "base64url").toString());
  assert.equal(payload(first.data.lease).expires_at, payload(second.data.lease).expires_at);
  assert.equal(payload(second.data.lease).expires_at,
    (await licState(env, code)).activated_at + 30 * 86400);
});

// ══ 1.22.7: الجهاز نفسه ببصمة جديدة ══════════════════════════════════
const NEWID = "aaaabbbbccccdddd0000";
const bind = (env, code, device, previous, path = "/recheck") =>
  call(env, "POST", path, { body: { code, device, previous } });

test("البصمة الجديدة تحلّ محلّ القديمة في موضعها، بلا تصفير ولا مقعد إضافي", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 1 });
  await activate(env, code, DEVICE);
  const reply = await bind(env, code, NEWID, DEVICE);
  assert.equal(reply.status, 200, reply.text);
  const payload = JSON.parse(Buffer.from(reply.data.lease.split(".")[1], "base64url").toString());
  assert.equal(payload.device, NEWID);
  const state = await licState(env, code);
  assert.deepEqual(state.devices, [NEWID]);
  assert.equal(state.moves, 1);
  assert.deepEqual(env.LICENSES.record(code).devices, [NEWID]);
  assert.equal((await activate(env, code, DEVICE, "/recheck")).status, 403);   // القديمة لم تعد مربوطة
  assert.equal((await activate(env, code, NEWID, "/recheck")).status, 200);
});

test("الانتقال يبقي ترتيب الأجهزة ولا يمسّ جهازًا آخر على الكود", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 2 });
  await activate(env, code, DEVICE);
  await activate(env, code, OTHER);
  assert.equal((await bind(env, code, NEWID, DEVICE)).status, 200);
  assert.deepEqual((await licState(env, code)).devices, [NEWID, OTHER]);
});

test("بصمة «سابقة» غير مربوطة لا تمنح شيئًا: تُعامل كجهاز جديد", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 1 });
  await activate(env, code, DEVICE);
  const reply = await bind(env, code, NEWID, "ffffffffffffffffffff", "/activate");
  assert.equal(reply.status, 403);
  assert.deepEqual((await licState(env, code)).devices, [DEVICE]);
});

test("الانتقال لا يتجاوز الإلغاء ولا انتهاء المدّة", async () => {
  const env = makeEnv();
  const code = await newCode(env, { days: 7 });
  await activate(env, code, DEVICE);
  now += 8 * 86400 * 1000;
  assert.equal((await bind(env, code, NEWID, DEVICE)).status, 403);
  const other = await newCode(env);
  await activate(env, other, DEVICE);
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code: other } });
  assert.equal((await bind(env, other, NEWID, DEVICE)).status, 403);
  assert.deepEqual((await licState(env, other)).devices, [DEVICE]);
});

test("جهازٌ انتقل من قبل: إرسال القديمة مرّة أخرى لا يغيّر شيئًا", async () => {
  const env = makeEnv();
  const code = await newCode(env);
  await activate(env, code, DEVICE);
  await bind(env, code, NEWID, DEVICE);
  env.LICENSES.puts.length = 0;
  assert.equal((await bind(env, code, NEWID, DEVICE)).status, 200);
  assert.deepEqual(env.LICENSES.puts, []);
  assert.equal((await licState(env, code)).moves, 1);
});

test("بصمة سابقة بشكل غير صالح تُتجاهل", async () => {
  const env = makeEnv();
  const code = await newCode(env, { max_devices: 1 });
  await activate(env, code, DEVICE);
  assert.equal((await bind(env, code, NEWID, "<x>", "/activate")).status, 403);
});

test("الانتقال يعمل بلا محفظة مربوطة أيضًا", async () => {
  const env = makeEnv({ WALLET: undefined });
  const code = await newCode(env);
  await activate(env, code, DEVICE);
  assert.equal((await bind(env, code, NEWID, DEVICE)).status, 200);
  assert.deepEqual(env.LICENSES.record(code).devices, [NEWID]);
});

// ══ 1.22.7: سجلّ عمليات الإدارة ═══════════════════════════════════════
test("كل عملية إدارة تُسجَّل: من فعل ماذا ومتى، الأحدث أولًا", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  await call(env, "POST", "/admin/topup", { admin: true, body: { code: code.toLowerCase(), minutes: 300 } });
  await call(env, "POST", "/admin/reset-device", { admin: true, body: { code } });
  await call(env, "POST", "/admin/config", { admin: true, body: { units_per_minute: 9000 } });
  await call(env, "POST", "/admin/managed-switch", { admin: true, body: { enabled: false } });
  await call(env, "POST", "/admin/revoke", { admin: true, body: { code } });
  const log = (await call(env, "GET", "/admin/log", { admin: true })).data.log;
  assert.deepEqual(log.map((e) => e.action),
    ["revoke", "managed-switch", "config", "reset-device", "topup", "codes"]);
  assert.equal(log[4].code, code);
  assert.match(log[4].detail, /\+300 د/);
  assert.match(log[5].detail, /managed · 30 يومًا · 2 جهاز · رصيد 10 د/);
  assert.match(log[2].detail, /units_per_minute=9000/);
  assert.ok(log.every((e) => Number.isInteger(e.t) && e.t > 0));
});

test("السجلّ للمشرف وحده، ويحتفظ بآخر 500", async () => {
  const env = makeEnv();
  assert.equal((await call(env, "GET", "/admin/log")).status, 401);
  for (let i = 0; i < 505; i += 1) {
    await walletOp(env, "__global__", { op: "audit_add", action: "topup", detail: String(i) });
  }
  const all = (await call(env, "GET", "/admin/log?limit=999", { admin: true })).data.log;
  assert.equal(all.length, 500);
  assert.equal(all[0].detail, "504");
  assert.equal(all.at(-1).detail, "5");
});

test("العملية الفاشلة لا تُسجَّل، وفشل السجلّ لا يُفشل العملية", async () => {
  const env = makeEnv();
  await call(env, "POST", "/admin/topup", { admin: true, body: { code: "VTAW-NONE-NONE-NONE-NONE", minutes: 5 } });
  assert.deepEqual((await call(env, "GET", "/admin/log", { admin: true })).data.log, []);
  const code = await newCode(env);
  const global = env.WALLET.get("__global__");
  const original = global.fetch;
  env.WALLET.get = ((get) => (id) => (id === "__global__"
    ? { fetch: async (url, init) => (JSON.parse(init.body).op === "audit_add"
        ? Promise.reject(new Error("storage down")) : original(url, init)) }
    : get.call(env.WALLET, id)))(env.WALLET.get);
  assert.equal((await call(env, "POST", "/admin/revoke", { admin: true, body: { code } })).status, 200);
});

test("صفحة الإدارة تعرض السجلّ مهرّبًا", async () => {
  const page = (await call(makeEnv(), "GET", "/admin/page", { admin: true })).text;
  const { api, element } = runAdminPage(page, {
    codes: [], usage_totals: {}, managed_ready: false,
    log: [{ t: 1_700_000_000, action: "topup", code: "VTAW-A", detail: "<img src=x>" }],
  });
  await api.loadCodes();
  await new Promise((resolve) => setTimeout(resolve, 0));
  const html = element("logRows").innerHTML;
  assert.ok(html.includes("إضافة دقائق") && html.includes("&lt;img src=x&gt;"));
  assert.ok(!html.includes("<img"));
});

// ══ صلاحيات الباقات في العقد الموقّع ═══════════════════════════════
test("entitlements: free full features, no watermark, strict 30m/1 device", async () => {
  const env = makeEnv();
  const code = await newCode(env, { tier: "free", max_devices: 9 });
  const reply = await activate(env, code, DEVICE);
  assert.equal(reply.status, 200, reply.text);
  const payload = JSON.parse(Buffer.from(reply.data.lease.split(".")[1], "base64url").toString());
  for (const fmt of ["docx","pdf","html","pptx","scorm","study","flashcards","infographic","txt","md"])
    assert.ok(payload.entitlements.exports.includes(fmt), fmt);
  assert.equal(payload.entitlements.watermark, false);
  assert.equal(payload.watermark, false);
  assert.equal(payload.entitlements.devices, 1);
  assert.equal(payload.entitlements.managed_minutes, 30);
  assert.equal(payload.entitlements.scorm, true);
  assert.equal(payload.entitlements.study, true);
  assert.equal(payload.entitlements.education, true);
  assert.equal(payload.entitlements.flashcards, true);
  assert.equal(payload.entitlements.batch, true);
  assert.equal(payload.entitlements.translation, true);
  assert.equal(payload.entitlements.screen_guide, true);
  assert.equal((await activate(env, code, OTHER)).status, 403);
});

test("plan matrix: basic/managed flashcards, managed 2 devices/600, education locks", async () => {
  const env = makeEnv();
  const cases = [
    ["solo", 2, 0, false, false, 0, false],
    ["managed", 2, 600, false, false, 0, false],
    ["education", 5, 1800, true, true, 0, true],
  ];
  for (const [tier, devices, minutes, scorm, guide, extra, priority] of cases) {
    const code = await newCode(env, { tier, max_devices: 1 });
    const reply = await activate(env, code, DEVICE);
    assert.equal(reply.status, 200, reply.text);
    const ent = JSON.parse(Buffer.from(reply.data.lease.split(".")[1], "base64url").toString()).entitlements;
    assert.equal(ent.devices, devices, tier);
    assert.equal(ent.managed_minutes, minutes, tier);
    assert.equal(ent.flashcards, true, tier);
    assert.ok(ent.exports.includes("flashcards"), tier);
    assert.equal(ent.exports.includes("scorm"), scorm, tier);
    assert.equal(ent.exports.includes("study"), scorm, tier);
    assert.equal(ent.study, scorm, tier);
    assert.equal(ent.scorm, scorm, tier);
    assert.equal(ent.screen_guide, guide, tier);
    assert.equal(ent.extra_hour_price_sar, extra, tier);
    assert.equal(ent.priority_support, priority, tier);
    if (minutes) {
      const bal = await call(env, "GET", "/managed/balance",
        { headers: { "x-api-key": code, "x-device": DEVICE } });
      assert.equal(bal.data.credit_minutes, minutes, tier);
    }
  }
});

test("device limits are independent and exact for every plan", async () => {
  const env = makeEnv();
  const dev = (n) => "device-" + String(n).padStart(4, "0");
  for (const [tier, limit] of [["free",1],["solo",2],["managed",2],["education",5]]) {
    const code = await newCode(env, { tier, max_devices: 50 });
    for (let i = 1; i <= limit; i += 1)
      assert.equal((await activate(env, code, dev(i))).status, 200, tier + i);
    assert.equal((await activate(env, code, dev(limit + 1))).status, 403, tier);
  }
});

test("extra hour topup adds exactly 60 and reports zero price in beta", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 600);
  const r = await call(env, "POST", "/admin/topup",
    { admin: true, body: { code, minutes: 60, request_id: "extra-hour-1" } });
  assert.equal(r.data.credit_minutes, 660);
  assert.equal(r.data.extra_hour_price_sar, 0);
});

test("free plan: monthly ensure resets to target once per month", async () => {
  const wallet = new Wallet({ storage: new FakeStorage() });
  const call = async (body) => (await wallet.fetch(new Request("https://x/", {
    method: "POST", body: JSON.stringify(body),
  }))).json();
  let r = await call({ op: "free_ensure", month: "2026-12", target_units: 3000 });
  assert.equal(r.units, 3000);
  r = await call({ op: "reserve", want: 1000, max_concurrent: 3 });
  assert.equal(r.units, 2000);
  r = await call({ op: "free_ensure", month: "2026-12", target_units: 3000 });
  assert.equal(r.units, 2000);
  r = await call({ op: "free_ensure", month: "2027-01", target_units: 3000 });
  assert.equal(r.units, 3000);
});

// ══ أمان: تجاوز الرصيد، كتل المحتوى، الحدّ الساعي، الكود المخصّص، المعدّل ══
test("حجزٌ أكبر من الرصيد يُرفض ولا يصير الرصيد سالبًا", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 1000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 5000 });
  assert.equal(hold.ok, false);
  assert.equal(hold.reason, "empty");
  assert.equal((await walletOp(env, "C", { op: "get" })).units, 1000);
});

test("رصيدٌ صغير يقلّص max_tokens على قدره بدل فتح نداء ضخم", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 1);                        // 8000 نقطة
  let sent = null;
  globalThis.fetch = async (url, init) => { sent = JSON.parse(init.body); return upstreamOk(); };
  const reply = await call(env, "POST", "/v1/messages", {
    headers: { "x-api-key": code, "x-device": DEVICE },
    body: { max_tokens: 16000, messages: [{ role: "user", content: "مرحبا" }] },
  });
  assert.equal(reply.status, 200, reply.text);
  assert.ok(sent.max_tokens < 16000, String(sent.max_tokens));
  assert.ok(sent.max_tokens * 5 <= 8000, String(sent.max_tokens));
});

test("دخلٌ وحده أكبر من الرصيد يُرفض قبل النداء", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 1);
  let called = false;
  globalThis.fetch = async () => { called = true; return upstreamOk(); };
  const reply = await call(env, "POST", "/v1/messages", {
    headers: { "x-api-key": code, "x-device": DEVICE },
    body: { max_tokens: 100, messages: [{ role: "user", content: "x".repeat(40000) }] },
  });
  assert.equal(reply.status, 402);
  assert.equal(called, false);
});

test("كتل الصور وdocument وtool_result تُرفض، والنص وحده يمرّ", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  globalThis.fetch = async () => upstreamOk();
  const send = (content) => call(env, "POST", "/v1/messages", {
    headers: { "x-api-key": code, "x-device": DEVICE },
    body: { max_tokens: 100, messages: [{ role: "user", content }] },
  });
  assert.equal((await send([{ type: "document",
    source: { type: "base64", media_type: "application/pdf", data: "AA" } }])).status, 400);
  assert.equal((await send([{ type: "tool_result", content: "x" }])).status, 400);
  assert.equal((await send([{ type: "image",
    source: { type: "url", url: "https://example.com/a.jpg" } }])).status, 400);
  // قرار النص-فقط: حتى صورة base64 سليمة تُرفض — من نسخة قديمة أيضًا.
  assert.equal((await send([{ type: "text", text: "مرحبا" },
    { type: "image", source: { type: "base64", media_type: "image/jpeg", data: "AA" } }])).status, 400);
  assert.equal((await send([{ type: "text", text: "مرحبا" }])).status, 200);
});

test("الحدّ الساعي لكل كود يرفض ما فوقه بـ429", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 100000 });
  const first = await walletOp(env, "C",
    { op: "reserve", want: 4000, hour_limit_units: 5000 });
  assert.equal(first.ok, true);
  const second = await walletOp(env, "C",
    { op: "reserve", want: 4000, hour_limit_units: 5000 });
  assert.equal(second.ok, false);
  assert.equal(second.reason, "hourly");
  assert.ok(second.retry_after > 0);
});

test("كودٌ مخصّص قصير يُرفض عند الإصدار", async () => {
  const env = makeEnv();
  const short = await call(env, "POST", "/admin/codes",
    { admin: true, body: { code: "VTAW-AAAA", days: 7 } });
  assert.equal(short.status, 400);
  const ok = await call(env, "POST", "/admin/codes",
    { admin: true, body: { code: "VTAW-AAAA-BBBB-CCCC", days: 7 } });
  assert.equal(ok.status, 200, ok.text);
});

test("rate limiting داخلي: إغراق /activate من IP واحد يُرفض بـ429", async () => {
  const env = makeEnv();
  let last = null;
  for (let i = 0; i < 25; i += 1) {
    last = await call(env, "POST", "/activate", {
      headers: { "cf-connecting-ip": "203.0.113.9" },
      body: { code: "VTAW-AAAA-BBBB-CCCC-DDDD", device: DEVICE },
    });
  }
  assert.equal(last.status, 429);
});

test("رمز الإصدار المحدود: كود مجاني واحد فقط، حد يومي، ومنع تكرار", async () => {
  const env = makeEnv({ ISSUE_TOKEN: "issue-token-for-tests", FREE_CODE_DAILY_CAP: "2" });
  const issue = (body, token = "issue-token-for-tests") => call(env, "POST", "/admin/codes",
    { headers: { authorization: "Bearer " + token }, body });
  // لا يفتح أي إدارة أخرى
  assert.equal((await call(env, "GET", "/admin/codes",
    { headers: { authorization: "Bearer issue-token-for-tests" } })).status, 401);
  // request_id إلزامي
  assert.equal((await issue({ tier: "free" })).status, 400);
  // محاولة تجاوز: باقة تعليمية و50 كودًا و36500 يوم وكود مخصص — كلها تُفرض مجانية
  const made = await issue({ request_id: "mos-req-1", tier: "education", count: 50,
    days: 36500, max_devices: 50, credit_minutes: 99999, code: "VTAW-AAAA-BBBB-CCCC-DDDD" });
  assert.equal(made.status, 200, made.text);
  assert.equal(made.data.codes.length, 1);
  const rec = env.LICENSES.record(made.data.codes[0]);
  assert.equal(rec.tier, "free");
  assert.equal(rec.max_devices, 1);
  assert.equal(rec.days, 365);
  assert.equal(rec.max_days, 365);
  // نفس request_id يعيد نفس الكود بلا إصدار جديد
  const dup = await issue({ request_id: "mos-req-1" });
  assert.equal(dup.data.codes[0], made.data.codes[0]);
  assert.equal(dup.data.duplicate, true);
  // الحد اليومي 2
  assert.equal((await issue({ request_id: "mos-req-2" })).status, 200);
  assert.equal((await issue({ request_id: "mos-req-3" })).status, 429);
  // رمز الإدارة الكامل لا يتأثر بالحد
  assert.equal((await call(env, "POST", "/admin/codes",
    { admin: true, body: { days: 30 } })).status, 200);
});

test("الخطة المجانية 365 يومًا ولو أرسل العميل 7 (رمز محدود وإدارة)", async () => {
  const env = makeEnv({ ISSUE_TOKEN: "issue-token-for-tests" });
  const issued = await call(env, "POST", "/admin/codes", {
    headers: { authorization: "Bearer issue-token-for-tests" },
    body: { request_id: "mos-days-7", days: 7, max_days: 7 },
  });
  assert.equal(issued.status, 200, issued.text);
  let rec = env.LICENSES.record(issued.data.codes[0]);
  assert.equal(rec.days, 365);
  assert.equal(rec.max_days, 365);
  const admin = await call(env, "POST", "/admin/codes",
    { admin: true, body: { tier: "free", days: 7, max_days: 7 } });
  rec = env.LICENSES.record(admin.data.codes[0]);
  assert.equal(rec.days, 365);
  assert.equal(rec.max_days, 365);
  assert.equal(rec.plan, "مجاني · 30 دقيقة شهريًا");
  // العقد نفسه ينتهي بعد سنة لا أسبوع
  const reply = await activate(env, admin.data.codes[0], DEVICE);
  const payload = JSON.parse(
    Buffer.from(reply.data.lease.split(".")[1], "base64url").toString());
  assert.equal(payload.expires_at - payload.issued_at, 365 * 86400);
  assert.equal(payload.max_days, 365);
});

test("كود مجاني قائم بـ7 أيام يُصحَّح عند إعادة التحقق والرصيد فعلي", async () => {
  const env = makeEnv();
  const code = await newCode(env, { tier: "free", days: 7 });
  // محاكاة سجلّ قديم صدر قبل الفرض الخادمي
  const rec = env.LICENSES.record(code);
  rec.days = 7; rec.max_days = 7;
  await env.LICENSES.put(code, JSON.stringify(rec));
  const first = await activate(env, code, DEVICE);
  assert.equal(first.status, 200, first.text);
  let payload = JSON.parse(
    Buffer.from(first.data.lease.split(".")[1], "base64url").toString());
  assert.equal(payload.expires_at - payload.issued_at, 365 * 86400);
  assert.equal(payload.managed_remaining, 30);
  // استهلاك جزء من الرصيد: العقد التالي يعكس الفعلي لا 30 ثابتة
  await walletOp(env, code, { op: "add", units: -8000 * 12 });
  const again = await call(env, "POST", "/recheck",
    { body: { code, device: DEVICE } });
  assert.equal(again.status, 200, again.text);
  payload = JSON.parse(
    Buffer.from(again.data.lease.split(".")[1], "base64url").toString());
  assert.equal(payload.managed_remaining, 18);
  const balance = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(balance.data.managed_remaining, 18);
  assert.equal(balance.data.expires_at - payload.issued_at >= 364 * 86400, true);
});

// ══ اليوم العاشر: رصيد الدقائق — تكرار/شذوذ/تجدد/خفض ═══════════════
test("تسوية مكررة بالفعلي نفسه أو لحجز مجهول لا تخصم ثانية", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  const first = await walletOp(env, "C",
    { op: "settle", id: hold.id, take: 4000, actual: 1000, counted: true });
  assert.equal(first.units, 9000);
  const again = await walletOp(env, "C",
    { op: "settle", id: hold.id, take: 4000, actual: 1000, counted: true });
  assert.equal(again.units, 9000);
  assert.equal(again.duplicate, true);
  const unknown = await walletOp(env, "C",
    { op: "settle", id: "no-such-hold", take: 4000, actual: 1000 });
  assert.equal(unknown.units, 9000);
});

test("قيم شاذة لا تسمّم المحفظة: NaN/سالب في الحجز والإضافة والتسوية", async () => {
  const env = makeEnv();
  await walletOp(env, "C", { op: "add", units: 10000 });
  assert.equal((await walletOp(env, "C", { op: "add", units: NaN })).units, 10000);
  assert.equal((await walletOp(env, "C", { op: "reserve", want: NaN })).ok, false);
  assert.equal((await walletOp(env, "C", { op: "reserve", want: -5 })).ok, false);
  const hold = await walletOp(env, "C", { op: "reserve", want: 4000 });
  const settled = await walletOp(env, "C",
    { op: "settle", id: hold.id, take: 4000, actual: NaN, counted: true });
  assert.equal(settled.units, 6000);          // الفعلي الشاذ = التقدير المحجوز
  assert.equal((await walletOp(env, "C", { op: "add", units: -999999 })).units, 0);
});

test("تجدد الشهر مع حجز جارٍ: تسوية الشهر الماضي لا تعدّل رصيد الجديد", async () => {
  const env = makeEnv();
  const call = (body) => walletOp(env, "F", body);
  await call({ op: "free_ensure", month: "2026-12", target_units: 3000 });
  const hold = await call({ op: "reserve", want: 1000 });
  let r = await call({ op: "free_ensure", month: "2027-01", target_units: 3000 });
  assert.equal(r.units, 3000);
  r = await call({ op: "settle", id: hold.id, take: 1000, actual: 200, counted: true });
  assert.equal(r.units, 3000);                // لا 3800 تضخيمًا ولا 2800 خصمًا
  // خفض الهدف داخل الشهر يطبّق الفرق فقط ولا يمحو شحنًا فوق الهدف
  await call({ op: "add", units: 500 });
  r = await call({ op: "free_ensure", month: "2027-01", target_units: 2000 });
  assert.equal(r.units, 2500);
  r = await call({ op: "free_ensure", month: "2027-01", target_units: 2000 });
  assert.equal(r.units, 2500);                // مرة واحدة
});

test("أول تسجيل شهر يحفظ رصيدًا قائمًا ولا يصفّره للهدف", async () => {
  const env = makeEnv();
  await walletOp(env, "F", { op: "add", units: 4000 });   // شحن قبل أول قراءة
  const r = await walletOp(env, "F",
    { op: "free_ensure", month: "2027-01", target_units: 3000 });
  assert.equal(r.units, 4000);
});

const idemMessages = (env, code, key) => call(env, "POST", "/v1/messages", {
  headers: { "x-api-key": code, "x-device": DEVICE,
             "x-maeen-idempotency-key": key },
  body: { max_tokens: 1000, messages: [{ role: "user", content: "مرحبا" }] },
});

test("إعادة النداء المُدار بالمفتاح نفسه: رفض صريح بلا خصم ثانٍ ولا حفظ محتوى", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  let upstream = 0;
  globalThis.fetch = async () => { upstream += 1; return upstreamOk(); };
  const first = await idemMessages(env, code, "logical-call-1");
  assert.equal(first.status, 200, first.text);
  const retry = await idemMessages(env, code, "logical-call-1");
  assert.equal(retry.status, 409, retry.text);
  assert.match(retry.text, /لم يُخصم شيء إضافي/);
  assert.equal(upstream, 1);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 78000);
  // مفتاح جديد = نداء منطقي جديد يخصم من جديد
  await idemMessages(env, code, "logical-call-2");
  assert.equal(upstream, 2);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 76000);
});

test("انقطاع بعد الإرسال ثم إعادة بالمفتاح نفسه لا يخصم التقدير مرتين", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  let upstream = 0;
  globalThis.fetch = async () => { upstream += 1; throw new Error("down"); };
  assert.equal((await idemMessages(env, code, "logical-call-x")).status, 502);
  assert.equal((await idemMessages(env, code, "logical-call-x")).status, 409);
  assert.equal(upstream, 1);
  assert.equal((await walletOp(env, code, { op: "get" })).units, 80000 - 5003);
});

test("مفتاح جارٍ يُرفض مؤقتًا ومفتاح عالق لا يُعاد تنفيذه", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  let upstream = 0;
  globalThis.fetch = async () => { upstream += 1; return upstreamOk(); };
  await walletOp(env, code, { op: "reserve", want: 1000, idem: "pending-key-1" });
  assert.equal((await idemMessages(env, code, "pending-key-1")).status, 429);
  now += 11 * 60 * 1000;                       // صار عالقًا
  assert.equal((await idemMessages(env, code, "pending-key-1")).status, 409);
  assert.equal(upstream, 0);
});

test("شحن مكرر بـrequest_id لا يتضاعف، وتصحيح سالب يقف عند صفر", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  const topup = (minutes, request_id) => call(env, "POST", "/admin/topup",
    { admin: true, body: { code, minutes, request_id } });
  let r = await topup(5, "topup-req-1");
  assert.equal(r.data.credit_minutes, 15);
  r = await topup(5, "topup-req-1");
  assert.equal(r.data.credit_minutes, 15);
  assert.equal(r.data.duplicate, true);
  r = await topup(-1000, "topup-req-2");
  assert.equal(r.data.credit_minutes, 0);
});

test("إصدار برصيد شاذ يُرفض، وشحن مجانية قبل أول قراءة يبقى", async () => {
  const env = makeEnv();
  const bad = await call(env, "POST", "/admin/codes",
    { admin: true, body: { managed: true, tier: "managed", credit_minutes: -5 } });
  assert.equal(bad.status, 400);
  const code = await newCode(env, { tier: "free" });
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  await call(env, "POST", "/admin/topup",
    { admin: true, body: { code, minutes: 10, request_id: "free-topup-1" } });
  const balance = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(balance.data.credit_minutes, 40);
});

test("حذف كود وإعادة إصداره بالاسم نفسه لا يرث رصيدًا", async () => {
  const env = makeEnv();
  const custom = "VTAW-AAAA-BBBB-CCCC-DDDD";
  await call(env, "POST", "/admin/codes", { admin: true,
    body: { code: custom, managed: true, tier: "managed", credit_minutes: 50 } });
  await call(env, "POST", "/admin/delete", { admin: true, body: { code: custom } });
  await call(env, "POST", "/admin/codes", { admin: true,
    body: { code: custom, managed: true, tier: "managed", credit_minutes: 5 } });
  assert.equal((await walletOp(env, custom, { op: "get" })).units, 5 * 8000);
});

test("ترقية تمنح الهدف وخفض يقيّد فورًا وخفض للمجانية يصفّر ويجدّد", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  const tier = (t, extra = {}) => call(env, "POST", "/admin/tier",
    { admin: true, body: { code, tier: t, ...extra } });
  let r = await tier("education");
  assert.equal(r.data.credit_minutes, 1800);
  r = await tier("managed");
  assert.equal(r.data.credit_minutes, 600);
  r = await tier("free");
  assert.equal(r.data.credit_minutes, 30);
  const balance = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(balance.data.credit_minutes, 30);
  assert.equal(balance.data.tier, "free");
  r = await tier("solo");
  assert.equal(r.data.credit_minutes, 30);     // مجمّد لا محذوف
  const denied = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(denied.status, 403);
  r = await tier("managed");
  assert.equal(r.data.credit_minutes, 600);
});

test("خفض للمجانية يفكّ أجهزة فوق حدّها فلا تستهلك رصيدها", async () => {
  const env = makeEnv();
  const code = await newCode(env,
    { tier: "education", max_devices: 5, credit_minutes: 100 });
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  await call(env, "POST", "/activate", { body: { code, device: OTHER } });
  await call(env, "POST", "/admin/tier",
    { admin: true, body: { code, tier: "free" } });
  const other = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": OTHER } });
  assert.equal(other.status, 403);
  const mine = await call(env, "GET", "/managed/balance",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(mine.data.credit_minutes, 30);
});

test("سجل الاستهلاك يطبّق تجدد الشهر قبل عرض الرصيد", async () => {
  const env = makeEnv();
  const code = await newCode(env, { tier: "free" });
  await call(env, "POST", "/activate", { body: { code, device: DEVICE } });
  await walletOp(env, code, { op: "add", units: -30 * 8000 });
  now += 20 * 86400000;                        // شهر ميلادي جديد (UTC)
  const usage = await call(env, "GET", "/managed/usage",
    { headers: { "x-api-key": code, "x-device": DEVICE } });
  assert.equal(usage.data.credit_minutes, 30);
});

test("رصيد كسره طويل يُعرض مقربًا للأسفل لا مضخّمًا", async () => {
  const env = makeEnv();
  const code = await managedCode(env, 10);
  globalThis.fetch = async () => upstreamOk({ input_tokens: 8, output_tokens: 0 });
  const reply = await messages(env, code);
  assert.equal(reply.headers.get("x-maeen-credit-minutes"), "9.99");
});

// D-450: حدّا رصيد 10/5 وبريد webhook بسرّ مشترك، بلا نداء معالجة.
test("تنبيه رصيد: تحذير عند 10 وحرج عند 5 مرة يوميًا لكل نوع", async () => {
  const env = makeEnv();
  await walletOp(env, "__global__", { op: "g_set_balance", balance_usd: 9.9 });
  let r = await walletOp(env, "__global__", { op: "g_record", usd: 0,
    month: "2026-12", day: "2026-12-30",
    balance_warn_usd: 10, balance_critical_usd: 5, monthly_cap_usd: 0 });
  assert.deepEqual(r.alerts.map((a) => [a.kind, a.threshold_usd]),
    [["balance_warn", 10]]);
  r = await walletOp(env, "__global__", { op: "g_record", usd: 0,
    month: "2026-12", day: "2026-12-30",
    balance_warn_usd: 10, balance_critical_usd: 5, monthly_cap_usd: 0 });
  assert.equal(r.alerts.length, 1);  // بلا تأكيد تسليم يُعاد في النداء التالي
  await walletOp(env, "__global__",
    { op: "g_alerts_sent", keys: ["balance_warn"], day: "2026-12-30" });
  r = await walletOp(env, "__global__", { op: "g_record", usd: 0,
    month: "2026-12", day: "2026-12-30",
    balance_warn_usd: 10, balance_critical_usd: 5, monthly_cap_usd: 0 });
  assert.deepEqual(r.alerts, []);  // dedupe بعد التسليم المؤكد فقط
  await walletOp(env, "__global__", { op: "g_set_balance", balance_usd: 4.76 });
  r = await walletOp(env, "__global__", { op: "g_record", usd: 0,
    month: "2026-12", day: "2026-12-30",
    balance_warn_usd: 10, balance_critical_usd: 5, monthly_cap_usd: 0 });
  assert.deepEqual(r.alerts.map((a) => [a.kind, a.balance_usd, a.threshold_usd]),
    [["balance_critical", 4.76, 5]]);
});

test("test-alert يرسل بريد Cloudflare مباشرًا وwebhook اختياريًا ويفشل بلا قناة", async () => {
  let mail = null;
  const env = makeEnv({ EMAIL: { send: async (m) => { mail = m; return { messageId: "m1" }; } },
                        ALERT_WEBHOOK_URL: "https://mos.test/api/v1/webhooks/balance-alert",
                        ALERT_WEBHOOK_SECRET: "shared-test-secret" });
  await walletOp(env, "__global__", { op: "g_set_balance", balance_usd: 24.76 });
  let sent = null;
  globalThis.fetch = async (url, init) => {
    sent = { url, headers: init.headers, body: JSON.parse(init.body) };
    return new Response(JSON.stringify({ ok: true }), { status: 200 });
  };
  const ok = await call(env, "POST", "/admin/test-alert", { admin: true, body: {} });
  assert.equal(ok.status, 200, ok.text);
  assert.equal(sent.headers["x-alert-secret"], "shared-test-secret");
  assert.equal(sent.body.kind, "test");
  assert.equal(sent.body.balance_usd, 24.76);
  assert.equal(mail.to, "hello@getmaeen.com");
  assert.equal(mail.from.email, "alerts@mail.getmaeen.com");
  assert.match(mail.text, /24\.76/);

  const bare = makeEnv({});
  const denied = await call(bare, "POST", "/admin/test-alert", { admin: true, body: {} });
  assert.equal(denied.status, 400);
});
