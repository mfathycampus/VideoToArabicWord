/**
 * خادم التفعيل — Cloudflare Worker.
 *
 * وظيفته ثلاث: يحفظ الأكواد، ويربط كل كود بأول جهاز يفعّله، ويوقّع
 * «عقدًا» بوقتٍ **من الخادم** لا من جهاز المستخدم. وبه وحده يصير
 * الإلغاء ممكنًا بعد التوزيع.
 *
 * النشر:
 *   npm i -g wrangler && wrangler login
 *   wrangler kv namespace create LICENSES      # ثم ضع المعرّف في wrangler.toml
 *   wrangler secret put LICENSE_PRIVATE_KEY    # محتوى license_private.key
 *   wrangler secret put ADMIN_TOKEN            # كلمة سرّ لأوامر الإدارة
 *   wrangler secret put ISSUE_TOKEN            # رمز محدود: إصدار كود مجاني واحد فقط (Marketing OS)
 *   wrangler deploy
 *
 * المسارات:
 *   POST /activate       {code, device}  → {lease}
 *   POST /recheck        {code, device}  → {lease}
 *   POST /admin/codes    {code, days, ...}            (Bearer ADMIN_TOKEN)
 *   POST /admin/revoke   {code}                       (Bearer ADMIN_TOKEN)
 *   POST /admin/reset-device {code}                   (Bearer ADMIN_TOKEN)
 *   POST /admin/topup    {code, minutes}              (Bearer ADMIN_TOKEN)
 *   POST /admin/config   {units_per_minute, price_in, price_out, usd_sar}
 *   POST /admin/managed-switch {enabled}              (Bearer ADMIN_TOKEN)
 *   POST /v1/messages    (x-api-key = الكود، x-device)  ← الخدمة المُدارة
 *   GET  /managed/balance (x-api-key = الكود، x-device)  ← الرصيد بلا استهلاك
 *   GET  /admin/codes                                  (Bearer ADMIN_TOKEN)
 *   POST /stats        {code, device, stats}  ← أعداد استخدام مجمّعة من التطبيق
 *
 * التخزين (KV ``LICENSES``):
 *   <الكود>                  سجلّ الترخيص. يكتبه المشرف، والتطبيق **مرّة واحدة**
 *                            لكل جهاز جديد يُربط — لا عند إعادة التحقّق.
 *   usage:<الكود>:<الجهاز>   إحصاءات جهاز واحد. يكتبها ``/stats`` وحدها (1.22.4).
 *
 * حالة الترخيص المتغيّرة (1.22.6) — الأجهزة المربوطة، بدء المدّة، الإلغاء،
 * التصفير — مصدرها الكائن الدائم للكود (``Wallet``، مفتاح ``lic``): قراءتها
 * وتعديلها هناك ذرّيان. نسختها في سجلّ KV **مرآة** لصفحة الإدارة تُكتب من
 * الكائن، ولا يُبنى عليها قرار ما دامت المحفظة مربوطة.
 */

const PREFIX = "VTAW1";

// ── صفحة الإدارة ──────────────────────────────────────────────────────
// صفحة واحدة بلا أي اعتماد خارجي: تُحمَّل من الخادم نفسه وتعمل على
// الجوال. رمز الإدارة يبقى في متصفّحك وحده (localStorage) ويُرسَل
// ترويسةً مع كل نداء — لا يُخزَّن على الخادم ولا يظهر في العنوان.
const ADMIN_PAGE = `<!doctype html>
<html lang="ar" dir="rtl"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>أكواد التفعيل — معين</title>
<style>
:root{--bg:#f6f7f6;--card:#fff;--ink:#12211f;--muted:#5d6b68;--line:#dfe5e3;
      --brand:#0b2e2a;--ok:#1c7c54;--warn:#a8630b;--bad:#a52222}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
     font:15px/1.7 "Segoe UI",system-ui,sans-serif;padding:16px}
h1{font-size:20px;margin:0 0 4px}
p.sub{margin:0 0 20px;color:var(--muted)}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
      padding:16px;margin-bottom:16px;max-width:1000px}
label{display:block;font-size:13px;color:var(--muted);margin-bottom:4px}
input,select{width:100%;padding:9px 10px;border:1px solid var(--line);
             border-radius:8px;font:inherit;background:#fff;color:inherit}
.row{display:flex;gap:12px;flex-wrap:wrap}
.row>div{flex:1 1 150px}
button{background:var(--brand);color:#fff;border:0;border-radius:8px;
       padding:10px 18px;font:inherit;cursor:pointer}
button.ghost{background:#fff;color:var(--brand);border:1px solid var(--line)}
button.danger{background:#fff;color:var(--bad);border:1px solid var(--line)}
button:disabled{opacity:.5;cursor:default}
table{width:100%;border-collapse:collapse;font-size:14px}
.stats{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-bottom:14px}
.stat{border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.stat b{display:block;font-size:20px;color:var(--brand)}
.stat span{font-size:12px;color:var(--muted)}
th,td{padding:8px 6px;border-bottom:1px solid var(--line);text-align:right}
th{color:var(--muted);font-weight:600;font-size:13px}
code{font-family:ui-monospace,Consolas,monospace;font-size:14px}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px}
.p-new{background:#eef3f1;color:var(--muted)}
.p-active{background:#e6f4ec;color:var(--ok)}
.p-expired{background:#fdf1e3;color:var(--warn)}
.p-revoked{background:#fbeaea;color:var(--bad)}
.msg{margin-top:10px;font-size:14px}
.out{background:#0b2e2a;color:#e8f3ef;border-radius:8px;padding:12px;
     margin-top:12px;font-family:ui-monospace,Consolas,monospace;
     white-space:pre-wrap;display:none}
</style></head><body>

<h1>أكواد التفعيل</h1>
<p class="sub">معين — لوحة إصدار الأكواد ومتابعتها.</p>

<div class="card" id="auth">
  <label for="token">رمز الإدارة</label>
  <div class="row">
    <div style="flex:3 1 260px"><input id="token" type="password"
      placeholder="ADMIN_TOKEN" autocomplete="current-password"></div>
    <div style="flex:0 0 auto"><button onclick="saveToken()">دخول</button></div>
  </div>
  <div class="msg" id="authMsg"></div>
</div>

<div class="card" id="maker" style="display:none">
  <div class="row">
    <div>
      <label for="plan">الخطة</label>
      <select id="plan" onchange="planTouched = true; planChanged()">
        <option value="7">تجربة أسبوع</option>
        <option value="30">شهر</option>
        <option value="90">ثلاثة أشهر</option>
        <option value="365">سنة</option>
        <option value="custom">مدّة مخصّصة…</option>
        <option value="date">حتى تاريخ…</option>
      </select>
    </div>
    <div>
      <label for="tier">الباقة</label>
      <select id="tier" onchange="tierChanged()">
        <option value="trial|1">تجربة</option>
        <option value="solo|2" selected>الأساسية – جهازان وبطاقات</option>
        <option value="team|5">مفتاحك – فريق</option>
        <option value="managed|2">الذكاء الاصطناعي – جهازان و600 دقيقة</option>
        <option value="free|1">مجاني – كل الخصائص و30 دقيقة شهريًا وجهاز</option>
        <option value="education|5">التعليمية والفرق – SCORM وسجّلني و1800 دقيقة و5 أجهزة</option>
      </select>
    </div>
    <div>
      <label for="devices">عدد الأجهزة</label>
      <input id="devices" type="number" min="1" max="50" value="2">
    </div>
    <div id="creditBox" style="display:none">
      <label for="credit">الرصيد المبدئي (دقائق)</label>
      <input id="credit" type="number" min="0" value="300">
    </div>
    <div id="daysBox" style="display:none">
      <label for="days">عدد الأيام</label>
      <input id="days" type="number" min="1" value="14">
    </div>
    <div id="dateBox" style="display:none">
      <label for="until">تاريخ الانتهاء</label>
      <input id="until" type="date">
    </div>
    <div>
      <label for="count">عدد الأكواد</label>
      <input id="count" type="number" min="1" max="50" value="1">
    </div>
    <div>
      <label for="note">ملاحظة (اختياري)</label>
      <input id="note" placeholder="اسم المعلّم أو المدرسة">
    </div>
  </div>
  <div style="margin-top:14px">
    <button onclick="createCodes()" id="makeBtn">إصدار</button>
    <button class="ghost" onclick="loadCodes()">تحديث القائمة</button>
  </div>
  <div class="out" id="out"></div>
</div>

<div class="card" id="costCard" style="display:none">
  <div class="msg" id="costSummary" style="margin:0 0 12px"></div>
  <div class="row">
    <div><label for="cfgUpm">نقطة لكل دقيقة</label>
      <input id="cfgUpm" type="number" min="1"></div>
    <div><label for="cfgIn">معامل الدخل (لكل مليون رمز)</label>
      <input id="cfgIn" type="number" step="0.01" min="0.01"></div>
    <div><label for="cfgOut">معامل الخرج (لكل مليون رمز)</label>
      <input id="cfgOut" type="number" step="0.01" min="0.01"></div>
    <div><label for="cfgFx">معامل التحويل</label>
      <input id="cfgFx" type="number" step="0.01" min="0.01"></div>
  </div>
  <div class="row" style="margin-top:10px">
    <div><label for="cfgCap">السقف الشهري (0 = بلا سقف)</label>
      <input id="cfgCap" type="number" step="1" min="0"></div>
    <div><label for="cfgAlertWarn">تنبيه رصيد المعالجة ($)</label>
      <input id="cfgAlertWarn" type="number" step="0.5" min="0"></div>
    <div><label for="cfgAlertCritical">تنبيه حرج للرصيد ($)</label>
      <input id="cfgAlertCritical" type="number" step="0.5" min="0"></div>
    <div><label for="cfgBal">رصيد المعالجة الآن</label>
      <input id="cfgBal" type="number" step="0.01" min="0" placeholder="اتركه فارغًا لعدم التتبّع"></div>
    <div><label for="cfgAnom">استهلاك شاذّ (دقائق/ساعة لكود)</label>
      <input id="cfgAnom" type="number" step="1" min="0"></div>
  </div>
  <div style="margin-top:12px">
    <button onclick="saveConfig()">حفظ</button>
    <button class="ghost" onclick="testAlert()">اختبار التنبيه</button>
  </div>
  <div class="msg" id="cfgMsg"></div>
</div>

<div class="card" id="listCard" style="display:none">
  <div class="msg" id="managedBar" style="margin:0 0 10px"></div>
  <table id="table"><thead><tr>
    <th>الكود</th><th>الخطة</th><th>المدّة</th><th>الحالة</th>
    <th>الأجهزة</th><th>الرصيد</th><th>الاستهلاك</th><th>فُعِّل في</th><th>ينتهي</th><th>ملاحظة</th><th></th>
  </tr></thead><tbody id="rows"></tbody></table>
  <div class="msg" id="listMsg"></div>
</div>

<div class="card" id="logCard" style="display:none">
  <h2 style="font-size:17px;margin:0 0 6px">سجلّ العمليات</h2>
  <p class="sub" style="margin:0 0 12px">آخر ما نُفّذ من هذه الصفحة: إصدار، إضافة دقائق، تصفير، إلغاء، إعدادات.</p>
  <div style="overflow-x:auto"><table><thead><tr>
    <th>الوقت</th><th>العملية</th><th>الكود</th><th>التفصيل</th>
  </tr></thead><tbody id="logRows"></tbody></table></div>
</div>

<div class="card" id="usageCard" style="display:none">
  <h2 style="font-size:17px;margin:0 0 6px">إحصاءات الاستخدام</h2>
  <p class="sub" style="margin:0 0 12px">أعداد مجمّعة يرسلها التطبيق من كل جهاز —
    بلا أسماء ملفات ولا نصوص. تظهر بعد أول مهمّة على الإصدار 1.15 أو أحدث.</p>
  <div class="stats" id="usageTotals"></div>
  <div style="overflow-x:auto"><table><thead><tr>
    <th>المستخدم</th><th>الأجهزة</th><th>المهام</th><th>المكتملة</th><th>النجاح</th>
    <th>ساعات الفيديو</th><th>متوسط الجودة</th><th>هذا الشهر</th><th>تسجيلات الشاشة</th>
    <th>الصياغة/المرئي/التعليمية</th><th>آخر مهمة</th><th>آخر إبلاغ</th><th>الإصدار</th>
  </tr></thead><tbody id="usageRows"></tbody></table></div>
</div>

<script>
const fmt = (t) => t ? new Date(t * 1000).toLocaleDateString("ar-EG",
  {year:"numeric",month:"short",day:"numeric"}) : "—";
const token = () => localStorage.getItem("vtaw_admin") || "";

// 1.22.4: كل قيمة تدخل innerHTML تمرّ من هنا. الملاحظة والخطة يكتبهما المشرف،
// لكن app_version يأتي من جهاز العميل — ورمز الإدارة يسكن هذه الصفحة.
// (لا علامات اقتباس مائلة في تعليقات هذا السكربت: هو داخل قالبٍ نصّي.)
const ESC = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"};
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ESC[ch]);

async function api(path, payload) {
  const options = {
    method: payload ? "POST" : "GET",
    headers: {"authorization": "Bearer " + token(),
              "content-type": "application/json"},
  };
  if (payload) options.body = JSON.stringify(payload);
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || ("خطأ " + response.status));
  return data;
}

function saveToken() {
  localStorage.setItem("vtaw_admin", document.getElementById("token").value.trim());
  loadCodes();
}

let planTouched = false;

function tierChanged() {
  const [kind, devices] = document.getElementById("tier").value.split("|");
  document.getElementById("devices").value = devices;
  document.getElementById("creditBox").style.display = (kind === "managed" || kind === "free" || kind === "education") ? "" : "none";
  if (kind === "free") document.getElementById("credit").value = 30;
  if (kind === "managed") document.getElementById("credit").value = 600;
  if (kind === "education") document.getElementById("credit").value = 1800;
  // الرصيد هو الحدّ، فالكود المُدار طويل الصلاحية افتراضيًا — لكن إن اختار
  // المشرف مدةً بنفسه (تجربة أسبوع مثلًا) فلا نُغيّرها عليه.
  if (kind === "free" || (kind === "managed" && !planTouched)) {
    document.getElementById("plan").value = "365";
    planChanged();
  }
}

function tierName() {
  const select = document.getElementById("tier");
  return select.options[select.selectedIndex].text;
}

function planChanged() {
  const plan = document.getElementById("plan").value;
  document.getElementById("daysBox").style.display = plan === "custom" ? "" : "none";
  document.getElementById("dateBox").style.display = plan === "date" ? "" : "none";
}

function chosenDays() {
  const plan = document.getElementById("plan").value;
  if (plan === "custom") return Math.max(1, +document.getElementById("days").value || 1);
  if (plan === "date") {
    const until = document.getElementById("until").value;
    if (!until) throw new Error("اختر تاريخ الانتهاء.");
    const days = Math.ceil((new Date(until + "T23:59:59") - Date.now()) / 86400000);
    if (days < 1) throw new Error("التاريخ يجب أن يكون في المستقبل.");
    return days;
  }
  return +plan;
}

function planLabel(days) {
  if (days === 7) return "تجربة أسبوع";
  if (days === 30) return "شهر";
  if (days === 90) return "ثلاثة أشهر";
  if (days === 365) return "سنة";
  return days + " يومًا";
}

async function createCodes() {
  const button = document.getElementById("makeBtn");
  const out = document.getElementById("out");
  try {
    const days = chosenDays();
    button.disabled = true; button.textContent = "جارٍ الإصدار…";
    const data = await api("/admin/codes", {
      days, max_days: days, count: +document.getElementById("count").value || 1,
      plan: tierName() + " · " + planLabel(days),
      max_devices: Math.max(1, +document.getElementById("devices").value || 1),
      managed: ["managed","free","education"].includes(document.getElementById("tier").value.split("|")[0]),
      tier: document.getElementById("tier").value.split("|")[0],
      credit_minutes: +document.getElementById("credit").value || 0,
      note: document.getElementById("note").value.trim(),
    });
    out.style.display = "block";
    out.textContent = data.codes.join("\\n");
    await loadCodes();
  } catch (err) {
    out.style.display = "block";
    out.textContent = "تعذّر الإصدار: " + err.message;
  } finally {
    button.disabled = false; button.textContent = "إصدار";
  }
}

function statusOf(row) {
  const now = Date.now() / 1000;
  if (row.revoked) return ["ملغى", "p-revoked"];
  if (!row.activated_at) return ["لم يُفعَّل", "p-new"];
  if (now > row.activated_at + row.days * 86400) return ["منتهٍ", "p-expired"];
  return ["فعّال", "p-active"];
}

function usageOf(row) {
  // يجمع ما أبلغت به أجهزة الكود كلها في سطر واحد.
  const devices = Object.values(row.usage || {});
  const sum = {devices: devices.length, jobs_total: 0, completed: 0, failed: 0,
               video_minutes: 0, this_month_jobs: 0, recordings: 0,
               q_sum: 0, q_n: 0, rewrite: 0, vision: 0, study: 0,
               last_job_day: "", reported_at: 0, app_version: ""};
  for (const d of devices) {
    for (const k of ["jobs_total", "completed", "failed", "video_minutes",
                     "this_month_jobs", "recordings"]) sum[k] += +d[k] || 0;
    if (d.average_quality !== null && d.average_quality !== undefined && d.completed) {
      sum.q_sum += d.average_quality * d.completed; sum.q_n += d.completed;
    }
    const f = d.features || {};
    sum.rewrite += +f.rewrite || 0; sum.vision += +f.vision || 0; sum.study += +f.study || 0;
    if ((d.last_job_day || "") > sum.last_job_day) sum.last_job_day = d.last_job_day;
    if ((d.reported_at || 0) > sum.reported_at) {
      sum.reported_at = d.reported_at; sum.app_version = d.app_version || "";
    }
  }
  return sum;
}

function renderUsage(rows, totals) {
  const card = document.getElementById("usageCard");
  card.style.display = "";
  const pct = (a, b) => b ? Math.round(100 * a / b) + "٪" : "—";
  const tiles = [
    [totals.users || 0, "مستخدمون أبلغوا"],
    [totals.active_30d || 0, "نشطون آخر 30 يومًا"],
    [totals.jobs_total || 0, "مهام"],
    [totals.completed || 0, "مستندات مكتملة"],
    [pct(totals.completed || 0, (totals.completed || 0) + (totals.failed || 0)), "نسبة النجاح"],
    [((totals.video_minutes || 0) / 60).toFixed(1), "ساعات فيديو معالجة"],
    [totals.average_quality ?? "—", "متوسط الجودة"],
    [totals.this_month_jobs || 0, "مهام هذا الشهر"],
    [totals.recordings || 0, "تسجيلات شاشة"],
    [totals.questions || 0, "أسئلة مولّدة"],
  ];
  document.getElementById("usageTotals").innerHTML = tiles.map(([v, l]) =>
    \`<div class="stat"><b>\${esc(v)}</b><span>\${esc(l)}</span></div>\`).join("");
  const used = rows.map((row) => [row, usageOf(row)]).filter(([, u]) => u.devices)
    .sort((a, b) => b[1].jobs_total - a[1].jobs_total);
  document.getElementById("usageRows").innerHTML = used.length ? used.map(([row, u]) => \`<tr>
      <td>\${row.note ? esc(row.note) : "<code>" + esc(row.code) + "</code>"}</td>
      <td>\${u.devices}</td><td>\${u.jobs_total}</td><td>\${u.completed}</td>
      <td>\${pct(u.completed, u.completed + u.failed)}</td>
      <td>\${(u.video_minutes / 60).toFixed(1)}</td>
      <td>\${u.q_n ? (u.q_sum / u.q_n).toFixed(1) : "—"}</td>
      <td>\${u.this_month_jobs}</td><td>\${u.recordings}</td>
      <td>\${u.rewrite} / \${u.vision} / \${u.study}</td>
      <td>\${esc(u.last_job_day || "—")}</td><td>\${esc(fmt(u.reported_at))}</td><td>\${esc(u.app_version || "—")}</td>
    </tr>\`).join("")
    : '<tr><td colspan="13">لم يُبلغ أي جهاز بعد.</td></tr>';
}

async function loadCodes() {
  const auth = document.getElementById("auth");
  const message = document.getElementById("authMsg");
  try {
    const data = await api("/admin/codes");
    auth.style.display = "none";
    document.getElementById("maker").style.display = "";
    document.getElementById("listCard").style.display = "";
    const rows = data.codes.sort((a, b) => (b.created_at || 0) - (a.created_at || 0));
    document.getElementById("rows").innerHTML = rows.map((row) => {
      const [label, css] = statusOf(row);
      const ends = row.activated_at ? fmt(row.activated_at + row.days * 86400) : "—";
      const code = esc(row.code);
      return \`<tr>
        <td><code>\${code}</code></td>
        <td>\${esc(row.plan || "—")}</td>
        <td>\${esc(row.days)} يومًا</td>
        <td><span class="pill \${css}">\${label}</span></td>
        <td>\${deviceList(row).length}/\${esc(row.max_devices || 1)}</td>
        <td>\${row.managed ? (esc(row.credit_minutes ?? "؟") + " د") : "—"}</td>
        <td>\${row.managed ? (esc(row.calls || 0) + " نداء · " + esc(row.cost_sar || 0) + " وحدة") : "—"}</td>
        <td>\${esc(fmt(row.activated_at))}</td>
        <td>\${esc(ends)}</td>
        <td>\${esc(row.note || "")}</td>
        <td>
          <button class="ghost" data-act="copy" data-code="\${code}">نسخ</button>
          \${row.managed ?
            \`<button class="ghost" data-act="topup" data-code="\${code}">إضافة دقائق</button>
             <button class="ghost" data-act="calibrate" data-code="\${code}"
               data-units="\${esc(+row.units_used || 0)}" data-cost="\${esc(+row.cost_sar || 0)}">معايرة</button>\` : ""}
          \${deviceList(row).length ?
            \`<button class="ghost" data-act="reset" data-code="\${code}">تصفير الجهاز</button>\` : ""}
          \${row.revoked ? "" :
            \`<button class="danger" data-act="revoke" data-code="\${code}">إلغاء</button>\`}
        </td></tr>\`;
    }).join("");
    renderUsage(rows, data.usage_totals || {});
    loadLog();
    document.getElementById("costCard").style.display = data.managed_ready ? "" : "none";
    if (data.config) {
      const totals = data.totals || {};
      const perMinute = totals.minutes_used > 0
        ? (totals.cost_sar / totals.minutes_used).toFixed(3) : null;
      document.getElementById("costSummary").textContent =
        "المستهلك: " + (totals.calls || 0) + " نداء · " + (totals.in_tokens || 0) +
        " رمز دخل · " + (totals.out_tokens || 0) + " رمز خرج" +
        " · أرصدة العملاء المتبقية: " + (totals.balance_minutes || 0) + " دقيقة";
      const spend = data.spend || {};
      document.getElementById("costSummary").textContent +=
        (spend.balance_usd === null || spend.balance_usd === undefined ? ""
          : " · رصيد المعالجة المتبقي ≈ " + spend.balance_usd.toFixed(2)) +
        (data.alerts_configured ? " · التنبيهات: مفعّلة" : " · التنبيهات: غير مضبوطة");
      const balInput = document.getElementById("cfgBal");
      if (document.activeElement !== balInput) {
        balInput.value = spend.balance_usd === null || spend.balance_usd === undefined
          ? "" : spend.balance_usd.toFixed(2);
      }
      const fields = {cfgUpm: "units_per_minute", cfgIn: "price_in",
                      cfgOut: "price_out", cfgFx: "usd_sar",
                      cfgCap: "monthly_cap_usd", cfgAlertWarn: "balance_warn_usd",
                      cfgAlertCritical: "balance_critical_usd",
                      cfgAnom: "anomaly_minutes_per_hour"};
      for (const id in fields) {
        const input = document.getElementById(id);
        if (document.activeElement !== input) input.value = data.config[fields[id]];
      }
    }
    document.getElementById("managedBar").innerHTML = data.managed_ready
      ? ("الخدمة المُدارة: " + (data.managed_enabled ? "تعمل" : "متوقفة") +
         ' <button class="ghost" onclick="switchManaged(' + (!data.managed_enabled) + ')">' +
         (data.managed_enabled ? "إيقاف طارئ" : "تشغيل") + "</button>")
      : "الخدمة المُدارة: غير مهيّأة بعد (ينقصها مفتاح المعالجة أو المحفظة).";
    document.getElementById("listMsg").textContent =
      rows.length ? "" : "لا أكواد بعد.";
  } catch (err) {
    auth.style.display = "";
    message.textContent = token()
      ? err.message
      : "اكتب رمز الإدارة ثم اضغط دخول.";
  }
}

const ACTIONS = {"codes": "إصدار", "topup": "إضافة دقائق", "revoke": "إلغاء",
  "reset-device": "تصفير", "delete": "حذف", "config": "إعدادات", "managed-switch": "تشغيل/إيقاف"};

async function loadLog() {
  try {
    const data = await api("/admin/log?limit=50");
    const card = document.getElementById("logCard");
    card.style.display = "";
    const when = (t) => new Date(t * 1000).toLocaleString("ar-EG",
      {year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit"});
    document.getElementById("logRows").innerHTML = (data.log || []).length
      ? data.log.map((e) => "<tr><td>" + esc(when(e.t)) + "</td><td>"
          + esc(ACTIONS[e.action] || e.action) + "</td><td><code>" + esc(e.code || "—")
          + "</code></td><td>" + esc(e.detail || "") + "</td></tr>").join("")
      : '<tr><td colspan="4">لا عمليات مسجّلة بعد.</td></tr>';
  } catch (err) { /* السجلّ إضافة: فشله لا يوقف الصفحة */ }
}

async function testAlert() {
  const message = document.getElementById("cfgMsg");
  try { await api("/admin/test-alert", {}); message.textContent = "أُرسل تنبيه تجريبي (بريد/جوال بحسب الإعداد)."; }
  catch (err) { message.textContent = err.message; }
}

async function saveConfig() {
  const message = document.getElementById("cfgMsg");
  try {
    await api("/admin/config", {
      units_per_minute: +document.getElementById("cfgUpm").value,
      price_in: +document.getElementById("cfgIn").value,
      price_out: +document.getElementById("cfgOut").value,
      usd_sar: +document.getElementById("cfgFx").value,
      monthly_cap_usd: +document.getElementById("cfgCap").value || 0,
      balance_warn_usd: +document.getElementById("cfgAlertWarn").value || 0,
      balance_critical_usd: +document.getElementById("cfgAlertCritical").value || 0,
      anomaly_minutes_per_hour: +document.getElementById("cfgAnom").value || 0,
      balance_usd: document.getElementById("cfgBal").value,
    });
    message.textContent = "حُفظت الإعدادات.";
  } catch (err) { message.textContent = err.message; }
  loadCodes();
}

async function calibrate(code, unitsUsed, cost) {
  if (!unitsUsed) {
    alert("لا استهلاك على هذا الكود بعد. عالج به فيديو معروف المدّة أولًا.");
    return;
  }
  const minutes = +prompt("كم دقيقة فيديو عولجت بهذا الكود؟");
  if (!minutes || minutes <= 0) return;
  const upm = Math.ceil(unitsUsed / minutes);
  if (!confirm("استُهلك " + unitsUsed + " نقطة لـ" + minutes + " دقيقة، أي " + upm +
               " نقطة للدقيقة.\\nمؤشر الاستهلاك ≈ " + (cost / minutes).toFixed(3) +
               " وحدة لكل دقيقة فيديو.\\nتطبيق " + upm + " نقطة للدقيقة؟ " +
               "(تنبيه: أرصدة العملاء الحالية ستُعرض بالوحدة الجديدة)")) return;
  try { await api("/admin/config", {units_per_minute: upm}); }
  catch (err) { alert(err.message); }
  loadCodes();
}

async function topup(code) {
  const text = prompt("كم دقيقة تُضاف إلى " + code + "؟ (سالب للخصم)", "300");
  if (!text) return;
  try { await api("/admin/topup", {code, minutes: +text,
    request_id: (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()))}); }
  catch (err) { alert(err.message); }
  loadCodes();
}

async function switchManaged(on) {
  if (!on && !confirm("إيقاف الخدمة المُدارة لكل العملاء فورًا؟")) return;
  try { await api("/admin/managed-switch", {enabled: on}); }
  catch (err) { alert(err.message); }
  loadCodes();
}

const deviceList = (row) => row.devices || (row.device ? [row.device] : []);

async function resetDevice(code) {
  if (!confirm("تصفير أجهزة " + code + "؟ يستطيع العميل تفعيله على جهاز جديد، " +
               "والمدّة لا تبدأ من جديد.")) return;
  try { await api("/admin/reset-device", {code}); }
  catch (err) { alert(err.message); }
  loadCodes();
}

async function copyCode(code) {
  try { await navigator.clipboard.writeText(code); } catch (err) {}
}

async function revoke(code) {
  if (!confirm("إلغاء " + code + "؟ يتوقّف عند أوّل إعادة تحقّق.")) return;
  await api("/admin/revoke", {code});
  loadCodes();
}

// مستمع واحد لأزرار الجدول: الكود يُقرأ من data-code نصًّا، ولا يُركَّب
// أبدًا داخل شيفرة onclick — هناك يكفي حرفٌ واحد ليصير الكود أمرًا.
document.getElementById("rows").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-act]");
  if (!button) return;
  const code = button.dataset.code;
  const act = button.dataset.act;
  if (act === "copy") copyCode(code);
  else if (act === "topup") topup(code);
  else if (act === "calibrate") calibrate(code, +button.dataset.units, +button.dataset.cost);
  else if (act === "reset") resetDevice(code);
  else if (act === "revoke") revoke(code);
});

if (token()) loadCodes();
</script></body></html>`;


// صفحات للعميل: النص مسودّة عملية وتحتاج مراجعة قانونية قبل الاعتماد.

// هيكل دخول فقط: لا يحوي صفحة الإدارة ولا بياناتها. بعد إدخال الرمز
// تُجلب الصفحة الكاملة من /admin/page باعتماد Bearer، فلا تصل أي
// تفاصيل داخلية لزائر بلا رمز.
const ADMIN_SHELL = `<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>إدارة معين</title><style>
body{font-family:system-ui,"Segoe UI",Tahoma,sans-serif;max-width:520px;
margin:48px auto;padding:0 18px;color:#14231f;background:#fafaf7}
.card{background:#fff;border:1px solid #dde5e1;border-radius:12px;padding:20px}
input{width:100%;box-sizing:border-box;padding:10px;margin:8px 0}
button{padding:10px 18px}.msg{margin-top:10px;color:#8a3324}
</style></head><body><div class="card"><h1>إدارة معين</h1>
<label for="token">رمز الإدارة</label>
<input id="token" type="password" autocomplete="current-password">
<button onclick="enterAdmin()">دخول</button><div class="msg" id="msg"></div></div>
<script>
async function enterAdmin() {
  const input = document.getElementById("token");
  const value = input.value.trim() || localStorage.getItem("vtaw_admin") || "";
  const msg = document.getElementById("msg");
  if (!value) { msg.textContent = "أدخل رمز الإدارة."; return; }
  msg.textContent = "جارٍ التحقق…";
  try {
    const response = await fetch("/admin/page", {
      headers: {"authorization": "Bearer " + value},
    });
    if (!response.ok) throw new Error("رمز الإدارة غير صحيح.");
    localStorage.setItem("vtaw_admin", value);
    const html = await response.text();
    document.open(); document.write(html); document.close();
  } catch (err) { msg.textContent = err.message; }
}
if (localStorage.getItem("vtaw_admin")) enterAdmin();
</script></body></html>`;

const PAGE_STYLE = `body{font-family:system-ui,"Segoe UI",Tahoma,sans-serif;max-width:760px;
margin:32px auto;padding:0 18px;line-height:1.9;color:#14231f;background:#fafaf7}
h1{font-size:24px}h2{font-size:18px;margin-top:28px}li{margin:4px 0}
.note{background:#eef5f2;border-radius:8px;padding:10px 14px}`;

const PRIVACY_PAGE = `<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>سياسة الخصوصية — معين</title><style>${PAGE_STYLE}</style><body>
<h1>سياسة الخصوصية</h1>
<p class="note">معين تطبيق يعمل على جهازك. التفريغ الصوتي واستخراج اللقطات وتوليد المستند
تجري محليًّا. ما يلي يخصّ ما يغادر جهازك حين تختار مزوّد الصياغة «معين المُدار».</p>
<h2>ما الذي يُرسَل</h2>
<ul><li>نص التفريغ كاملًا ونص الشاشة المقروء محليًا من اللقطات (OCR)
والتعليمات اللازمة للصياغة، بعد تنقية الأسرار وإخفاء الأسماء المعروفة
وحجب شاشات الدخول والحساسة.</li>
<li>الصور لا تُرسَل أبدًا: تُقرأ على جهازك ويُرسَل نصّها فقط، ويرفض
الخادم أي طلب يحمل صورة. الفيديو والصوت الأصليان لا يُرسَلان أبدًا.</li></ul>
<h2>إلى أين يذهب</h2>
<p>يمرّ النص عبر خادم معين ثم إلى مزوّد المعالجة بالذكاء الاصطناعي لتوليد
الصياغة، ويعود الناتج إلى جهازك. سجلّ الاستهلاك عندنا وقتٌ وحجمٌ بلا محتوى،
ويعالج مزوّد المعالجة النص بحسب سياساته وشروطه المنشورة.</p>
<h2>ما الذي نحتفظ به</h2>
<ul><li>كود التفعيل ومعرّف الجهاز المرتبط به وتواريخ التفعيل.</li>
<li>سجلّ استهلاك مختصر: وقت كل طلب ومقدار الرصيد المخصوم (بلا أي محتوى).</li></ul>
<h2>خياراتك</h2>
<ul><li>لا تريد إرسال شيء؟ اختر مزوّدًا محليًّا (Ollama) أو عطّل «إعادة الصياغة»؛ يبقى كل شيء على جهازك.</li>
<li>الصور لا تُرسَل في أي إعداد؛ الذي قد يُرسَل بموافقتك هو النص وحده.</li>
<li>تجنّب معالجة تسجيلات فيها بيانات شخصية حساسة لأطراف لم توافق على ذلك.</li></ul>
<h2>التواصل</h2>
<p>لأي طلب يخصّ بياناتك راسلنا عبر قناة الدعم الرسمية.\${CONTACT}</p>
</body></html>`;

const TERMS_PAGE = `<!doctype html><html lang="ar" dir="rtl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>شروط الاستخدام — معين</title><style>${PAGE_STYLE}</style><body>
<h1>شروط الاستخدام</h1>
<h2>الترخيص</h2>
<ul><li>الكود شخصي ومرتبط بعدد محدد من الأجهزة بحسب باقتك، ولا يجوز مشاركته أو نقله لغيرك.</li>
<li>باقة «تجربة» تضيف علامة مائية على المخرجات، أيًّا كانت مدّتها.</li></ul>
<h2>رصيد «المُدار»</h2>
<ul><li>يُخصم الرصيد بحسب الاستهلاك الفعلي، ويُعرض لك داخل التطبيق وفي سجلّ الاستهلاك.</li>
<li>الطلب الذي يرفضه المزوّد لا يُخصم؛ وإن انقطع الاتصال بعد إرسال الطلب فقد يُخصم بالتقدير لأن الاستهلاك قد يكون تمّ. ويُحفظ ما أُنجز من المعالجة لتكمله بعد تجدد الدقائق.</li>
<li>الرصيد صالح ما دام الكود ساريًا، ويتجدد بحسب موعد تجدد الدقائق، وينتهي بانتهاء الكود.</li>
<li>الرصيد المستهلك لا يُسترد. ولا يُحوَّل إلى مقابل آخر.</li></ul>
<h2>الاستخدام المقبول</h2>
<p>التزم بسياسة الاستخدام المقبول لدى مزوّد المعالجة، ولا تعالج محتوى غير قانوني أو تنتهك به
خصوصية الآخرين. لك أن تتحقق من موافقة المشاركين في تسجيلاتك.</p>
<h2>التوفّر والمسؤولية</h2>
<p>نبذل جهدنا لاستمرار الخدمة لكنها تُقدَّم كما هي ودون ضمان دقة الصياغة؛ راجع
المستند قبل اعتماده. قد تتوقف الخدمة المُدارة مؤقتًا للصيانة أو لحدود تشغيلية.</p>
</body></html>`;

// 1.22.4: لا إطارات ولا صور ولا سكربتات خارجية ولا تضمين في موقع آخر. حتى إن
// فات تهريبُ قيمةٍ يومًا، لا يستطيع عنصرٌ محقون أن يحمّل شيئًا من الخارج.
const HTML_HEADERS = {
  "content-type": "text/html; charset=utf-8",
  "content-security-policy": "default-src 'none'; script-src 'unsafe-inline'; "
    + "style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; "
    + "form-action 'none'; frame-ancestors 'none'",
  "x-frame-options": "DENY",
  "x-content-type-options": "nosniff",
  "referrer-policy": "no-referrer",
};

function page(html, env) {
  const contact = (env.CONTACT_INFO || "").trim();
  const safe = contact.replace(/[&<>"']/g, (ch) => `&#${ch.charCodeAt(0)};`);
  return new Response(html.replace("\${CONTACT}", safe ? " " + safe : ""),
                      { headers: HTML_HEADERS });
}

const b64url = (bytes) =>
  btoa(String.fromCharCode(...new Uint8Array(bytes)))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");

const b64decode = (text) =>
  Uint8Array.from(atob(text), (ch) => ch.charCodeAt(0));

async function signingKey(env) {
  // المفتاح الخاص خامٌ (32 بايت) كما يكتبه make_license.py — يُغلَّف
  // بترويسة PKCS#8 لأن Web Crypto لا يقبل الخام لـ Ed25519.
  //
  // ويُقبل أيضًا مفتاحٌ بصيغة PKCS#8 كاملة (48 بايت) أو PEM: لصقٌ خاطئ
  // للسرّ كان يُخرج «Invalid PKCS8 input» بلا دلالة على السبب.
  const text = (env.LICENSE_PRIVATE_KEY || "")
    .replace(/-----[A-Z ]+-----/g, "").replace(/\s+/g, "");
  let raw;
  try {
    raw = b64decode(text.replace(/-/g, "+").replace(/_/g, "/"));
  } catch (err) {
    throw new Error("المفتاح الخاص ليس base64 صالحًا — أعِد ضبط السرّ.");
  }
  if (raw.length === 48) {
    return crypto.subtle.importKey("pkcs8", raw, { name: "Ed25519" },
                                   false, ["sign"]);
  }
  if (raw.length !== 32) {
    throw new Error(
      `طول المفتاح الخاص ${raw.length} بايت والمتوقَّع 32 — ` +
      "السرّ المرفوع ليس محتوى license_private.key.");
  }
  const pkcs8 = new Uint8Array([
    0x30, 0x2e, 0x02, 0x01, 0x00, 0x30, 0x05, 0x06, 0x03, 0x2b, 0x65, 0x70,
    0x04, 0x22, 0x04, 0x20, ...raw,
  ]);
  // اسم الخوارزمية اختلف بين إصدارات Workers: «Ed25519» في الحديث،
  // و«NODE-ED25519» في الأقدم. نجرّب الأول ثم الثاني بدل أن يسقط الطلب
  // بخطأ 1101 لا يقول شيئًا.
  try {
    return await crypto.subtle.importKey("pkcs8", pkcs8, { name: "Ed25519" },
                                         false, ["sign"]);
  } catch (err) {
    return crypto.subtle.importKey(
      "pkcs8", pkcs8,
      { name: "NODE-ED25519", namedCurve: "NODE-ED25519" }, false, ["sign"]);
  }
}

const FREE_MONTHLY_MINUTES = 30;
// الخطة المجانية سنة كاملة دائمًا: لا يختار العميل مدّتها. طلبٌ أرسل 7
// (إعداد Marketing OS القديم) كان يُصدر كودًا ينتهي بعد أسبوع.
const FREE_PLAN_DAYS = 365;
const effectiveDays = (stored) =>
  stored && stored.tier === "free" ? FREE_PLAN_DAYS : ((stored && stored.days) || 7);
function nextResetEpoch(now = Date.now()) {
  const d = new Date(now);
  return Math.floor(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 1) / 1000);
}
async function ensureFreeMonthly(env, code, stored, force = false) {
  if (!env.WALLET || stored.tier !== "free") return null;
  const cfg = await globalConfig(env);
  return wallet(env, code, { op: "free_ensure", month: monthKey(), force,
    target_units: Math.round(FREE_MONTHLY_MINUTES * cfg.units_per_minute) });
}

const ALL_EXPORTS = ["docx","pdf","html","pptx","chapters","srt","vtt","txt","md","scorm","study","flashcards","infographic"];
const BASIC_EXPORTS = ALL_EXPORTS.filter((e) => !["scorm","study"].includes(e));
// مصفوفة الباقة المعلنة قانونية ومستقلة: خاصية مفتوحة لا توسّع وقتًا
// ولا أجهزة، وحدّ لا يقفل خاصية موعودة. تُطبق على القائم والجديد.
const PLAN_MATRIX = {
  free: { devices: 1, managed_minutes: 30, managed: true },
  solo: { devices: 2, managed_minutes: 0, managed: false },
  managed: { devices: 2, managed_minutes: 600, managed: true },
  education: { devices: 5, managed_minutes: 1800, managed: true },
};
const planOf = (stored = {}) => PLAN_MATRIX[stored.tier] || null;
const effectiveMaxDevices = (stored = {}) =>
  (planOf(stored) || {}).devices || stored.max_devices || 1;
// صلاحيات كل باقة — تُوقَّع داخل العقد فيقرؤها البرنامج منه لا من إعداد محلي.
function entitlementsFor(tier, stored = {}) {
  const table = {
    free: { exports: ALL_EXPORTS, scorm: true, study: true, education: true,
      flashcards: true, priority_support: false, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: true,
      screen_guide_trial_uses: 0, watermark: false, devices: 1, managed_minutes: 30 },
    solo: { exports: BASIC_EXPORTS, scorm: false, study: false, education: false,
      flashcards: true, priority_support: false, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: false,
      screen_guide_trial_uses: 0, watermark: false, devices: 2, managed_minutes: 0 },
    managed: { exports: BASIC_EXPORTS, scorm: false, study: false, education: false,
      flashcards: true, priority_support: false, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: false,
      screen_guide_trial_uses: 0, watermark: false, devices: 2, managed_minutes: 600 },
    education: { exports: ALL_EXPORTS, scorm: true, study: true, education: true,
      flashcards: true, priority_support: true, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: true,
      screen_guide_trial_uses: 0, watermark: false, devices: 5, managed_minutes: 1800 },
    trial: { exports: ALL_EXPORTS, scorm: true, study: true, education: true,
      flashcards: true, priority_support: false, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: true,
      screen_guide_trial_uses: 0, watermark: false, devices: 1, managed_minutes: 0 },
    team: { exports: ALL_EXPORTS, scorm: true, study: true, education: true,
      flashcards: true, priority_support: true, extra_hour_price_sar: 0,
      batch: true, translation: true, screen_guide: true,
      screen_guide_trial_uses: 0, watermark: false, devices: 5, managed_minutes: 0 },
  };
  const ent = table[tier];
  if (!ent) return undefined;   // عقد قديم بلا طبقة: يبقى مفتوحًا كما كان
  return { ...ent, exports: [...ent.exports] };
}

async function makeLease(env, fields) {
  // ترتيب المفاتيح أبجديٌّ إلزامًا: البرنامج يتحقّق من البايتات نفسها.
  const payload = JSON.stringify({
    code: fields.code, device: fields.device, expires_at: fields.expires_at,
    grace_days: fields.grace_days, issued_at: fields.issued_at,
    max_days: fields.max_days, plan: fields.plan, recheck_at: fields.recheck_at,
    ...(fields.tier ? { tier: fields.tier } : {}),
    ...(fields.watermark !== undefined ? { watermark: fields.watermark } : {}),
    ...(fields.managed_remaining !== undefined
      ? { managed_remaining: fields.managed_remaining } : {}),
    ...(fields.reset_date !== undefined ? { reset_date: fields.reset_date } : {}),
    ...(fields.entitlements ? { entitlements: fields.entitlements } : {}),
  }, Object.keys({
    code: 0, device: 0, expires_at: 0, grace_days: 0, issued_at: 0,
    managed_remaining: 0, max_days: 0, plan: 0, recheck_at: 0,
    reset_date: 0, tier: 0, watermark: 0, entitlements: 0,
    exports: 0, scorm: 0, study: 0, education: 0, flashcards: 0,
    priority_support: 0, extra_hour_price_sar: 0, batch: 0, translation: 0,
    screen_guide: 0, screen_guide_trial_uses: 0,
    devices: 0, managed_minutes: 0,
  }).sort());
  const bytes = new TextEncoder().encode(payload);
  const key = await signingKey(env);
  const signature = await crypto.subtle.sign(
    { name: key.algorithm?.name || "Ed25519" }, key, bytes);
  return `${PREFIX}.${b64url(bytes)}.${b64url(signature)}`;
}

//: حروف بلا التباس: لا O/0 ولا I/1 — الكود يُملى هاتفيًّا أحيانًا.
const CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

function newCodes(count) {
  const codes = [];
  for (let i = 0; i < count; i += 1) {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    const chars = Array.from(bytes, (b) => CODE_ALPHABET[b % 32]).join("");
    codes.push("VTAW-" + chars.match(/.{4}/g).join("-"));
  }
  return codes;
}

const json = (data, status = 200) =>
  new Response(JSON.stringify(data), {
    status, headers: { "content-type": "application/json; charset=utf-8" },
  });

// 1.22.4: شكل ما يُقبل من الخارج. الكود مفتاحٌ في KV والجهاز جزء من مفتاح —
// فلا يدخل أيٌّ منهما قبل أن يُعرف شكله (ولا «:» فيهما، فلا يلتبس كودٌ بمفتاح
// ``usage:``).
const CODE_RE = /^[A-Z0-9][A-Z0-9-]{3,63}$/;
const DEVICE_RE = /^[A-Za-z0-9._-]{6,64}$/;
const VERSION_RE = /^[0-9A-Za-z.+_-]{1,20}$/;
const normCode = (value) => (typeof value === "string" ? value.trim().toUpperCase() : "");
const validCode = (value) => typeof value === "string" && CODE_RE.test(value);
const validDevice = (value) => typeof value === "string" && DEVICE_RE.test(value);
const usageKey = (code, device) => `usage:${code}:${String(device).slice(0, 12)}`;
const clampInt = (value, low, high, fallback) => {
  // ``Number(null)`` و``Number("")`` صفرٌ لا NaN: معاملٌ غائب يأخذ الافتراضي.
  if (value === null || value === undefined || value === "") return fallback;
  const parsed = Math.floor(Number(value));
  return Number.isFinite(parsed) ? Math.min(high, Math.max(low, parsed)) : fallback;
};

async function readJson(request) {
  try {
    const body = await request.json();
    return body && typeof body === "object" ? body : null;
  } catch (err) {
    return null;
  }
}

// زمنٌ ثابت: مقارنة ``===`` تتوقف عند أول حرف مختلف، فيُقاس الرمز حرفًا حرفًا.
function safeEqual(a, b) {
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  }
  return diff === 0;
}

// المقارنة بعد trim: لصق السرّ من ملف أو طرفية يُلحق به سطرًا جديدًا
// فيفشل التطابق بلا سببٍ ظاهر.
const isAdmin = (request, env) => {
  const secret = (env.ADMIN_TOKEN || "").trim();
  if (!secret) return false;
  const header = (request.headers.get("authorization") || "").trim();
  return safeEqual(header.replace(/^Bearer\s+/i, "").trim(), secret);
};

// رمز إصدار محدود لMarketing OS: لا يفتح الإدارة، فقط POST /admin/codes
// مقيّدًا في المسار نفسه بكود خطة مجانية واحد وجهاز واحد وحدّ يومي.
const isIssuer = (request, env) => {
  const secret = (env.ISSUE_TOKEN || "").trim();
  if (!secret || secret === (env.ADMIN_TOKEN || "").trim()) return false;
  const header = (request.headers.get("authorization") || "").trim();
  return safeEqual(header.replace(/^Bearer\s+/i, "").trim(), secret);
};

const deviceListOf = (stored) =>
  Array.isArray(stored.devices) ? [...stored.devices]
    : (stored.device ? [stored.device] : []);

// ── حالة الترخيص المتغيّرة ────────────────────────────────────────────
// 1.22.6: كانت تُقرأ من KV وتُكتب إليه — و KV لا يضمن أن القراءة ترى آخر كتابة
// ولا أن «اقرأ ثم اكتب» ذرّي. فجهازان يفعّلان كودًا بجهاز واحد في اللحظة نفسها
// كانا يمرّان معًا، وجهازٌ جديد يُربط بنسخةٍ تسبق الإلغاء كان يمحو الإلغاء.
// القرار الآن دالّة واحدة تُنفَّذ داخل الكائن الدائم للكود، حيث التنفيذ ذرّي.
const licenseStateOf = (stored) => ({
  devices: deviceListOf(stored || {}),
  activated_at: (stored && stored.activated_at) || 0,
  revoked: Boolean(stored && stored.revoked),
  resets: (stored && stored.resets) || 0,
  last_reset: (stored && stored.last_reset) || 0,
  moves: (stored && stored.moves) || 0,
});

// يقرّر ربط جهاز: ``{ error }`` أو ``{ ok, changed, state }``. بلا أي I/O.
function bindDevice(state, { device, previous, max_devices: maxDevices, renew, days, now }) {
  if (state.revoked) return { error: "revoked" };
  // 1.22.7: الجهاز نفسه ببصمة جديدة (أُسقط منها اسم الجهاز والمستخدم). يُرسل
  // التطبيقُ بصمته السابقة؛ إن كانت مربوطة حلّت الجديدة محلّها — في موضعها،
  // فلا يُعدّ جهازًا ثانيًا ولا يحتاج «تصفيرًا».
  if (previous && previous !== device && !state.devices.includes(device)
      && state.devices.includes(previous)) {
    const started = state.activated_at || now;
    if (now > started + (days || 7) * 86400) return { error: "expired" };
    return { ok: true, changed: true, state: {
      ...state, activated_at: started,
      devices: state.devices.map((d) => (d === previous ? device : d)),
      moves: (state.moves || 0) + 1 } };
  }
  // الأجهزة الأولى حتى ``max_devices`` تملك الكود، وما بعدها يُرفض.
  const known = state.devices.includes(device);
  if (known && state.devices.indexOf(device) >= Math.max(1, maxDevices || 1)) {
    return { error: "limit" };
  }
  if (!known && state.devices.length >= Math.max(1, maxDevices || 1)) {
    return { error: "limit" };
  }
  if (!known && renew) {
    // بعد التصفير: الجهاز القديم يُرفض برسالة واضحة، لا «لم يُفعَّل بعد».
    return { error: state.devices.length || state.resets ? "reset" : "not_activated" };
  }
  // المدّة تبدأ من **أول تفعيل** لا من كل تجديد: إعادة التحقّق لا تمدّد.
  const started = state.activated_at || now;
  if (now > started + (days || 7) * 86400) return { error: "expired" };
  if (known) return { ok: true, changed: false, state };
  return { ok: true, changed: true,
           state: { ...state, devices: [...state.devices, device], activated_at: started } };
}

// التصفير يفكّ الربط فقط: ``activated_at`` يبقى فلا تتجدّد المدّة.
const resetDevices = (state, now) => ({
  ...state, devices: [], resets: (state.resets || 0) + 1, last_reset: now });

function bindError(kind, maxDevices) {
  const max = Math.max(1, maxDevices || 1);
  if (kind === "revoked") return json({ error: "أُلغي هذا الكود. راجع المزوّد." }, 403);
  if (kind === "limit") {
    return json({
      error: max === 1
        ? "هذا الكود مُفعَّل على جهاز آخر. اطلب من المزوّد تصفير الجهاز."
        : `بلغ هذا الكود حدّ الأجهزة (${max}). اطلب من المزوّد تصفير الأجهزة.`,
    }, 403);
  }
  if (kind === "reset") {
    return json({
      error: "أُعيد ضبط أجهزة هذا الكود. فعِّله من جديد على هذا الجهاز." }, 403);
  }
  if (kind === "not_activated") return json({ error: "كودٌ لم يُفعَّل بعد." }, 409);
  return json({ error: "انتهت مدّة هذا الكود." }, 403);
}

// سجلّ KV بعد أن تُنسخ إليه الحالة — مرآةٌ لصفحة الإدارة.
function withLicenseState(stored, state) {
  const next = { ...stored, devices: [...state.devices] };
  if (state.devices.length) next.device = state.devices[0];   // توافقٌ مع ما يقرؤه سواك
  else delete next.device;
  if (state.activated_at) next.activated_at = state.activated_at;
  if (state.revoked) next.revoked = true;
  if (state.resets) { next.resets = state.resets; next.last_reset = state.last_reset; }
  if (state.moves) next.moves = state.moves;
  return next;
}
const sameLicenseState = (stored, state) =>
  JSON.stringify(licenseStateOf(stored)) === JSON.stringify(licenseStateOf(state));

async function activate(request, env, renew) {
  const body = await readJson(request);
  const code = normCode(body && body.code);
  const device = body && body.device;
  if (!validCode(code) || !validDevice(device)) {
    return json({ error: "طلبٌ ناقص." }, 400);
  }

  const stored = await env.LICENSES.get(code, "json");
  if (!stored) return json({ error: "كود التفعيل غير معروف." }, 404);

  const now = Math.floor(Date.now() / 1000);
  const previous = body && validDevice(body.previous) ? body.previous : "";
  const asked = { device, previous, max_devices: effectiveMaxDevices(stored), renew,
                  days: effectiveDays(stored), now };
  // مع المحفظة: القرار داخل كائن الكود (ذرّي). ``seed`` حالة السجلّ القديم،
  // تُؤخذ مرّة واحدة لكودٍ لم يُرَ هناك بعد. بلا محفظة: KV وحده كما كان.
  const outcome = env.WALLET
    ? await wallet(env, code, { op: "lic_bind", ...asked, seed: licenseStateOf(stored) })
    : bindDevice(licenseStateOf(stored), asked);
  if (outcome.error) return bindError(outcome.error, effectiveMaxDevices(stored));
  const state = outcome.state;

  // المرآة في KV تُكتب عند التغيّر، أو إن وُجدت متأخرة عن الكائن (كتابة سابقة
  // لم تكتمل). إعادة تحقّقٍ لجهاز معروف والمرآة سليمة لا تكتب شيئًا (1.22.4).
  if (outcome.changed || !sameLicenseState(stored, state)) {
    await env.LICENSES.put(code, JSON.stringify(
      { ...withLicenseState(stored, state), last_seen: now }));
  }
  await ensureFreeMonthly(env, code, stored);
  const days = effectiveDays(stored);
  const expires = state.activated_at + days * 86400;
  // الرصيد الفعلي من المحفظة، لا رقم الباقة الثابت: عقدٌ يقول 30 دائمًا
  // يجعل الواجهة تعرض 30 ولو استُهلكت كلها.
  let managedRemaining;
  if (env.WALLET && stored.managed) {
    const cfg = await globalConfig(env);
    const info = await wallet(env, code, { op: "get" });
    managedRemaining = Math.max(0, toMinutes(info.units, cfg.units_per_minute));
  }

  const recheckDays = stored.recheck_days ?? 7;
  return json({
    lease: await makeLease(env, {
      code, device, issued_at: now, expires_at: expires,
      max_days: stored.tier === "free" ? FREE_PLAN_DAYS : (stored.max_days || days),
      recheck_at: Math.min(expires, now + recheckDays * 86400),
      grace_days: Math.max(7, stored.grace_days ?? 7),
      plan: stored.tier === "free" ? "مجاني · 30 دقيقة شهريًا" : (stored.plan || ""),
      // «تجربة» تحمل علامة مائية في التطبيق أيًّا كانت مدّتها.
      tier: stored.tier || (stored.managed ? "managed"
        : (stored.plan || "").startsWith("تجربة") ? "trial" : ""),
      entitlements: entitlementsFor(
        stored.tier || (stored.managed ? "managed"
          : (stored.plan || "").startsWith("تجربة") ? "trial" : ""), stored),
      ...(stored.tier === "free" ? {
        watermark: false,
        reset_date: nextResetEpoch(),
      } : {}),
      ...(managedRemaining !== undefined
        ? { managed_remaining: managedRemaining } : {}),
    }),
    // عناوين الخادم الحالية (SERVER_ALIASES، مفصولة بفواصل): يحفظها التطبيق
    // سرًّا وينتقل إليها إن تغيّر العنوان، دون أن يراها العميل.
    servers: String(env.SERVER_ALIASES || "").split(",")
      .map((x) => x.trim()).filter((x) => x.startsWith("https://")).slice(0, 4),
  });
}

// ── الخدمة المُدارة ───────────────────────────────────────────────────
// العميل بلا مفتاح Claude: التطبيق يرسل طلبه إلى /v1/messages بكود
// التفعيل بدل المفتاح، والخادم يمرّره بمفتاحنا ويخصم من رصيد الكود.
//
// الرصيد يُخزَّن في Durable Object لكل كود (محفظة): الخصم ذرّي فلا
// يُخصم نداءان متزامنان من الرصيد نفسه، وهو ما لا يضمنه KV.
// الوحدة الداخلية «نقطة» = رموز الدخل + 5×رموز الخرج (نسبة سعر الخرج
// إلى الدخل). و«الدقيقة» وحدة تسويقية = UNITS_PER_MINUTE نقطة، وتُعايَر
// من الاستهلاك الفعلي بعد القياس.

const MANAGED_KEYS = ["system", "messages", "temperature", "top_p", "top_k",
                      "stop_sequences"];
const MAX_BODY_BYTES = 25 * 1024 * 1024;
const OUTPUT_WEIGHT = 5;
// 1.22.4 — ميزانية النداء الواحد **شاملةً الإعادات**. كان كل محاولة تنتظر 290
// ثانية وتُعاد ثلاثًا، والتطبيق ينتظر 180 فيقطع أولًا — وانقطاعه يُلغي هذا
// الطلب قبل التسوية. الآن الخادم ينتهي دائمًا قبل مهلة التطبيق
// (``MaeenManagedProvider.MIN_TIMEOUT_SECONDS`` = 320 ثانية؛ اختبارٌ يربط الرقمين).
const MANAGED_BUDGET_MS = 280000;
// أقل ما يستحق محاولةً جديدة: دونه نعيد الخطأ العابر للتطبيق ليعيد هو.
const MIN_ATTEMPT_MS = 30000;
// حجزٌ لم يُسوَّ بعد هذه المدة نداؤه مات (الميزانية أقصر منها بكثير).
const STALE_HOLD_MS = 600000;

const num = (value, fallback) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : fallback;
};
// يقبل الصفر (معناه «معطّل») بخلاف ``num``.
const nonneg = (value, fallback) => {
  if (value === null || value === undefined || value === "") return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : fallback;
};
// الإعداد الحي: يُحفظ من صفحة الإدارة في المحفظة العامة ويتقدّم على
// متغيّرات البيئة (القيم الافتراضية). الأسعار بالدولار لكل مليون رمز.
function resolveConfig(env, stored) {
  const saved = stored || {};
  return {
    units_per_minute: num(saved.units_per_minute, num(env.UNITS_PER_MINUTE, 8000)),
    price_in: num(saved.price_in, num(env.PRICE_IN_USD_PER_MTOK, 3)),
    price_out: num(saved.price_out, num(env.PRICE_OUT_USD_PER_MTOK, 15)),
    usd_sar: num(saved.usd_sar, num(env.USD_SAR, 3.75)),
    // سقف الإنفاق الشهري العام بالدولار (0 = بلا سقف)، وحدّ تنبيه الرصيد،
    // وحدّ الاستهلاك غير الطبيعي (دقائق في الساعة لكود واحد).
    monthly_cap_usd: nonneg(saved.monthly_cap_usd, nonneg(env.MONTHLY_CAP_USD, 0)),
    balance_warn_usd: nonneg(saved.balance_warn_usd, nonneg(env.BALANCE_WARN_USD, 10)),
    // balance_alert_usd القديم كان حد التنبيه الوحيد (5)؛ يبقى مرادفًا للحرج.
    balance_critical_usd: nonneg(saved.balance_critical_usd,
      nonneg(saved.balance_alert_usd,
        nonneg(env.BALANCE_CRITICAL_USD, nonneg(env.BALANCE_ALERT_USD, 5)))),
    anomaly_minutes_per_hour: nonneg(saved.anomaly_minutes_per_hour,
                                     nonneg(env.ANOMALY_MINUTES_PER_HOUR, 150)),
    // حدّ صلب لاستهلاك كود واحد في الساعة (0 = معطّل صراحةً من اللوحة).
    hourly_limit_minutes: nonneg(saved.hourly_limit_minutes,
                                 nonneg(env.HOURLY_LIMIT_MINUTES, 60)),
  };
}
const usdCost = (inTokens, outTokens, cfg) =>
  (inTokens * cfg.price_in + outTokens * cfg.price_out) / 1e6;
const monthKey = () => new Date(Date.now()).toISOString().slice(0, 7);
const dayKey = () => new Date(Date.now()).toISOString().slice(0, 10);
// تقريب للأسفل لمنزلتين: لا يضخّم متبقيًا (29.999 لا تصير 30) ولا
// يحوّل رصيدًا صغيرًا باقيًا إلى صفر. قيمة شاذة تعود صفرًا للعرض فقط؛
// الخصم نفسه على النقاط الصحيحة لا على هذا الرقم.
const toMinutes = (units, upm) => {
  const u = Number(units), per = Number(upm);
  if (!Number.isFinite(u) || !Number.isFinite(per) || u <= 0 || per <= 0) return 0;
  return Math.floor((u / per) * 100) / 100;
};
// نقاط صالحة من أي مصدر: NaN/لانهاية/سالب لا تسمّم المحفظة أبدًا.
// ``fallback`` لما لا بديل له (فعليّ التسوية الشاذ يُحسب بالتقدير).
const cleanUnits = (value, fallback = 0) => {
  // ``null`` هنا NaN عبر JSON غالبًا، لا صفرًا مقصودًا.
  if (value === null || value === undefined || value === "") return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed >= 0 ? Math.round(parsed) : fallback;
};
const costSar = (inTokens, outTokens, cfg) =>
  Math.round(((inTokens * cfg.price_in + outTokens * cfg.price_out) / 1e6)
             * cfg.usd_sar * 100) / 100;

// بالشكل الذي يفهمه التطبيق (نفس بنية أخطاء Anthropic).
const managedError = (status, type, message, headers = {}) =>
  new Response(JSON.stringify({ type: "error", error: { type, message } }), {
    status,
    headers: { "content-type": "application/json; charset=utf-8", ...headers },
  });

// الحجز يُخزَّن ``{t, take}``. قبل 1.22.4 كان وقتًا مجرّدًا (رقمًا) فلا يُعرف
// كم حُجز — ونداءٌ يموت قبل التسوية كان يأخذ رصيده معه إلى الأبد.
const holdStarted = (entry) =>
  (typeof entry === "number" ? entry : (entry && entry.t) || 0);
const holdAmount = (entry) =>
  (entry && typeof entry === "object" ? cleanUnits(entry.take) : 0);

export class Wallet {
  constructor(state) {
    this.state = state;
  }

  // حجزٌ عالق: النداء قد يكون اكتمل وخُصم عند المزوّد ثم انقطع الطريق
  // إلينا، فلا يُردّ كاملًا تلقائيًّا (وإلا صار القطع المتعمّد استهلاكًا
  // مجانيًّا). يبقى مخصومًا بالتقدير، ويُحفظ شاهدٌ (tombstone) يومًا:
  // إن وصلت تسويته متأخرة رُدّ الفرق بين التقدير والفعلي فقط.
  async sweep(now) {
    const store = this.state.storage;
    const values = await store.get(["units", "inflight", "stale"]);
    const units = cleanUnits(values.get("units"));
    const inflight = values.get("inflight") || {};
    const stale = values.get("stale") || {};
    let changed = false;
    for (const [id, entry] of Object.entries(inflight)) {
      if (now - holdStarted(entry) > STALE_HOLD_MS) {
        if (holdAmount(entry) > 0) {
          stale[id] = { t: now, take: holdAmount(entry),
            ...(entry && typeof entry === "object" && entry.gen !== undefined
              ? { gen: entry.gen } : {}),
            ...(entry && typeof entry === "object" && entry.idem
              ? { idem: entry.idem } : {}) };
        }
        delete inflight[id];
        changed = true;
      }
    }
    for (const [id, entry] of Object.entries(stale)) {
      if (now - (entry.t || 0) > 86400000) { delete stale[id]; changed = true; }
    }
    if (changed) await store.put({ inflight, stale });
    return { units, inflight };
  }

  // حالة الترخيص. أول وصول لكودٍ قديم يأخذها من ``seed`` (سجلّ KV) ويثبّتها؛
  // بعدها الكائن هو المصدر. والإلغاء لا يُمحى: إن قاله أيّ المصدرين فهو ملغى.
  async license(seed) {
    const store = this.state.storage;
    const saved = await store.get("lic");
    const state = licenseStateOf(saved || seed);
    const revoked = state.revoked || Boolean(seed && seed.revoked);
    const fresh = !saved || revoked !== state.revoked;
    return { state: { ...state, revoked }, fresh };
  }

  async fetch(request) {
    const body = await request.json();
    const store = this.state.storage;
    const now = Date.now();
    let result;

    if (typeof body.op === "string" && body.op.startsWith("lic_")) {
      // لا ``await`` هنا إلا على التخزين: فلا يتخلّل طلبٌ آخر بين القراءة والكتابة.
      if (body.op === "lic_clear") {
        await store.delete("lic");
        result = { ok: true };
      } else {
        const { state, fresh } = await this.license(body.seed);
        if (body.op === "lic_bind") {
          result = bindDevice(state, body);
          if (result.ok ? (result.changed || fresh) : fresh) {
            await store.put("lic", result.ok ? result.state : state);
          }
        } else if (body.op === "lic_revoke") {
          result = { ...state, revoked: true };
          await store.put("lic", result);
        } else if (body.op === "lic_reset") {
          result = resetDevices(state, Math.floor(now / 1000));
          await store.put("lic", result);
        } else if (body.op === "lic_trim") {
          // خفض باقة: أجهزة فوق حدّها الجديد تُفكّ فورًا (الأقدم يبقى)
          // فلا تستهلك أجهزة الباقة الأعلى رصيد الأدنى.
          const max = Math.max(1, Math.floor(Number(body.max_devices) || 1));
          result = { ...state, devices: state.devices.slice(0, max) };
          await store.put("lic", result);
        } else if (body.op === "lic_state") {
          if (fresh) await store.put("lic", state);
          result = state;
        } else {
          result = { error: "عملية غير معروفة." };
        }
      }
      return new Response(JSON.stringify(result),
        { headers: { "content-type": "application/json" } });
    }

    if (body.op === "wallet_clear") {
      // حذف كود/إعادة إصداره بالاسم نفسه يبدأ من صفر: رصيد وسجلّ
      // ومنع تكرار التجسيد السابق لا يرثها كود جديد (هوية الرصيد).
      await store.delete(["units", "inflight", "stale", "settled", "idem",
        "add_idem", "log", "calls", "in", "out", "hour", "free_month",
        "free_target", "gen"]);
      result = { ok: true };
    } else if (body.op === "idem_check") {
      // فحص سريع قبل فحص الرصيد: إعادة نداء اكتمل وخصم تعود بنتيجته
      // ولو صار الرصيد صفرًا بعدها. الحسم الذرّي عند ``reserve``.
      const idem = (await store.get("idem")) || {};
      const done = body.idem ? idem[body.idem] : undefined;
      result = done
        ? { state: "done", status: done.status,
            units: cleanUnits(await store.get("units")) }
        : { state: "new" };
    } else if (body.op === "free_ensure") {
      // تجدد المجانية: أول شهر جديد (بتوقيت الخادم UTC) يعود الرصيد
      // إلى الهدف كاملًا والمتبقي لا يُرحَّل — مرة واحدة في الشهر.
      // ``gen`` يتقدم مع كل تجدد/خفض قسري: حجزٌ من الجيل السابق
      // تسويته لا تعدّل رصيد الجيل الجديد (لا تضخيم فوق الهدف ولا
      // خصم استهلاك شهرٍ مضى من شهر جديد).
      const swept = await this.sweep(now);
      const saved = await store.get(["free_month", "free_target", "gen"]);
      const month = saved.get("free_month");
      const gen = cleanUnits(saved.get("gen"));
      const target = cleanUnits(body.target_units);
      let units = swept.units;
      if (!/^\d{4}-\d{2}$/.test(String(body.month || ""))) {
        result = { units, month: month || null, error: "bad_month" };
      } else if (month === undefined && !body.force && units > 0) {
        // أول تسجيل شهر لكود قائم: رصيده الحالي (إصدار/شحن سابق
        // لأول قراءة) يبقى كما هو ويُثبَّت شهره، لا يُصفَّر للهدف.
        // محفظة فارغة بلا شهر تبدأ بالهدف في الفرع التالي.
        await store.put({ free_month: body.month, free_target: target });
        result = { units, month: body.month };
      } else if (month !== body.month || body.force) {
        units = target;
        await store.put({ units, free_month: body.month,
          free_target: target, gen: gen + 1 });
        result = { units, month: body.month, renewed: true };
      } else {
        // الهدف نفسه تغيّر داخل الشهر (خفض/رفع دقائق الباقة أو
        // معايرة النقاط): يُطبَّق الفرق فقط، فشحن إضافي فوق الهدف
        // لا يُمحى وخفضٌ لا ينتظر الشهر القادم.
        const prevTarget = saved.get("free_target");
        if (prevTarget !== undefined && cleanUnits(prevTarget) !== target) {
          units = Math.max(0, units + target - cleanUnits(prevTarget));
          await store.put({ units, free_target: target, gen: gen + 1 });
        }
        result = { units, month: body.month };
      }
    } else if (body.op === "tier_adjust") {
      // ترقية/خفض باقة مدفوعة ذرّيًا: ``grant`` يرفع إلى الهدف دون
      // مساس بشحن فوقه، ``cap`` يخفض إلى الهدف فورًا. الجيل يتقدم
      // فلا تعدّل تسوية حجزٍ سابق رصيد الباقة الجديدة.
      const swept = await this.sweep(now);
      const target = cleanUnits(body.target_units);
      const gen = cleanUnits(await store.get("gen"));
      const units = body.mode === "cap"
        ? Math.min(swept.units, target)
        : Math.max(swept.units, target);
      await store.put({ units, gen: gen + 1 });
      result = { units };
    } else if (body.op === "get") {
      const swept = await this.sweep(now);
      const values = await store.get(["calls", "in", "out"]);
      result = {
        units: swept.units, calls: cleanUnits(values.get("calls")),
        in_tokens: cleanUnits(values.get("in")),
        out_tokens: cleanUnits(values.get("out")),
      };
    } else if (body.op === "add") {
      // شحن/تصحيح إداري: قيمة شاذة لا تغيّر شيئًا، والنتيجة لا تسلب
      // أبدًا (تصحيح أكبر من الرصيد يقف عند صفر لا دينًا صامتًا).
      // ``idem`` اختياري: إعادة إرسال الشحن نفسه لا تضاعفه.
      const current = cleanUnits(await store.get("units"));
      const amount = Number(body.units);
      if (!Number.isFinite(amount)) {
        result = { units: current, error: "bad_units" };
      } else {
        const seen = (await store.get("add_idem")) || {};
        for (const [k, t] of Object.entries(seen)) {
          if (now - (t || 0) > 86400000) delete seen[k];
        }
        if (body.idem && seen[body.idem]) {
          result = { units: current, duplicate: true };
        } else {
          const units = Math.max(0, Math.round(current + amount));
          if (body.idem) seen[body.idem] = now;
          await store.put({ units, add_idem: seen });
          result = { units };
        }
      }
    } else if (body.op === "reserve") {
      // يحجز من الرصيد قبل النداء. تقديرٌ أكبر من الرصيد يُرفض كاملًا:
      // حجزُ جزءٍ منه كان يسمح بنداءٍ واحد يتجاوز الرصيد ثم يصير سالبًا.
      const swept = await this.sweep(now);
      let units = swept.units;
      const inflight = swept.inflight;
      const wantRaw = Number(body.want);
      const want = Number.isFinite(wantRaw) && wantRaw > 0
        ? Math.ceil(wantRaw) : 0;
      // منع التكرار ذرّيًا مع الحجز: مفتاح اكتمل يعيد نتيجته بلا
      // حجز جديد، ومفتاح جارٍ يُرفض مؤقتًا، ومفتاح عالق (مات نداؤه
      // بعد خصم تقديره) لا يُعاد تنفيذه صامتًا.
      const idemDone = (await store.get("idem")) || {};
      const stale = (await store.get("stale")) || {};
      const pendingSame = body.idem && Object.values(inflight)
        .some((entry) => entry && typeof entry === "object"
          && entry.idem === body.idem);
      const staleSame = body.idem && Object.values(stale)
        .some((entry) => entry && entry.idem === body.idem);
      // الحدّ الساعي: المُسوّى في النافذة + الحجوزات الجارية + هذا النداء.
      const hour = (await store.get("hour")) || { start: now, units: 0 };
      const hourUsed = now - hour.start > 3600000
        ? 0 : cleanUnits(hour.units);
      const inflightUnits = Object.values(inflight)
        .reduce((sum, entry) => sum + holdAmount(entry), 0);
      if (body.idem && idemDone[body.idem]) {
        const done = idemDone[body.idem];
        result = { ok: false, reason: "duplicate", status: done.status,
                   units };
      } else if (pendingSame) {
        result = { ok: false, reason: "pending", units };
      } else if (staleSame) {
        result = { ok: false, reason: "duplicate_unknown", units };
      } else if (!want) {
        result = { ok: false, reason: "invalid", units };
      } else if (Object.keys(inflight).length >= (body.max_concurrent || 3)) {
        result = { ok: false, reason: "busy" };
      } else if (units <= 0 || want > units) {
        result = { ok: false, reason: "empty", units };
      } else if (body.hour_limit_units > 0
                 && hourUsed + inflightUnits + want > body.hour_limit_units) {
        result = { ok: false, reason: "hourly", units,
                   retry_after: Math.max(60,
                     Math.ceil((hour.start + 3600000 - now) / 1000)) };
      } else {
        const id = crypto.randomUUID();
        units -= want;
        inflight[id] = { t: now, take: want,
          gen: cleanUnits(await store.get("gen")),
          ...(body.idem ? { idem: String(body.idem) } : {}) };
        await store.put({ units, inflight });
        result = { ok: true, id, take: want, units };
      }
    } else if (body.op === "settle") {
      // يردّ الفرق بين المحجوز والمستهلك فعلًا. ``actual`` = 0 عند الفشل.
      const values = await store.get(
        ["units", "inflight", "stale", "settled", "idem", "gen",
         "calls", "in", "out", "log", "hour"]);
      const inflight = values.get("inflight") || {};
      const stale = values.get("stale") || {};
      const settled = values.get("settled") || {};
      for (const [k, t] of Object.entries(settled)) {
        if (now - (t || 0) > 86400000) delete settled[k];
      }
      const current = cleanUnits(values.get("units"));
      const hour = values.get("hour") || { start: now, units: 0 };
      if (now - hour.start > 3600000) { hour.start = now; hour.units = 0; }
      hour.units = cleanUnits(hour.units);
      // تسوية مكررة أو لحجز مجهول لا تخصم شيئًا: كان تكرار التسوية
      // بالفعلي نفسه يخصمه ثانية لأن المحجوز صار صفرًا.
      if (!body.id || settled[body.id]
          || (inflight[body.id] === undefined && !stale[body.id])) {
        await store.put({ settled, hour });
        result = { units: current, hour_units: hour.units, duplicate: true };
      } else {
        // المحجوز يُردّ **من السجلّ** لا من قول المنادي، ومرّة واحدة.
        // حجزٌ عُدّ عالقًا وبقي مخصومًا بالتقدير: تسويته المتأخرة
        // تردّ الفرق فقط. حجز جيلٍ سابق (تجدد/خفض بين الحجز
        // والتسوية) لا يعدّل رصيد الجيل الحالي إطلاقًا.
        const entry = inflight[body.id] !== undefined
          ? inflight[body.id] : stale[body.id];
        const held = typeof entry === "object"
          ? holdAmount(entry) : cleanUnits(body.take);
        const entryGen = entry && typeof entry === "object"
          ? entry.gen : undefined;
        const sameGen = entryGen === undefined
          || entryGen === cleanUnits(values.get("gen"));
        delete inflight[body.id];
        delete stale[body.id];
        settled[body.id] = now;
        // فعليّ شاذ (NaN/سالب من usage فاسد) يُحسب بالمحجوز تقديرًا
        // لا بصفر مجاني ولا بقيمة تسمّم الرصيد.
        const actual = cleanUnits(body.actual, held);
        // لا رصيد سالب: تجاوز الفعلي للتقدير لا يُرحَّل دينًا.
        const units = sameGen
          ? Math.max(0, current + held - actual) : current;
        // سجلّ استهلاك مختصر (بلا أي محتوى): وقت وعدد نقاط فقط، آخر 150.
        const log = values.get("log") || [];
        if (body.counted) {
          log.push({ t: now, u: actual });
          while (log.length > 150) log.shift();
          hour.units += actual;
        }
        // شاهد اكتمال النداء المُخصوم يُحفظ بمفتاح منع التكرار
        // (يومًا، آخر 50) — الحالة فقط، لا نصّ النتيجة: وعد الخدمة
        // أن الخادم لا يحفظ المحتوى، فإعادة العميل تُرفض بلا خصم
        // ثانٍ بدل أن تُعاد لها نتيجة محفوظة.
        const idem = values.get("idem") || {};
        for (const [k, v] of Object.entries(idem)) {
          if (now - ((v && v.t) || 0) > 86400000) delete idem[k];
        }
        const idemKey = entry && typeof entry === "object" ? entry.idem : null;
        if (idemKey && body.counted && body.idem_result) {
          idem[idemKey] = { t: now,
            status: cleanUnits(body.idem_result.status, 200) || 200 };
          const keys = Object.keys(idem)
            .sort((a, b) => (idem[a].t || 0) - (idem[b].t || 0));
          while (keys.length > 50) delete idem[keys.shift()];
        }
        await store.put({
          units, inflight, stale, settled, idem, log, hour,
          calls: cleanUnits(values.get("calls")) + (body.counted ? 1 : 0),
          in: cleanUnits(values.get("in")) + cleanUnits(body.in_tokens),
          out: cleanUnits(values.get("out")) + cleanUnits(body.out_tokens),
        });
        result = { units, hour_units: hour.units };
      }
    } else if (body.op === "get_log") {
      result = { log: (await store.get("log")) || [],
                 units: (await this.sweep(now)).units };
    } else if (body.op === "g_enter") {
      // بوّابة عامة لكل الأكواد: تحمي حدود Claude حين يتزامن عملاء كثيرون.
      const inflight = (await store.get("ginflight")) || {};
      for (const [id, started] of Object.entries(inflight)) {
        if (now - started > STALE_HOLD_MS) delete inflight[id];
      }
      const month = (await store.get("spend:" + body.month)) || 0;
      const balance = await store.get("balance_usd");
      if (Object.keys(inflight).length >= (body.max || 8)) {
        result = { ok: false, month_usd: month, balance_usd: balance ?? null };
      } else {
        const id = crypto.randomUUID();
        inflight[id] = now;
        await store.put("ginflight", inflight);
        result = { ok: true, id, month_usd: month, balance_usd: balance ?? null };
      }
    } else if (body.op === "g_exit") {
      const inflight = (await store.get("ginflight")) || {};
      delete inflight[body.id];
      await store.put("ginflight", inflight);
      result = { ok: true };
    } else if (body.op === "g_record") {
      // يسجّل الإنفاق ويقرّر التنبيهات (مرة في اليوم لكل نوع).
      const cfg = (await store.get("config")) || {};
      const key = "spend:" + body.month;
      const month = Math.round((((await store.get(key)) || 0) + body.usd) * 1e6) / 1e6;
      let balance = await store.get("balance_usd");
      if (balance !== undefined && balance !== null) {
        balance = Math.round((balance - body.usd) * 1e6) / 1e6;
        await store.put("balance_usd", balance);
      }
      await store.put(key, month);
      const sent = (await store.get("alerts_sent")) || {};
      const alerts = [];
      // لا يُعلَّم النوع مُرسلًا هنا: التعليم بعد نجاح التسليم فقط
      // (g_alerts_sent)، وإلا ضاع التنبيه بقية اليوم عند أي فشل قناة.
      const mark = (kind, message, extra = {}) => {
        const dedupeKey = extra.dedupe_key || kind;
        if (sent[dedupeKey] !== body.day) {
          alerts.push({ kind, message, ...extra, dedupe_key: dedupeKey });
        }
      };
      if (balance !== undefined && balance !== null) {
        const warnAt = cfg.balance_warn_usd ?? body.balance_warn_usd ?? 10;
        const criticalAt = cfg.balance_critical_usd ?? body.balance_critical_usd ?? 5;
        if (criticalAt > 0 && balance <= criticalAt) {
          mark("balance_critical",
            "تنبيه حرج: رصيد المعالجة المتبقي ≈ $" + balance.toFixed(2)
            + " (الحد الحرج $" + criticalAt + "). اشحن الرصيد فورًا قبل أن تتوقف الخدمة المُدارة.",
            { balance_usd: balance, threshold_usd: criticalAt });
        } else if (warnAt > 0 && balance <= warnAt) {
          mark("balance_warn",
            "تنبيه: رصيد المعالجة المتبقي ≈ $" + balance.toFixed(2)
            + " (حد التنبيه $" + warnAt + "). اشحن الرصيد قبل أن تتوقف الخدمة المُدارة.",
            { balance_usd: balance, threshold_usd: warnAt });
        }
      }
      const cap = cfg.monthly_cap_usd ?? body.monthly_cap_usd;
      if (cap > 0 && month >= cap) {
        mark("cap", "بلغ إنفاق هذا الشهر $" + month.toFixed(2) + " وهو سقفك الشهري ($" + cap
          + "). أُوقفت الخدمة المُدارة تلقائيًا حتى الشهر القادم أو رفع السقف.");
      } else if (cap > 0 && month >= cap * 0.8) {
        mark("cap80", "إنفاق هذا الشهر $" + month.toFixed(2) + " (80٪ من السقف $" + cap + ").");
      }
      if (body.anomaly) {
        mark("anomaly", "استهلاك غير طبيعي: الكود " + body.code + " استهلك نحو "
          + body.anomaly + " دقيقة في ساعة واحدة.",
          { dedupe_key: "anomaly:" + body.code });
      }
      result = { month_usd: month, balance_usd: balance ?? null, alerts };
    } else if (body.op === "g_alerts_sent") {
      // تأكيد تسليم ناجح لقناة واحدة على الأقل: عندها فقط يبدأ dedupe اليوم.
      const sent = (await store.get("alerts_sent")) || {};
      for (const key of body.keys || []) {
        if (typeof key === "string" && key.length <= 80) sent[key] = body.day;
      }
      await store.put("alerts_sent", sent);
      result = { ok: true };
    } else if (body.op === "g_state") {
      result = { month_usd: (await store.get("spend:" + body.month)) || 0,
                 balance_usd: (await store.get("balance_usd")) ?? null };
    } else if (body.op === "g_set_balance") {
      await store.put("balance_usd", body.balance_usd === null ? null : Number(body.balance_usd));
      await store.delete("alerts_sent");
      result = { balance_usd: body.balance_usd };
    } else if (body.op === "rate") {
      // حدّ معدّل لكل مفتاح (IP+مسار مهشّم) في نافذة دقيقة. دفاعٌ داخل
      // الكود؛ قواعد Cloudflare WAF تبقى الطبقة الأولى (انظر DEPLOY.md).
      const rates = (await store.get("rates")) || {};
      for (const [key, entry] of Object.entries(rates)) {
        if (now - entry.start > 120000) delete rates[key];
      }
      const entry = rates[body.key];
      if (!entry || now - entry.start >= 60000) {
        rates[body.key] = { start: now, count: 1 };
        result = { ok: true };
      } else if (entry.count >= (body.limit || 60)) {
        result = { ok: false,
                   retry_after: Math.max(1, Math.ceil((entry.start + 60000 - now) / 1000)) };
      } else {
        entry.count += 1;
        result = { ok: true };
      }
      await store.put("rates", rates);
    } else if (body.op === "free_issue_claim") {
      // إصدار تلقائي: حدّ يومي + منع تكرار بنفس request_id، ذرّيًا هنا.
      const reqs = (await store.get("free_issue_reqs")) || {};
      for (const [k, v] of Object.entries(reqs)) {
        if (now - (v.t || 0) > 7 * 86400000) delete reqs[k];
      }
      const prev = reqs[body.request_id];
      if (prev && prev.code) {
        result = { ok: true, duplicate: true, code: prev.code };
      } else if (prev && now - prev.t < 300000) {
        result = { ok: false, reason: "pending" };
      } else {
        const key = "free_issue:" + body.day;
        const count = (await store.get(key)) || 0;
        if (count >= (body.cap || 20)) {
          result = { ok: false, reason: "cap", count };
        } else {
          reqs[body.request_id] = { t: now };
          await store.put({ [key]: count + 1, free_issue_reqs: reqs });
          result = { ok: true, count: count + 1 };
        }
      }
      if (result.duplicate) await store.put("free_issue_reqs", reqs);
    } else if (body.op === "free_issue_record") {
      const reqs = (await store.get("free_issue_reqs")) || {};
      reqs[body.request_id] = { t: now, code: body.code };
      await store.put("free_issue_reqs", reqs);
      result = { ok: true };
    } else if (body.op === "audit_add") {
      // 1.22.7: سجلّ عمليات الإدارة — آخر 500، بلا أي محتوى من العملاء.
      const log = (await store.get("audit")) || [];
      log.push({ t: Math.floor(now / 1000), action: String(body.action || "").slice(0, 32),
                 code: String(body.code || "").slice(0, 64),
                 detail: String(body.detail || "").slice(0, 160) });
      while (log.length > 500) log.shift();
      await store.put("audit", log);
      result = { ok: true };
    } else if (body.op === "audit_get") {
      const log = (await store.get("audit")) || [];
      result = { log: log.slice(-Math.min(500, Math.max(1, body.limit || 100))).reverse() };
    } else if (body.op === "get_flag") {
      result = {
        enabled: (await store.get("enabled")) !== false,
        config: (await store.get("config")) || {},
      };
    } else if (body.op === "set_config") {
      const next = { ...((await store.get("config")) || {}), ...body.config };
      await store.put("config", next);
      result = { config: next };
    } else if (body.op === "set_flag") {
      await store.put("enabled", Boolean(body.enabled));
      result = { enabled: Boolean(body.enabled) };
    } else {
      result = { error: "عملية غير معروفة." };
    }
    return new Response(JSON.stringify(result),
      { headers: { "content-type": "application/json" } });
  }
}

async function wallet(env, name, payload) {
  const stub = env.WALLET.get(env.WALLET.idFromName(name));
  const response = await stub.fetch("https://wallet/", {
    method: "POST", body: JSON.stringify(payload),
  });
  return response.json();
}

// تنبيه فوري مباشر: Cloudflare Email binding ``EMAIL`` إلى hello@getmaeen.com
// فقط (مقيد في wrangler.toml)، بلا سر وبلا Marketing OS. ntfy/webhook اختياريان.
const ALERT_EMAIL_TO = "hello@getmaeen.com";
const ALERT_EMAIL_FROM = "alerts@mail.getmaeen.com";
const alertsConfigured = (env) => Boolean(
  (env.EMAIL && typeof env.EMAIL.send === "function")
  || (env.ALERT_NTFY_TOPIC || "").trim()
  || ((env.ALERT_WEBHOOK_URL || "").trim().startsWith("https://")
      && (env.ALERT_WEBHOOK_SECRET || "").trim()));
async function notify(env, alerts) {
  const topic = (env.ALERT_NTFY_TOPIC || "").trim();
  const hook = (env.ALERT_WEBHOOK_URL || "").trim();
  const secret = (env.ALERT_WEBHOOK_SECRET || "").trim();
  const results = [];
  for (const alert of alerts || []) {
    const text = "معين: " + alert.message;
    if (env.EMAIL && typeof env.EMAIL.send === "function") {
      try {
        const r = await env.EMAIL.send({
          to: ALERT_EMAIL_TO,
          from: { email: ALERT_EMAIL_FROM, name: "معين — تنبيه رصيد" },
          subject: "معين: تنبيه رصيد المعالجة (" + alert.kind + ")",
          text: text + "\nالرصيد التقديري: "
            + (alert.balance_usd ?? "غير معروف") + " دولار"
            + (alert.threshold_usd != null
              ? "\nالحد: " + alert.threshold_usd + " دولار" : ""),
        });
        results.push({ channel: "email", kind: alert.kind, ok: true,
                       message_id: r && r.messageId || null });
      } catch (err) {
        results.push({ channel: "email", kind: alert.kind, ok: false,
                       error: String(err && err.message || err),
                       code: err && err.code || null });
      }
    }
    if (topic) {
      try {
        const r = await fetch("https://ntfy.sh/" + encodeURIComponent(topic), {
          method: "POST", body: text,
          headers: { Title: "Maeen alert", Priority: "high", Tags: "warning" },
          signal: AbortSignal.timeout(4000),
        });
        results.push({ channel: "ntfy", kind: alert.kind, ok: r.ok, status: r.status });
      } catch (err) {
        results.push({ channel: "ntfy", kind: alert.kind, ok: false, error: String(err) });
      }
    }
    if (hook) {
      if (!hook.startsWith("https://")) {
        results.push({ channel: "webhook", kind: alert.kind, ok: false,
                       error: "ALERT_WEBHOOK_URL يجب أن يكون https" });
      } else if (!secret) {
        results.push({ channel: "webhook", kind: alert.kind, ok: false,
                       error: "ALERT_WEBHOOK_SECRET غير مضبوط" });
      } else {
        try {
          const r = await fetch(hook, {
            method: "POST",
            headers: { "content-type": "application/json", "x-alert-secret": secret },
            body: JSON.stringify({ text, kind: alert.kind,
              balance_usd: alert.balance_usd ?? null,
              threshold_usd: alert.threshold_usd ?? null }),
            signal: AbortSignal.timeout(8000),
          });
          results.push({ channel: "webhook", kind: alert.kind, ok: r.ok, status: r.status });
        } catch (err) {
          results.push({ channel: "webhook", kind: alert.kind, ok: false, error: String(err) });
        }
      }
    }
  }
  return results;
}

// 1.22.7: من فعل ماذا ومتى — شحنٌ أو إلغاءٌ أو تصفير لا يُرى أثره إلا في
// النتيجة، والسؤال «من شحن هذا الكود 300 دقيقة؟» كان بلا جواب. فشل السجلّ لا
// يُفشل العملية نفسها.
async function adminLog(env, action, code = "", detail = "") {
  if (!env.WALLET) return;
  try {
    await wallet(env, "__global__", { op: "audit_add", action, code, detail });
  } catch (err) {
    console.error("admin log failed", action, err && err.message);
  }
}

async function globalConfig(env) {
  const state = await wallet(env, "__global__", { op: "get_flag" });
  return { enabled: state.enabled, ...resolveConfig(env, state.config) };
}

function estimateInputUnits(body) {
  // تقدير متحفّظ للحجز فقط — الخصم النهائي من usage الفعلي.
  let inputTokens = 0;
  const addText = (text) => { inputTokens += Math.ceil(String(text || "").length / 2); };
  if (typeof body.system === "string") addText(body.system);
  else if (Array.isArray(body.system)) body.system.forEach((b) => addText(b && b.text));
  for (const message of body.messages) {
    const content = message && message.content;
    if (typeof content === "string") addText(content);
    else if (Array.isArray(content)) {
      for (const part of content) {
        addText(part && part.text);
      }
    }
  }
  return inputTokens;
}
const estimateUnits = (body, maxTokens) =>
  estimateInputUnits(body) + OUTPUT_WEIGHT * maxTokens;

// كتل text فقط: قرار الخصوصية أن الصور لا تخرج من الجهاز، فيرفض
// الخادم كتل image وdocument وtool_result وغيرها — حتى من نسخة
// تطبيق قديمة ما زالت تحاول إرسال اللقطات.
function validManagedContent(input) {
  const textBlock = (b) => b && typeof b === "object" && b.type === "text"
    && typeof b.text === "string";
  if (input.system !== undefined && typeof input.system !== "string"
      && !(Array.isArray(input.system) && input.system.every(textBlock))) return false;
  return input.messages.every((message) => {
    if (!message || typeof message !== "object") return false;
    if (!["user", "assistant"].includes(message.role)) return false;
    if (typeof message.content === "string") return true;
    if (!Array.isArray(message.content) || !message.content.length) return false;
    return message.content.every((part) => textBlock(part));
  });
}

async function managedAuth(request, env) {
  // كود + جهاز + حالة الكود. يعيد ``{ error }`` أو ``{ code, stored }``.
  const fail = (status, type, message) =>
    ({ error: managedError(status, type, message) });
  const code = (request.headers.get("x-api-key") || "").trim().toUpperCase();
  const device = (request.headers.get("x-device") || "").trim();
  if (!validCode(code) || !validDevice(device)) {
    return fail(401, "authentication_error",
      "كود التفعيل أو معرّف الجهاز ناقص.");
  }
  const stored = await env.LICENSES.get(code, "json");
  if (!stored) {
    return fail(401, "authentication_error", "كود التفعيل غير معروف.");
  }
  const matrix = planOf(stored);
  if (matrix ? !matrix.managed : !stored.managed) {
    return fail(403, "permission_error",
      "هذا الكود لا يشمل معالجة بالذكاء الاصطناعي من معين. استخدم مفتاحك الخاص أو المعالجة المحلية.");
  }
  // 1.22.6: الإلغاء والأجهزة من كائن الكود لا من مرآة KV — كودٌ أُلغي للتوّ
  // لا يواصل الاستهلاك حتى تلحق المرآة.
  const state = env.WALLET
    ? await wallet(env, code, { op: "lic_state", seed: licenseStateOf(stored) })
    : licenseStateOf(stored);
  if (state.revoked) {
    return fail(403, "permission_error", "أُلغي هذا الكود. راجع المزوّد.");
  }
  if (!state.activated_at) {
    return fail(403, "permission_error", "فعّل الكود أولًا من نافذة التفعيل.");
  }
  const now = Math.floor(Date.now() / 1000);
  if (now > state.activated_at + effectiveDays(stored) * 86400) {
    return fail(403, "permission_error", "انتهت مدّة هذا الكود.");
  }
  if (!state.devices.includes(device)
      || state.devices.indexOf(device) >= effectiveMaxDevices(stored)) {
    return fail(403, "permission_error", "هذا الجهاز غير مرتبط بالكود أو تجاوز حد أجهزة الباقة.");
  }
  return { code, stored: { ...stored, activated_at: state.activated_at } };
}

// رصيد الكود دون استهلاك: يستعمله التطبيق ليعرضه للمستخدم.
async function managedBalance(request, env) {
  if (!env.WALLET) {
    return managedError(500, "api_error",
      "الخدمة المُدارة غير مهيّأة على الخادم بعد.");
  }
  const auth = await managedAuth(request, env);
  if (auth.error) return auth.error;
  const cfg = await globalConfig(env);
  await ensureFreeMonthly(env, auth.code, auth.stored);
  const info = await wallet(env, auth.code, { op: "get" });
  const remaining = Math.max(0, toMinutes(info.units, cfg.units_per_minute));
  return json({
    credit_minutes: remaining,
    managed_remaining: remaining,
    watermark: false,
    tier: auth.stored.tier || "managed",
    reset_date: auth.stored.tier === "free" ? nextResetEpoch() : null,
    enabled: cfg.enabled,
    expires_at: auth.stored.activated_at + effectiveDays(auth.stored) * 86400,
  });
}

// بوّابة عامة قبل أي نداء: سقف الإنفاق الشهري + حدّ التزامن العام.
async function withGate(request, env, ctx, handler) {
  if (!env.WALLET) return handler();
  const cfg = await globalConfig(env);
  const gate = await wallet(env, "__global__", {
    op: "g_enter", month: monthKey(), max: num(env.MAX_GLOBAL_CONCURRENT, 8),
  });
  if (cfg.monthly_cap_usd > 0 && gate.month_usd >= cfg.monthly_cap_usd) {
    if (gate.id) await wallet(env, "__global__", { op: "g_exit", id: gate.id });
    return managedError(503, "overloaded_error",
      "الخدمة المُدارة بلغت حدّها الشهري. حاول لاحقًا أو راسل المزوّد.");
  }
  if (!gate.ok) {
    return managedError(429, "rate_limit_error",
      "الخدمة مزدحمة الآن. أعد المحاولة بعد لحظات.", { "retry-after": "6" });
  }
  try {
    return await handler();
  } finally {
    await wallet(env, "__global__", { op: "g_exit", id: gate.id });
  }
}

async function managedUsage(request, env) {
  if (!env.WALLET) {
    return managedError(500, "api_error", "الخدمة المُدارة غير مهيّأة على الخادم بعد.");
  }
  const auth = await managedAuth(request, env);
  if (auth.error) return auth.error;
  const cfg = await globalConfig(env);
  await ensureFreeMonthly(env, auth.code, auth.stored);
  const info = await wallet(env, auth.code, { op: "get_log" });
  const calls = (info.log || []).map((entry) => ({
    at: Math.floor(cleanUnits(entry && entry.t) / 1000),
    minutes: Math.round(
      (cleanUnits(entry && entry.u) / cfg.units_per_minute) * 100) / 100,
  }));
  return json({
    credit_minutes: Math.max(0, toMinutes(info.units, cfg.units_per_minute)),
    expires_at: auth.stored.activated_at + effectiveDays(auth.stored) * 86400,
    calls,
  });
}

// إعادة نداء مُدار اكتمل وخصم: لا نداء جديد ولا خصم ثانٍ. نتيجة
// النداء لا تُحفظ على الخادم (وعد الخصوصية)، فلا تُعاد للعميل؛
// يُقال صراحة إنه اكتمل وخُصم وأن إعادة يدوية ستخصم من جديد.
function idemCompleted(units, upm) {
  return managedError(409, "api_error",
    "هذا الطلب اكتمل وخُصم من رصيدك من قبل، ولم يُخصم شيء إضافي "
    + "الآن. نتيجته لا تُحفظ على الخادم فلا يمكن إعادتها؛ إن أعدت "
    + "الطلب يدويًا فسيُخصم من جديد.",
    { "x-maeen-credit-minutes": String(toMinutes(units, upm)) });
}

async function managedMessages(request, env, ctx) {
  if (!env.WALLET || !env.ANTHROPIC_API_KEY) {
    return managedError(500, "api_error",
      "الخدمة المُدارة غير مهيّأة على الخادم بعد.");
  }
  const flag = await globalConfig(env);
  if (!flag.enabled) {
    return managedError(503, "overloaded_error",
      "الخدمة المُدارة متوقفة مؤقتًا. حاول لاحقًا.");
  }

  const auth = await managedAuth(request, env);
  if (auth.error) return auth.error;
  const { code } = auth;

  const length = Number(request.headers.get("content-length") || 0);
  if (length > MAX_BODY_BYTES) {
    return managedError(413, "request_too_large", "الطلب أكبر من الحد المسموح.");
  }
  const raw = await request.text();
  if (raw.length > MAX_BODY_BYTES) {
    return managedError(413, "request_too_large", "الطلب أكبر من الحد المسموح.");
  }
  let input;
  try {
    input = JSON.parse(raw);
  } catch (err) {
    return managedError(400, "invalid_request_error", "طلب غير صالح.");
  }
  if (input.stream) {
    return managedError(400, "invalid_request_error", "البثّ غير مدعوم في الخدمة المُدارة.");
  }
  if (!Array.isArray(input.messages) || !input.messages.length) {
    return managedError(400, "invalid_request_error", "الرسائل ناقصة.");
  }
  if (!validManagedContent(input)) {
    return managedError(400, "invalid_request_error",
      "محتوى غير مدعوم في الخدمة المُدارة: النص فقط يُرسَل؛ الصور تُقرأ محليًا ولا تُرسَل. حدّث التطبيق.");
  }
  // قائمة بيضاء: لا أدوات ولا ميزات أخرى تُستهلك على حسابنا، والنموذج مفروض.
  const outgoing = { model: env.MANAGED_MODEL || "claude-sonnet-5" };
  for (const key of MANAGED_KEYS) {
    if (key in input) outgoing[key] = input[key];
  }
  outgoing.max_tokens = Math.min(
    num(env.MAX_OUTPUT_TOKENS, 16000),
    Math.max(1, Math.floor(Number(input.max_tokens) || 1024)));

  await ensureFreeMonthly(env, code, auth.stored);
  // مفتاح منع تكرار النداء المنطقي (عميل قديم بلا مفتاح يعمل كما
  // كان، بلا حماية من خصم مضاعف عند إعادته بعد انقطاع).
  const idemRaw = (request.headers.get("x-maeen-idempotency-key") || "").trim();
  const idem = /^[A-Za-z0-9._-]{8,128}$/.test(idemRaw) ? idemRaw : null;
  if (idem) {
    const prior = await wallet(env, code, { op: "idem_check", idem });
    if (prior.state === "done") {
      return idemCompleted(prior.units, flag.units_per_minute);
    }
  }
  // تقليص الخرج بما يسعه الرصيد: رصيدٌ صغير لا يفتح نداءً ضخمًا، بل
  // نداءً على قدره. دخلٌ وحده أكبر من الرصيد يُرفض قبل أي خصم.
  const balance = await wallet(env, code, { op: "get" });
  const inputUnits = estimateInputUnits(outgoing);
  const affordable = Math.floor((balance.units - inputUnits) / OUTPUT_WEIGHT);
  if (affordable < 1) {
    return managedError(402, "billing_error",
      auth.stored.tier === "free"
        ? "نفدت دقائق الخطة المجانية هذا الشهر. تتجدد في "
          + new Date(nextResetEpoch() * 1000).toISOString().slice(0, 10)
          + "، ويمكنك المتابعة بالمعالجة المحلية الآن."
        : "رصيد الدقائق لا يكفي هذا الطلب. انتظر تجدد الدقائق أو تابع بالمعالجة المحلية.");
  }
  outgoing.max_tokens = Math.min(outgoing.max_tokens, affordable);
  const hold = await wallet(env, code, {
    op: "reserve", want: estimateUnits(outgoing, outgoing.max_tokens),
    max_concurrent: num(env.MAX_CONCURRENT, 3),
    hour_limit_units: Math.round(
      (flag.hourly_limit_minutes || 0) * flag.units_per_minute),
    ...(idem ? { idem } : {}),
  });
  if (!hold.ok && hold.reason === "duplicate") {
    return idemCompleted(hold.units, flag.units_per_minute);
  }
  if (!hold.ok && hold.reason === "pending") {
    return managedError(429, "rate_limit_error",
      "الطلب نفسه ما زال جاريًا. انتظر قليلًا ثم أعد المحاولة.",
      { "retry-after": "5" });
  }
  if (!hold.ok && hold.reason === "duplicate_unknown") {
    return managedError(409, "api_error",
      "طلبٌ سابق بهذا المفتاح انقطع بعد حجز تقديره من رصيدك، فلا "
      + "يُعاد تنفيذه تلقائيًا حتى لا يُخصم مرتين. لم يُخصم شيء "
      + "إضافي الآن؛ راجع رصيدك ثم أعد الطلب يدويًا إن لزم.");
  }
  if (!hold.ok) {
    if (hold.reason === "hourly") {
      return managedError(429, "rate_limit_error",
        "بلغ هذا الكود حدّ الاستهلاك الساعي. أعد المحاولة لاحقًا أو راسل المزوّد.",
        { "retry-after": String(hold.retry_after || 3600) });
    }
    return hold.reason === "busy"
      ? managedError(429, "rate_limit_error",
          "طلبات متزامنة كثيرة لهذا الكود. أعد المحاولة بعد لحظات.",
          { "retry-after": "5" })
      : managedError(402, "billing_error",
          auth.stored.tier === "free"
            ? "نفدت دقائق الخطة المجانية هذا الشهر. تتجدد في "
              + new Date(nextResetEpoch() * 1000).toISOString().slice(0, 10)
              + "، ويمكنك المتابعة بالمعالجة المحلية الآن."
            : "نفدت دقائق المعالجة. انتظر تجددها أو تابع بالمعالجة المحلية.");
  }
  const settle = (extra) =>
    wallet(env, code, { op: "settle", id: hold.id, take: hold.take, ...extra });

  const headers = {
    "content-type": "application/json",
    "x-api-key": env.ANTHROPIC_API_KEY.trim(),
    "anthropic-version": request.headers.get("anthropic-version") || "2023-06-01",
  };
  if (env.ANTHROPIC_WORKSPACE_ID) {
    headers["anthropic-workspace-id"] = env.ANTHROPIC_WORKSPACE_ID.trim();
  }

  let upstream, text;
  const budget = Math.min(MANAGED_BUDGET_MS, num(env.MANAGED_BUDGET_MS, MANAGED_BUDGET_MS));
  const deadline = Date.now() + budget;
  try {
    const payload = JSON.stringify(outgoing);
    for (let attempt = 0; ; attempt++) {
      upstream = await fetch("https://api.anthropic.com/v1/messages", {
        method: "POST", headers, body: payload,
        signal: AbortSignal.timeout(Math.max(1000, deadline - Date.now())),
      });
      text = await upstream.text();
      // ازدحام عند Claude: ننتظر ونعيد بدل أن يرى العميل خطأً عابرًا.
      if (![429, 503, 529].includes(upstream.status) || attempt >= 3) break;
      const wait = Math.min(15, Number(upstream.headers.get("retry-after")) || (2 ** attempt) * 2);
      // لا إعادة إن لم يبقَ من الميزانية ما يكفي نداءً ذا معنى: يعود الخطأ
      // العابر للتطبيق (وهو يعيد المحاولة) بدل أن ننتظر حتى يقطع هو.
      if (deadline - Date.now() < wait * 1000 + MIN_ATTEMPT_MS) break;
      await new Promise((resolve) => setTimeout(resolve, wait * 1000));
    }
  } catch (err) {
    // الطلب أُرسل: المهلة/الانقطاع لا يعني أن المزوّد لم يخصم. التسوية
    // بالتقدير المحجوز لا بصفر، وإلا صار قطع الاتصال استهلاكًا مجانيًّا.
    await settle({ actual: hold.take, counted: true,
      idem_result: { status: 502 } });
    return managedError(502, "api_error", "تعذّر الوصول إلى خدمة المعالجة. أعد المحاولة.");
  }

  if (!upstream.ok) {
    await settle({ actual: 0 });
    // خطأ في مفتاحنا لا في عميل: لا يُنقل إليه نصّه الذي يوحي له بتغيير مفتاحه.
    const ours = upstream.status === 401 || upstream.status === 403 ||
      (upstream.status === 400 && /workspace/i.test(text));
    if (ours) {
      console.error("managed upstream rejected server key", upstream.status, text.slice(0, 300));
      return managedError(502, "api_error", "عطل في إعداد الخدمة المُدارة. أخبر المزوّد.");
    }
    return new Response(text, { status: upstream.status, headers: {
      "content-type": "application/json; charset=utf-8",
      ...(upstream.headers.get("retry-after")
          ? { "retry-after": upstream.headers.get("retry-after") } : {}),
    } });
  }

  let usage = null;
  try {
    usage = JSON.parse(text).usage || null;
  } catch (err) { /* ردٌّ سليم الحالة بلا usage مفهوم: نخصم المحجوز */ }
  // عدّادات usage شاذة (نص/سالب/NaN) لا تسمّم الخصم: كلٌّ منها
  // يُنقّى وحده، وغياب usage كله يعني خصم المحجوز كما كان.
  const inTokens = usage
    ? cleanUnits(usage.input_tokens)
      + cleanUnits(usage.cache_creation_input_tokens)
      + cleanUnits(usage.cache_read_input_tokens) : 0;
  const outTokens = usage ? cleanUnits(usage.output_tokens) : 0;
  const after = await settle({
    actual: usage ? inTokens + OUTPUT_WEIGHT * outTokens : hold.take,
    in_tokens: inTokens, out_tokens: outTokens, counted: true,
    idem_result: { status: 200 },
  });
  // إنفاق عام + تنبيهات (الرصيد، السقف، الاستهلاك الشاذّ). لا يؤخّر الردّ.
  const spendTask = (async () => {
    const hourMinutes = (after.hour_units || 0) / flag.units_per_minute;
    const recorded = await wallet(env, "__global__", {
      op: "g_record", usd: usdCost(inTokens, outTokens, flag),
      month: monthKey(), day: dayKey(), code,
      anomaly: flag.anomaly_minutes_per_hour > 0
        && hourMinutes > flag.anomaly_minutes_per_hour ? Math.round(hourMinutes) : 0,
      balance_warn_usd: flag.balance_warn_usd,
      balance_critical_usd: flag.balance_critical_usd,
      monthly_cap_usd: flag.monthly_cap_usd,
    });
    const results = await notify(env, recorded.alerts);
    const delivered = new Set(results.filter((r) => r.ok).map((r) => r.kind));
    const keys = (recorded.alerts || [])
      .filter((a) => delivered.has(a.kind)).map((a) => a.dedupe_key || a.kind);
    if (keys.length) {
      await wallet(env, "__global__",
        { op: "g_alerts_sent", keys, day: dayKey() });
    }
  })().catch(() => {});
  if (ctx && ctx.waitUntil) ctx.waitUntil(spendTask);
  return new Response(text, { status: 200, headers: {
    "content-type": "application/json; charset=utf-8",
    "x-maeen-credit-minutes": String(Math.max(0, toMinutes(after.units, flag.units_per_minute))),
  } });
}

// ── إحصاءات الاستخدام ─────────────────────────────────────────────
// التطبيق يرسل أعدادًا مجمّعة (core/stats.to_payload). تُقبل من جهازٍ
// مربوطٍ بالكود فقط، وتُنقّى إلى قائمة حقولٍ رقمية معروفة: لا نصّ حرّ
// يُخزَّن فيظهر في صفحة الإدارة.
const USAGE_NUMBERS = ["jobs_total", "completed", "failed", "cancelled",
  "video_minutes", "processing_minutes", "average_quality", "sections", "figures",
  "questions", "this_month_jobs", "this_month_minutes", "recordings",
  "recording_minutes"];

function cleanCounts(value) {
  const out = {};
  if (!value || typeof value !== "object") return out;
  for (const [k, v] of Object.entries(value).slice(0, 16)) {
    if (/^[a-z0-9._]{1,24}$/.test(k) && Number.isFinite(+v)) {
      out[k] = Math.max(0, Math.min(1e7, +v));
    }
  }
  return out;
}

function cleanUsage(stats) {
  const out = {};
  for (const key of USAGE_NUMBERS) {
    const v = stats ? stats[key] : undefined;
    if (v === null || v === undefined || !Number.isFinite(+v)) {
      out[key] = key === "average_quality" ? null : 0;
    } else {
      out[key] = Math.max(0, Math.min(1e7, Math.round(+v * 10) / 10));
    }
  }
  out.formats = cleanCounts(stats && stats.formats);
  out.features = cleanCounts(stats && stats.features);
  const day = String((stats && stats.last_job_day) || "");
  out.last_job_day = /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : "";
  return out;
}

async function reportStats(request, env) {
  const body = await readJson(request);
  if (!body) return json({ error: "طلبٌ غير مفهوم." }, 400);
  const code = normCode(body.code);
  const { device, stats } = body;
  if (!validCode(code) || !validDevice(device) || !stats || typeof stats !== "object") {
    return json({ error: "طلبٌ ناقص." }, 400);
  }
  const stored = await env.LICENSES.get(code, "json");
  if (!stored) return json({ error: "كود التفعيل غير معروف." }, 404);
  if (!deviceListOf(stored).includes(device)) {
    return json({ error: "هذا الجهاز غير مربوط بالكود." }, 403);
  }
  // 1.22.4: في مفتاحٍ مستقل، وسجلّ الترخيص **لا يُمسّ**. كانت الإحصاءات تُحفظ
  // داخله فيُعاد كتابته كاملًا بعد كل مهمّة — بنسخةٍ قد تسبق إلغاءً أو تصفيرًا.
  // المفتاح طرفٌ من بصمة الجهاز: يكفي للتمييز ولا يُظهر البصمة كاملة.
  const version = String(body.app_version || "");
  await env.LICENSES.put(usageKey(code, device), JSON.stringify({
    ...cleanUsage(stats), reported_at: Math.floor(Date.now() / 1000),
    // نصٌّ من جهاز العميل يُعرض في صفحة الإدارة: شكل رقم إصدار أو لا شيء.
    app_version: VERSION_RE.test(version) ? version : "",
  }));
  return json({ ok: true });
}

// كل مفاتيح مساحة KV، صفحةً صفحة. ``list`` يعيد 1000 على الأكثر في النداء.
async function listAllKeys(env, prefix) {
  const names = [];
  let cursor;
  do {
    const batch = await env.LICENSES.list({ limit: 1000, cursor, prefix });
    for (const key of batch.keys) names.push(key.name);
    cursor = batch.list_complete ? undefined : batch.cursor;
  } while (cursor);
  return names;
}

// قراءات متوازية على دفعات: نداءٌ لكل مفتاح بالتتابع كان يجعل زمن فتح صفحة
// الإدارة يكبر خطّيًّا مع عدد الأكواد.
async function mapInBatches(items, size, worker) {
  const out = [];
  for (let i = 0; i < items.length; i += size) {
    out.push(...await Promise.all(items.slice(i, i + size).map(worker)));
  }
  return out;
}

function usageTotals(rows) {
  const now = Math.floor(Date.now() / 1000);
  const t = { users: 0, active_30d: 0, jobs_total: 0, completed: 0, failed: 0,
              video_minutes: 0, this_month_jobs: 0, recordings: 0, questions: 0,
              average_quality: null };
  let qSum = 0, qN = 0;
  for (const row of rows) {
    const devices = Object.values(row.usage || {});
    if (!devices.length) continue;
    t.users += 1;
    if (devices.some((d) => now - (d.reported_at || 0) < 30 * 86400 && d.jobs_total)) {
      t.active_30d += 1;
    }
    for (const d of devices) {
      for (const k of ["jobs_total", "completed", "failed", "video_minutes",
                       "this_month_jobs", "recordings", "questions"]) t[k] += +d[k] || 0;
      if (d.average_quality !== null && d.average_quality !== undefined && d.completed) {
        qSum += d.average_quality * d.completed; qN += d.completed;
      }
    }
  }
  t.video_minutes = Math.round(t.video_minutes * 10) / 10;
  t.average_quality = qN ? Math.round(10 * qSum / qN) / 10 : null;
  return t;
}

const RATE_LIMITS = [
  [/^\/(activate|recheck)$/, 20],
  [/^\/admin(\/|$)/, 120],
  [/^\/v1\/messages$/, 180],
  [/^\/stats$/, 60],
  [/^\/managed\//, 120],
];
async function rateLimited(request, env, path) {
  if (!env.WALLET || request.method === "GET" && path === "/admin") return null;
  const rule = RATE_LIMITS.find(([re]) => re.test(path));
  if (!rule) return null;
  try {
    const ip = request.headers.get("cf-connecting-ip") || "unknown";
    const digest = await crypto.subtle.digest(
      "SHA-256", new TextEncoder().encode(ip + ":" + path));
    const key = [...new Uint8Array(digest)].slice(0, 12)
      .map((b) => b.toString(16).padStart(2, "0")).join("");
    const verdict = await wallet(env, "__global__",
      { op: "rate", key, limit: rule[1] });
    if (!verdict.ok) {
      return json({ error: "طلبات كثيرة. أعد المحاولة بعد لحظات." }, 429);
    }
  } catch (err) { /* فشل العدّاد لا يُوقف الخدمة؛ WAF هو الطبقة الأولى */ }
  return null;
}

async function route(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname.replace(/\/+$/, "") || "/";
    const limited = await rateLimited(request, env, path);
    if (limited) return limited;

    if (request.method === "POST" && path === "/activate") {
      return activate(request, env, false);
    }
    if (request.method === "POST" && path === "/recheck") {
      return activate(request, env, true);
    }
    if (request.method === "POST" && path === "/stats") {
      return reportStats(request, env);
    }

    if (request.method === "POST" && path === "/v1/messages") {
      // 1.22.4: إن قطع العميل اتصاله تُلغى مهام الطلب فورًا. ``waitUntil``
      // يمهل النداء 30 ثانية ليكتمل ويُسوّى بدل أن يبقى حجزه عالقًا.
      const task = withGate(request, env, ctx, () => managedMessages(request, env, ctx));
      if (ctx && ctx.waitUntil) ctx.waitUntil(task.then(() => {}, () => {}));
      return task;
    }
    if (request.method === "GET" && path === "/managed/balance") {
      return managedBalance(request, env);
    }
    if (request.method === "GET" && path === "/managed/usage") {
      return managedUsage(request, env);
    }
    if (request.method === "GET" && path === "/privacy") {
      return page(PRIVACY_PAGE, env);
    }
    if (request.method === "GET" && path === "/terms") {
      return page(TERMS_PAGE, env);
    }

    // صفحة الإدارة الكاملة لا تُسلَّم بلا رمز؛ /admin هيكل دخول فقط،
    // والهيكل يجلب /admin/page باعتماد Bearer بعد إدخال الرمز.
    if (request.method === "GET" && path === "/admin") {
      return new Response(ADMIN_SHELL, {
        headers: { ...HTML_HEADERS, "cache-control": "no-store" },
      });
    }

    // تشخيصٌ بلا أسرار: يقول إن كان السرّ مضبوطًا أصلًا على الخادم. بلا رمز
    // (1.22.4) لا يعود إلا ما تحتاجه أدوات النشر لتعرف أن الإعداد اكتمل؛
    // النموذج والتسعير والتنبيهات للمشرف وحده.
    if (request.method === "GET" && path === "/admin/status") {
      const status = {
        admin_token_set: Boolean((env.ADMIN_TOKEN || "").trim()),
        signing_key_set: Boolean(env.LICENSE_PRIVATE_KEY),
        kv_bound: Boolean(env.LICENSES),
        wallet_bound: Boolean(env.WALLET),
        anthropic_key_set: Boolean(env.ANTHROPIC_API_KEY),
      };
      if (!isAdmin(request, env)) return json(status);
      return json({
        ...status,
        managed_model: env.MANAGED_MODEL || "claude-sonnet-5",
        alerts_configured: alertsConfigured(env),
        units_per_minute: (env.WALLET ? await globalConfig(env)
                                      : resolveConfig(env)).units_per_minute,
      });
    }

    if (path.startsWith("/admin")) {
      const issuer = request.method === "POST" && path === "/admin/codes" && isIssuer(request, env);
      if (!isAdmin(request, env) && !issuer) {
        return json({
          error: (env.ADMIN_TOKEN || "").trim()
            ? "رمز الإدارة غير صحيح."
            : "لم يُضبط ADMIN_TOKEN على الخادم بعد.",
        }, 401);
      }

      if (request.method === "GET" && path === "/admin/page") {
        return new Response(ADMIN_PAGE, {
          headers: { ...HTML_HEADERS, "cache-control": "no-store" },
        });
      }

      if (request.method === "POST" && path === "/admin/codes") {
        let body = (await readJson(request)) || {};
        if (issuer) {
          // الرمز المحدود لا يختار: خطة مجانية، كود واحد، جهاز واحد،
          // بلا كود مخصّص ولا رصيد إضافي، وrequest_id إلزامي لمنع التكرار.
          const requestId = String(body.request_id || "").trim();
          if (!/^[A-Za-z0-9._-]{8,128}$/.test(requestId)) {
            return json({ error: "request_id مطلوب (8-128 حرفًا) لمنع تكرار الإصدار." }, 400);
          }
          if (!env.WALLET) return json({ error: "المحفظة غير مربوطة بعد." }, 500);
          const capRaw = Number(env.FREE_CODE_DAILY_CAP);
          const cap = Number.isFinite(capRaw) && capRaw > 0
            ? Math.min(1000, Math.floor(capRaw)) : 20;
          const claim = await wallet(env, "__global__", {
            op: "free_issue_claim", request_id: requestId, cap,
            day: new Date().toISOString().slice(0, 10) });
          if (claim.duplicate) return json({ ok: true, codes: [claim.code], duplicate: true });
          if (!claim.ok && claim.reason === "cap") {
            return json({ error: `وصلنا حد أكواد الخطة المجانية اليوم (${cap}).` }, 429);
          }
          if (!claim.ok) return json({ error: "طلب إصدار بنفس request_id جارٍ، أعد المحاولة." }, 409);
          body = { count: 1, tier: "free", managed: true, max_devices: 1,
                   // مدّة المجانية ثابتة خادميًا ولو أرسل العميل 7.
                   days: FREE_PLAN_DAYS, max_days: FREE_PLAN_DAYS,
                   plan: "مجاني · 30 دقيقة شهريًا",
                   note: String(body.note || "تعليق «تجربة»").slice(0, 120),
                   request_id: requestId };
        }
        if ((body.managed || body.tier === "free"
             || body.tier === "education") && !env.WALLET) {
          return json({ error: "المحفظة غير مربوطة بعد — انشر الخادم بالإعداد الجديد." }, 500);
        }
        // رصيد إصدار شاذ (سالب/NaN/فلكي) يُرفض قبل إنشاء أي كود،
        // لا يُبتلع بصمت فيخرج كود مُدار برصيد صفر أو سالب.
        if (body.credit_minutes !== undefined
            && body.credit_minutes !== null && body.credit_minutes !== "") {
          const asked = Number(body.credit_minutes);
          if (!Number.isFinite(asked) || asked < 0 || asked > 100000) {
            return json({ error: "عدد دقائق الرصيد غير صالح." }, 400);
          }
        }
        const count = clampInt(body.count, 1, 50, 1);
        let codes;
        if (body.code) {
          // كودٌ مخصّص: شكله يُفحص، ولا يُكتب فوق كودٍ قائم (كان يمحو تفعيله بصمت).
          const custom = normCode(body.code);
          // حدّ أدنى للكود المخصّص عند الإصدار فقط (الأكواد القائمة لا
          // تتأثر): كودٌ قصير يُخمَّن على /activate بلا كلفة.
          if (!validCode(custom) || custom.replace(/-/g, "").length < 16) {
            return json({ error: "الكود المخصّص قصير: 16 حرفًا على الأقل." }, 400);
          }
          if (await env.LICENSES.get(custom)) {
            return json({ error: "هذا الكود موجود من قبل." }, 409);
          }
          if (env.WALLET) {
            await wallet(env, custom, { op: "lic_clear" });
            await wallet(env, custom, { op: "wallet_clear" });
          }
          codes = [custom];
        } else {
          codes = newCodes(count);
        }
        // المجانية 365 يومًا مهما أرسل العميل (7 أو غيرها) — في كل مسار.
        const days = body.tier === "free" ? FREE_PLAN_DAYS
          : clampInt(body.days, 1, 36500, 7);
        const matrix = PLAN_MATRIX[body.tier] || null;
        const record = {
          days, max_days: body.tier === "free" ? FREE_PLAN_DAYS
            : clampInt(body.max_days, 1, 36500, days),
          recheck_days: clampInt(body.recheck_days, 0, 365, 7),
          grace_days: clampInt(body.grace_days, 7, 90, 7),
          plan: body.tier === "free" ? "مجاني · 30 دقيقة شهريًا"
            : String(body.plan || "").slice(0, 80),
          note: String(body.note || "").slice(0, 120),
          ...(["trial", "solo", "team", "managed", "free", "education"].includes(body.tier)
              ? { tier: body.tier } : {}),
          max_devices: matrix ? matrix.devices : clampInt(body.max_devices, 1, 50, 1),
          ...((matrix ? matrix.managed : body.managed) ? { managed: true } : {}),
          ...(body.tier === "free" ? { free_monthly_minutes: FREE_MONTHLY_MINUTES } : {}),
          created_at: Math.floor(Date.now() / 1000),
        };
        // الافتراضي وعد الباقة بالضبط؛ رصيد صريح من المشرف وحده
        // (تناسب/اختبار) يغيّر منحة الإصدار، وحد الأجهزة لا يتغير.
        const credit = body.credit_minutes !== undefined
            && body.credit_minutes !== null && body.credit_minutes !== ""
          ? Number(body.credit_minutes)
          : (matrix ? matrix.managed_minutes : 0);
        for (const code of codes) {
          await env.LICENSES.put(code, JSON.stringify(record));
          if (env.WALLET) {
            // إصدار جديد لا يرث رصيد تجسيد سابق للاسم نفسه.
            await wallet(env, code, { op: "wallet_clear" });
          }
          if (body.tier === "free") {
            // يُثبَّت شهر التجدد من الإصدار: شحن لاحق قبل أول قراءة
            // لا يمحوه أول ``free_ensure``.
            await ensureFreeMonthly(env, code, record, true);
          } else if (record.managed && credit > 0) {
            await wallet(env, code, {
              op: "add",
              units: Math.round(credit * (await globalConfig(env)).units_per_minute),
            });
          }
        }
        if (issuer) {
          await wallet(env, "__global__", { op: "free_issue_record",
            request_id: body.request_id, code: codes[0] });
        }
        await adminLog(env, issuer ? "free-code-auto" : "codes",
          codes.length === 1 ? codes[0] : "",
          `${codes.length} كود · ${record.tier || "—"} · ${record.days} يومًا · `
          + `${record.max_devices} جهاز`
          + (record.managed ? ` · رصيد ${credit} د` : "")
          + (record.note ? ` · ${record.note}` : ""));
        return json({ ok: true, codes });
      }

      if (request.method === "POST" && path === "/admin/delete") {
        const code = normCode(((await readJson(request)) || {}).code);
        if (!validCode(code)) return json({ error: "صيغة الكود غير صالحة." }, 400);
        await env.LICENSES.delete(code);
        for (const name of await listAllKeys(env, `usage:${code}:`)) {
          await env.LICENSES.delete(name);
        }
        // وحالته في الكائن: كودٌ يُعاد إصداره بالاسم نفسه يبدأ بلا
        // أجهزة وبلا رصيد أو سجلّ من تجسيده السابق.
        if (env.WALLET) {
          await wallet(env, code, { op: "lic_clear" });
          await wallet(env, code, { op: "wallet_clear" });
        }
        await adminLog(env, "delete", code);
        return json({ ok: true });
      }

      // التسعير: نقاط الدقيقة وأسعار Claude وسعر الدولار — بلا إعادة نشر.
      if (request.method === "POST" && path === "/admin/config") {
        if (!env.WALLET) return json({ error: "المحفظة غير مربوطة." }, 500);
        const body = await request.json();
        const patch = {};
        for (const key of ["units_per_minute", "price_in", "price_out", "usd_sar"]) {
          if (!(key in body)) continue;
          const value = Number(body[key]);
          if (!Number.isFinite(value) || value <= 0 || value > 1e9) {
            return json({ error: `قيمة غير صالحة: ${key}` }, 400);
          }
          patch[key] = value;
        }
        for (const key of ["monthly_cap_usd", "balance_warn_usd", "balance_critical_usd",
                           "anomaly_minutes_per_hour", "hourly_limit_minutes"]) {
          if (!(key in body)) continue;
          const value = Number(body[key]);
          if (!Number.isFinite(value) || value < 0 || value > 1e9) {
            return json({ error: `قيمة غير صالحة: ${key}` }, 400);
          }
          patch[key] = value;
        }
        if ("balance_usd" in body) {
          const raw = body.balance_usd;
          const value = raw === null || raw === "" ? null : Number(raw);
          if (value !== null && (!Number.isFinite(value) || value < 0)) {
            return json({ error: "رصيد غير صالح." }, 400);
          }
          await wallet(env, "__global__", { op: "g_set_balance", balance_usd: value });
        }
        await wallet(env, "__global__", { op: "set_config", config: patch });
        const { enabled, ...config } = await globalConfig(env);
        await adminLog(env, "config", "", Object.entries(patch)
          .map(([key, value]) => `${key}=${value}`).join(" ")
          + ("balance_usd" in body ? ` balance_usd=${body.balance_usd}` : ""));
        return json({ ok: true, config });
      }

      // شحن الرصيد بعد تأكيد التحويل. ``minutes`` سالبة للتصحيح.
      if (request.method === "POST" && path === "/admin/topup") {
        if (!env.WALLET) return json({ error: "المحفظة غير مربوطة." }, 500);
        const body = (await readJson(request)) || {};
        const code = normCode(body.code);
        const minutes = body.minutes;
        const stored = validCode(code) ? await env.LICENSES.get(code, "json") : null;
        if (!stored) return json({ error: "كود غير معروف." }, 404);
        if (!stored.managed) return json({ error: "هذا الكود ليس من باقة مُدار." }, 400);
        const amount = Number(minutes);
        if (!Number.isFinite(amount) || amount === 0 || Math.abs(amount) > 100000) {
          return json({ error: "عدد دقائق غير صالح." }, 400);
        }
        const upm = (await globalConfig(env)).units_per_minute;
        // ``request_id`` اختياري: إعادة إرسال الشحن نفسه (نقرتان/
        // انقطاع بعد التنفيذ) لا تضاعفه.
        const requestId = String(body.request_id || "").trim();
        if (requestId && !/^[A-Za-z0-9._-]{8,128}$/.test(requestId)) {
          return json({ error: "request_id غير صالح." }, 400);
        }
        const result = await wallet(env, code, {
          op: "add", units: Math.round(amount * upm),
          ...(requestId ? { idem: requestId } : {}),
        });
        const credit = toMinutes(result.units, upm);
        await adminLog(env, "topup", code,
          `${amount > 0 ? "+" : ""}${amount} د · الرصيد بعدها ${credit} د`
          + (result.duplicate ? " · مكرر لم يُنفَّذ" : ""));
        return json({ ok: true, credit_minutes: credit,
          ...(amount === 60 && ["managed", "education"].includes(stored.tier)
            ? { extra_hour_price_sar: 0 } : {}),
          ...(result.duplicate ? { duplicate: true } : {}),
          // شحن المجانية يسري حتى تجدد أول الشهر ثم يعود الرصيد
          // إلى 30 والمتبقي لا يُرحَّل — يُقال لا يُكتشف.
          ...(stored.tier === "free" ? { note:
            "رصيد الخطة المجانية يتجدد إلى 30 دقيقة أول الشهر "
            + "والمتبقي لا يُرحَّل، بما فيه هذا الشحن." } : {}) });
      }

      // تغيير باقة كود قائم (ترقية/خفض في منتصف الشهر) — سياسة
      // الرصيد معلنة في الرد لا صامتة: ترقية ترفع إلى دقائق الباقة
      // الجديدة دون مساس بشحن فوقها، خفض يقيّد إلى سقفها فورًا،
      // خفض للمجانية يصفّر إلى 30 ويبدأ تجددها الشهري، وخفض لباقة
      // بلا رصيد مُدار يجمّد الرصيد (لا يمحوه) حتى ترقية لاحقة.
      // مدّة الكود وتفعيله لا يتغيران هنا.
      if (request.method === "POST" && path === "/admin/tier") {
        if (!env.WALLET) return json({ error: "المحفظة غير مربوطة." }, 500);
        const body = (await readJson(request)) || {};
        const code = normCode(body.code);
        const tier = String(body.tier || "");
        if (!["free", "managed", "education", "solo"].includes(tier)) {
          return json({ error: "باقة غير مدعومة لتغيير الرصيد." }, 400);
        }
        const stored = validCode(code)
          ? await env.LICENSES.get(code, "json") : null;
        if (!stored) return json({ error: "كود غير معروف." }, 404);
        let asked = null;
        if (body.credit_minutes !== undefined
            && body.credit_minutes !== null && body.credit_minutes !== "") {
          asked = Number(body.credit_minutes);
          if (!Number.isFinite(asked) || asked < 0 || asked > 100000) {
            return json({ error: "عدد دقائق الرصيد غير صالح." }, 400);
          }
        }
        const upm = (await globalConfig(env)).units_per_minute;
        const prevTier = stored.tier || (stored.managed ? "managed" : "solo");
        const prevMinutes = (entitlementsFor(prevTier, stored) || {})
          .managed_minutes || 0;
        const next = { ...stored, tier };
        const matrix = PLAN_MATRIX[tier];
        next.max_devices = matrix.devices;
        let units;
        if (tier === "free") {
          next.managed = true;
          next.free_monthly_minutes = FREE_MONTHLY_MINUTES;
          next.max_devices = 1;
          next.plan = "مجاني · 30 دقيقة شهريًا";
          await env.LICENSES.put(code, JSON.stringify(next));
          units = (await ensureFreeMonthly(env, code, next, true)).units;
        } else if (tier === "solo") {
          delete next.managed;
          delete next.free_monthly_minutes;
          await env.LICENSES.put(code, JSON.stringify(next));
          units = (await wallet(env, code, { op: "get" })).units;
        } else {
          const target = asked ?? matrix.managed_minutes;
          next.managed = true;
          delete next.free_monthly_minutes;
          await env.LICENSES.put(code, JSON.stringify(next));
          // من مجانية/أدنى: منح الهدف. من أعلى: تقييد إلى الهدف.
          // صريح ``credit_minutes`` يفرض الهدف في الحالين.
          const mode = asked !== null || target < prevMinutes
            ? "cap" : "grant";
          const adjusted = await wallet(env, code, {
            op: "tier_adjust", mode,
            target_units: Math.round(target * upm) });
          // ``cap`` وحده لا يرفع رصيدًا أدنى من الهدف عند خفضٍ
          // صريح بطلب المشرف؛ الهدف الصريح يُضبط تمامًا.
          units = adjusted.units;
          if (units < Math.round(target * upm)) {
            units = (await wallet(env, code, {
              op: "tier_adjust", mode: "grant",
              target_units: Math.round(target * upm) })).units;
          }
        }
        const maxDevices = matrix.devices;
        const trimmed = await wallet(env, code, {
          op: "lic_trim", max_devices: maxDevices,
          seed: licenseStateOf(stored) });
        await env.LICENSES.put(code, JSON.stringify(
          withLicenseState(next, trimmed)));
        const credit = toMinutes(units, upm);
        await adminLog(env, "tier", code,
          `${prevTier} ← ${tier} · الرصيد ${credit} د`);
        return json({ ok: true, tier, credit_minutes: credit,
          note: tier === "free"
            ? "الرصيد 30 دقيقة يتجدد أول كل شهر والمتبقي لا يُرحَّل."
            : tier === "solo"
              ? "لا رصيد مُدار في هذه الباقة؛ الرصيد السابق مجمّد لا محذوف."
              : "طُبّق رصيد الباقة الجديدة فورًا؛ مدّة الكود لم تتغير." });
      }

      // تجربة وصول التنبيهات (بريد Cloudflare مباشر و/أو ntfy) بلا استهلاك معالجة.
      if (request.method === "POST" && path === "/admin/test-alert") {
        if (!alertsConfigured(env)) {
          return json({ error: "لم تُضبط التنبيهات: يلزم EMAIL binding أو "
            + "ALERT_NTFY_TOPIC أو ALERT_WEBHOOK_URL مع ALERT_WEBHOOK_SECRET." }, 400);
        }
        const spend = env.WALLET
          ? await wallet(env, "__global__", { op: "g_state" }) : {};
        const results = await notify(env, [{ kind: "test",
          message: "هذا تنبيه تجريبي — قناة تنبيه رصيد المعالجة تعمل.",
          balance_usd: spend.balance_usd ?? null }]);
        if (!results.length || results.some((r) => !r.ok)) {
          return json({ ok: false, results,
            error: "فشل إرسال التنبيه التجريبي إلى قناة واحدة على الأقل." }, 502);
        }
        return json({ ok: true, results });
      }

      // إيقاف طارئ للخدمة المُدارة كلها (أو إعادتها).
      if (request.method === "POST" && path === "/admin/managed-switch") {
        if (!env.WALLET) return json({ error: "المحفظة غير مربوطة." }, 500);
        const enabled = Boolean(((await readJson(request)) || {}).enabled);
        const flag = await wallet(env, "__global__", { op: "set_flag", enabled });
        await adminLog(env, "managed-switch", "", enabled ? "تشغيل" : "إيقاف طارئ");
        return json({ ok: true, ...flag });
      }

      // تصفير الأجهزة: يفكّ الربط فقط. ``activated_at`` يبقى، فلا تتجدّد
      // المدّة، ويُحصى عدد المرّات ليظهر من يكرّر الطلب.
      if (request.method === "POST" && path === "/admin/reset-device") {
        const code = normCode(((await readJson(request)) || {}).code);
        const stored = validCode(code) ? await env.LICENSES.get(code, "json") : null;
        if (!stored) return json({ error: "كود غير معروف." }, 404);
        const seed = licenseStateOf(stored);
        const state = env.WALLET
          ? await wallet(env, code, { op: "lic_reset", seed })
          : resetDevices(seed, Math.floor(Date.now() / 1000));
        await env.LICENSES.put(code, JSON.stringify(withLicenseState(stored, state)));
        await adminLog(env, "reset-device", code, `التصفير رقم ${state.resets}`);
        return json({ ok: true, resets: state.resets });
      }

      if (request.method === "POST" && path === "/admin/revoke") {
        const code = normCode(((await readJson(request)) || {}).code);
        const stored = validCode(code) ? await env.LICENSES.get(code, "json") : null;
        if (!stored) return json({ error: "كود غير معروف." }, 404);
        const seed = licenseStateOf(stored);
        // الكائن أولًا: منذ هذه اللحظة يُرفض الكود، والمرآة تلحق.
        const state = env.WALLET
          ? await wallet(env, code, { op: "lic_revoke", seed })
          : { ...seed, revoked: true };
        await env.LICENSES.put(code, JSON.stringify(withLicenseState(stored, state)));
        await adminLog(env, "revoke", code);
        return json({ ok: true });
      }

      if (request.method === "GET" && path === "/admin/log") {
        if (!env.WALLET) return json({ log: [] });
        const limit = clampInt(url.searchParams.get("limit"), 1, 500, 100);
        return json(await wallet(env, "__global__", { op: "audit_get", limit }));
      }

      if (request.method === "GET" && path === "/admin/codes") {
        // 1.22.4: كل الصفحات (كان الكود الـ1001 لا يظهر)، وقراءات متوازية،
        // وإحصاءات كل جهاز من مفتاحها المستقل ``usage:<الكود>:<الجهاز>``.
        const names = await listAllKeys(env);
        const read = async (name) => [name, await env.LICENSES.get(name, "json")];
        const rows = (await mapInBatches(
          names.filter((name) => !name.startsWith("usage:")), 40, read))
          .filter(([, record]) => record)
          .map(([name, record]) => ({ code: name, ...record,
            ...(record.tier === "free"
              ? { days: FREE_PLAN_DAYS, max_days: FREE_PLAN_DAYS } : {}),
            ...(PLAN_MATRIX[record.tier]
              ? { max_devices: PLAN_MATRIX[record.tier].devices,
                  managed: PLAN_MATRIX[record.tier].managed } : {}) }));
        const usage = {};
        for (const [name, record] of await mapInBatches(
          names.filter((name) => name.startsWith("usage:")), 40, read)) {
          const [, owner, device] = name.split(":");
          if (record && owner && device) (usage[owner] ||= {})[device] = record;
        }
        // ما حُفظ داخل السجلّ قبل 1.22.4 يبقى ظاهرًا، والأحدث يتقدّم عليه.
        for (const row of rows) row.usage = { ...(row.usage || {}), ...(usage[row.code] || {}) };
        let cfg = { enabled: true, ...resolveConfig(env) };
        const totals = { calls: 0, in_tokens: 0, out_tokens: 0, units_used: 0,
                         cost_sar: 0, minutes_used: 0, balance_minutes: 0 };
        if (env.WALLET) {
          cfg = await globalConfig(env);
          await Promise.all(rows.filter((row) => row.managed).map(async (row) => {
            try {
              const info = await wallet(env, row.code, { op: "get" });
              row.credit_minutes = toMinutes(info.units, cfg.units_per_minute);
              row.calls = info.calls;
              row.in_tokens = info.in_tokens;
              row.out_tokens = info.out_tokens;
              row.units_used = info.in_tokens + OUTPUT_WEIGHT * info.out_tokens;
              row.cost_sar = costSar(info.in_tokens, info.out_tokens, cfg);
            } catch (err) {
              row.credit_minutes = null;
            }
          }));
          for (const row of rows) {
            if (!row.managed || row.credit_minutes === null) continue;
            totals.calls += row.calls || 0;
            totals.in_tokens += row.in_tokens || 0;
            totals.out_tokens += row.out_tokens || 0;
            totals.units_used += row.units_used || 0;
            totals.balance_minutes += row.credit_minutes || 0;
          }
          totals.cost_sar = costSar(totals.in_tokens, totals.out_tokens, cfg);
          totals.minutes_used = toMinutes(totals.units_used, cfg.units_per_minute);
          totals.balance_minutes = Math.round(totals.balance_minutes * 10) / 10;
        }
        const { enabled, ...config } = cfg;
        const spend = env.WALLET
          ? await wallet(env, "__global__", { op: "g_state", month: monthKey() })
          : { month_usd: 0, balance_usd: null };
        return json({
          codes: rows, managed_enabled: enabled, config, totals, spend,
          usage_totals: usageTotals(rows),
          alerts_configured: alertsConfigured(env),
          managed_ready: Boolean(env.WALLET && env.ANTHROPIC_API_KEY),
          units_per_minute: cfg.units_per_minute,
        });
      }
    }

    return json({ error: "مسار غير معروف." }, 404);
}

export default {
  async fetch(request, env, ctx) {
    // بلا هذا يعود الخطأ إلى المستخدم كـ«1101» فقط — رقمٌ لا يشخّص شيئًا.
    try {
      if (!env.LICENSES) {
        return json({ error: "الخادم بلا قاعدة بيانات KV مربوطة." }, 500);
      }
      if (!env.LICENSE_PRIVATE_KEY) {
        return json({ error: "الخادم بلا مفتاح توقيع." }, 500);
      }
      return await route(request, env, ctx);
    } catch (err) {
      // 1.22.4: التفصيل للسجلّ وللمشرف. العميل يأخذ مرجعًا يُبحث به في السجلّ،
      // لا نصّ استثناءٍ يصف ما في داخل الخادم.
      const ref = crypto.randomUUID().slice(0, 8);
      console.error("server error", ref, err && (err.stack || err.message));
      const detail = isAdmin(request, env) ? `: ${err && err.message}` : "";
      return json({ error: `عطل في الخادم${detail} (مرجع ${ref}).` }, 500);
    }
  },
};

