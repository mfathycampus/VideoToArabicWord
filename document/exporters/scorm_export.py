"""حزمة SCORM 1.2 — الفرق بين «برنامج» و«منتج مدرسي».

منصّة التعلّم في أي مدرسة أو شركة (‏Moodle، Blackboard، Schoology،
Canvas) لا تقبل ملفًّا يُرفع ويُقرأ؛ تقبل **وحدة تعلّم** تعرف من فتحها
ومتى أتمّها وبأي درجة. وذلك هو SCORM: ملفّ ZIP فيه بيانٌ وصفيّ
(``imsmanifest.xml``) ومحتوًى يتحدّث إلى المنصّة عبر واجهة متّفق عليها.

**ولماذا 1.2 لا 2004 ولا xAPI.** ‏SCORM 1.2 هو الصيغة الوحيدة التي
تقبلها **كل** المنصّات الأربع بلا إعداد إضافي. و2004 أغنى ولا تدعمه
منصّات قائمة كثيرة، وxAPI يحتاج خادم LRS منفصلًا — أي بنيةً تحتية
جديدة، وهو بالضبط ما يجعل المدرسة تؤجّل القرار. والهدف هنا أن يرفع
المعلّم ملفًّا واحدًا فيعمل.

**وما يُبلَّغ للمنصّة مقصود ومحدود:**

* ``lesson_status`` — أتمّ الطالب الوحدة أم لا
* ``score.raw`` — درجته في أسئلة الحزمة التعليمية، إن وُجدت
* ``session_time`` — كم مكث

ولا يُرسَل شيء آخر. والمحتوى كلّه داخل الحزمة، فلا اتصال بالإنترنت ولا
مرجع خارجي — وهو شرط عملي: منصّات كثيرة تعمل خلف جدار ناريّ يمنع
الموارد الخارجية، فحزمةٌ تعتمد على CDN تخرج بيضاء عند الطالب وحده.
"""
from __future__ import annotations

import hashlib
import html
import re
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Dict, List, Optional

from config.schemas import StudyPack
from document.exporters import ExportContext, register, sanitized_context
from document.exporters import _design as D
from document.exporters._web import base_css
from utils.logger import logger

#: درجة النجاح المُبلَّغة للمنصّة. ‏70٪ عرفٌ شائع في SCORM 1.2، والمنصّة
#: تستطيع تجاوزه من إعدادها — لكن غيابه يجعلها تعتبر كل محاولة ناجحة.
MASTERY_SCORE = 70

#: صورة أكبر من هذا تُصغَّر عند نسخها للحزمة؛ دونه تُنسخ كما هي بلا إعادة ضغط.
MEDIA_COPY_LIMIT = 400 * 1024
MEDIA_MAX_WIDTH = 1600

_PLAYER_CSS = base_css() + """
body{padding-top:0}
.top{position:sticky;top:0;z-index:30;background:var(--navy);color:#fff;
  box-shadow:0 2px 12px rgba(0,0,0,.25)}
.top .row{display:flex;align-items:center;gap:14px;padding:10px 18px}
.top h1{flex:1;margin:0;font-size:1.02rem;line-height:1.4;font-weight:700;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.top .menu{display:none;background:rgba(255,255,255,.14);border:0;color:#fff;
  border-radius:8px;padding:5px 12px;cursor:pointer}
.pct{font-size:.82rem;opacity:.9;font-variant-numeric:tabular-nums;white-space:nowrap}
.bar{height:5px;background:rgba(255,255,255,.18)}
.bar i{display:block;height:100%;width:0;background:var(--accent);
  transition:width .35s}
.shell{display:grid;grid-template-columns:310px minmax(0,1fr);gap:26px;
  max-width:1280px;margin:0 auto;padding:22px 18px 70px}
aside.toc{position:sticky;top:78px;align-self:start;max-height:calc(100vh - 96px);
  overflow:auto;background:var(--card);border:1px solid var(--line);
  border-radius:var(--radius);padding:10px}
.toc ol{list-style:none;margin:0;padding:0}
.toc button{width:100%;text-align:right;display:flex;gap:10px;align-items:flex-start;
  background:none;border:0;border-radius:10px;padding:8px 10px;cursor:pointer;
  font-size:.9rem;line-height:1.6}
.toc button:hover{background:var(--soft)}
.toc button.cur{background:var(--soft);font-weight:700;color:var(--brand)}
.toc .dot{flex:none;width:24px;height:24px;border-radius:50%;margin-top:1px;
  border:2px solid var(--line);display:grid;place-items:center;font-size:.72rem;
  font-weight:700;color:var(--muted)}
.toc button.done .dot{background:var(--ok);border-color:var(--ok);color:#fff}
.toc button.cur .dot{border-color:var(--brand);color:var(--brand)}
.toc button.done.cur .dot{color:#fff}
main.stage{min-width:0}
section.unit{display:none}
section.unit.on{display:block;animation:fade .25s}
@keyframes fade{from{opacity:0;transform:translateY(6px)}to{opacity:1}}
section.unit>h2{display:flex;gap:12px;align-items:center;margin:0 0 6px;
  font-size:1.5rem;line-height:1.5;color:var(--navy)}
@media (prefers-color-scheme:dark){section.unit>h2{color:var(--ink)}}
section.unit>h2:focus{outline:none}
section.unit>h2 .num{flex:none;background:var(--accent);color:#2a1d00;
  font-size:.9rem;border-radius:999px;padding:0 12px;font-weight:800}
.summary{color:var(--muted);margin:0 0 18px}
p.para{margin:0 0 14px}
ul.bullets{margin:0 0 14px;padding-inline-start:22px}
.step{display:flex;gap:12px;align-items:flex-start;margin:0 0 12px;
  background:var(--card);border:1px solid var(--line);border-radius:14px;
  padding:10px 14px}
.step .n{flex:none;width:30px;height:30px;border-radius:50%;background:var(--navy);
  color:#fff;font-weight:700;font-size:.9rem;display:grid;place-items:center}
.step p{margin:2px 0 0}
.review{display:inline-block;margin-inline-start:6px;padding:0 6px;border-radius:6px;
  border:1px dashed var(--muted);color:var(--muted);font-size:.78rem;font-weight:400}
.note{margin:0 0 14px;padding:10px 14px;border-inline-start:5px solid var(--accent);
  background:var(--accent-soft);color:var(--accent-ink);border-radius:10px}
blockquote{margin:0 0 14px;padding:10px 16px;border-inline-start:4px solid var(--brand);
  background:var(--soft);border-radius:10px}
figure{margin:6px 0 22px;background:var(--card);border:1px solid var(--line);
  border-radius:14px;overflow:hidden;box-shadow:var(--shadow)}
figure img{display:block;width:100%;height:auto;cursor:zoom-in;background:#fff}
figcaption{padding:10px 16px;font-size:.9rem;color:var(--muted);
  border-top:1px solid var(--line);display:flex;gap:10px;justify-content:space-between}
details.ocr{display:none}
.nav{display:flex;justify-content:space-between;gap:12px;margin-top:28px}
.done{position:fixed;inset:0;z-index:70;background:rgba(8,9,24,.78);display:grid;place-items:center;padding:20px}
.zoom{position:fixed;inset:0;z-index:60;background:rgba(8,9,24,.92);display:none;
  place-items:center;padding:20px;cursor:zoom-out}
.zoom.on{display:grid}
.zoom img{max-width:100%;max-height:100%;border-radius:8px;background:#fff}
/* الأسئلة */
ol.q{list-style:none;counter-reset:q;margin:0 0 16px;padding:0;display:grid;gap:14px}
ol.q>li{counter-increment:q}
.qcard{padding:18px 20px}
.qtext{font-weight:700;margin:0 0 10px}
.qtext::before{content:counter(q) ". ";color:var(--brand)}
label.opt{display:block;border:1.5px solid var(--line);border-radius:12px;
  padding:9px 14px;margin-bottom:8px;cursor:pointer}
label.opt:hover{border-color:var(--brand);background:var(--soft)}
label.opt input{margin-inline-end:8px}
input.short,textarea.short{width:100%;font:inherit;padding:10px 14px;border:1.5px solid var(--line);
  border-radius:12px;background:var(--bg);color:var(--ink)}
.verdict{margin-top:10px;border-radius:10px;padding:9px 14px;font-size:.92rem}
.right{background:var(--ok-soft);border:1px solid var(--ok)}
.wrong{background:var(--bad-soft);border:1px solid var(--bad)}
#result{font-size:1.15rem;font-weight:700;margin-top:16px}
.done-box{text-align:center;padding:30px 20px}
.done-box .big{font-size:2.6rem}
.terms{display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:10px}
.term{background:var(--card);border:1px solid var(--line);
  border-inline-start:5px solid var(--accent);border-radius:12px;padding:10px 14px}
.term b{direction:auto;unicode-bidi:plaintext;display:block}
.term span{color:var(--muted);font-size:.9rem}
.muted{color:var(--muted);font-size:.9rem}
@media (max-width:900px){
  .shell{grid-template-columns:1fr;padding-top:14px}
  aside.toc{position:fixed;inset:0 0 0 auto;width:min(86vw,340px);z-index:50;
    max-height:none;border-radius:0;transform:translateX(100%);transition:transform .25s}
  aside.toc.open{transform:none}
  .top .menu{display:block}
}
"""


def mastery_score(ctx: ExportContext) -> int:
    """درجة النجاح المُبلَّغة: ``options["scorm_mastery"]`` إن صحّت (1–100)."""
    raw = (ctx.options or {}).get("scorm_mastery")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return MASTERY_SCORE
    return value if 1 <= value <= 100 else MASTERY_SCORE


def _esc(text: str) -> str:
    return html.escape(text or "", quote=True)


def _xml(text: str) -> str:
    return html.escape(text or "", quote=True)


# ---------------------------------------------------------------------
# واجهة SCORM — اكتشافها هو أكثر ما يُخطئ فيه الناشرون
# ---------------------------------------------------------------------
_SCORM_JS = """
// المنصّة تضع كائن API في نافذةٍ ما فوق إطار المحتوى — وموضعه يختلف
// بين Moodle وBlackboard وغيرهما. البحث يصعد سلسلة الآباء ثم يجرّب
// نافذة الفتح، وهو ما نصّت عليه ADL نفسها. الاكتفاء بـ``parent.API``
// هو سبب أشهر عطل: حزمةٌ تعمل عند الناشر وتصمت عند المدرسة.
var _api = null, _ready = false;
function _find(win){
  var hops = 0;
  try {
    while (win && !win.API && win.parent && win.parent !== win && hops++ < 500)
      win = win.parent;
    return win ? win.API : null;
  } catch (x) { return null; }
}
function api(){
  if (_api) return _api;
  _api = _find(window);
  if (!_api && window.opener) _api = _find(window.opener);
  return _api;
}
// سجلّ تشخيصي يعرضه زرّ «معلومات تقنية»: حين لا تحفظ المنصّة شيئًا لا يكفي
// أن نخمّن السبب — نحتاج أن نرى ما أعادته فعلًا (الـAPI موجود؟ رُفضت الكتابة؟).
var DIAG = [];
function _ok(r){ return r === true || r === "true"; }
function set(key, value){
  var a = api();
  if (!a || (_inited && !_ready)) return false;
  var r = a.LMSSetValue(key, String(value));
  if (!_ok(r)) {
    var e = ''; try { e = a.LMSGetLastError(); } catch (x) {}
    DIAG.push('فشلت الكتابة: ' + key + ' → ' + r + ' (خطأ ' + e + ')');
  }
  return r;
}
function commit(){
  var a = api(); if (!a || (_inited && !_ready)) return;
  var r = a.LMSCommit("");
  if (!_ok(r)) {
    var e = ''; try { e = a.LMSGetLastError(); } catch (x) {}
    DIAG.push('فشل الحفظ (Commit) → ' + r + ' (خطأ ' + e + ')');
  }
}
function diagText(){
  return ['‏API: ' + (api() ? 'موجود' : 'غير موجود (الصفحة تعمل خارج منصّة)')]
    .concat(DIAG).join('\\n');
}
var _inited = false;
function scormInit(){
  var a = api();
  if (!a) return false;                    // تشغيل خارج منصّة: الصفحة تعمل كما هي
  // مرّة واحدة: ‏LMSInitialize الثانية تُرجع خطأ 101 (مُهيَّأ مسبقًا) في
  // المنصّات الصارمة، وقد تُسقط الجلسة.
  if (_inited) return _ready;
  _inited = true;
  var r = a.LMSInitialize("");
  _ready = _ok(r);
  var status = a.LMSGetValue("cmi.core.lesson_status");
  DIAG.push('LMSInitialize → ' + r + ' · الحالة: ' + status + ' · الدخول: '
    + a.LMSGetValue("cmi.core.entry"));
  if (status === "not attempted") set("cmi.core.lesson_status", "incomplete");
  // ‏``suspend`` يُبلغ المنصّة أن هذه الجلسة **غير منتهية**: عندها فقط تحتفظ
  // بـ``lesson_location`` و``suspend_data`` وتُعيدهما في الإطلاق التالي.
  // بدونه (الافتراضي) تعامل أغلب المنصّات الخروج إنهاءً عاديًّا وتُصفّر
  // الموضع — فيعود الطالب إلى أول الدورة، وهذا ما رُصد على Schoology.
  // وكتابته **عند الفتح** لا عند الإغلاق: التبويب الذي يُغلَق فجأةً لا يُطلق
  // ``unload`` أصلًا.
  // ‏``suspend`` **دائمًا** — حتى بعد النجاح. كنت أكتب ``""`` للدورة
  // المنتهية، فتعدّها المنصّة جلسةً منتهية وتبدأ محاولةً جديدة بصفحة
  // بيضاء: يرجع الطالب الذي أتمّ الدورة فيجد العدّاد عند 1/7 ولا أثر
  // لإجاباته. وهذا ما رُصد على Schoology في الاختبار الثاني.
  set("cmi.core.exit", "suspend");
  commit();
  return _ready;
}
function _hhmmss(ms){
  var s = Math.floor(ms/1000);
  return [Math.floor(s/3600), Math.floor(s/60)%60, s%60]
    .map(function(n){ return (n<10?"0":"") + n; }).join(":");
}
var _opened = Date.now(), _finished = false;
function scormFinish(){
  var a = api(); if (!a || _finished) return;
  _finished = true;               // LMSFinish مرّتين يُرجع خطأً ويُفسد السجلّ
  set("cmi.core.session_time", _hhmmss(Date.now() - _opened));
  commit(); a.LMSFinish("");
}
// ``unload`` لا ``beforeunload``: الأخير لا يقع في بعض المنصّات التي
// تُزيل الإطار برمجيًّا، فتضيع الدرجة بعد أن أجاب الطالب فعلًا. و``pagehide``
// معه لأن ``unload`` لا يقع في متصفّحات الهاتف عند تبديل التطبيق.
window.addEventListener("unload", scormFinish);
window.addEventListener("pagehide", scormFinish);
"""


def _quiz_js(mastery: int) -> str:
    return """
var QUIZ_GRADED = false;
function quizItems(){ return [].slice.call(document.querySelectorAll('[data-answer]')); }
function answersString(){
  // فهرس الخيار المحدَّد لكل سؤال مُصحَّح (-1 = بلا إجابة)
  return quizItems().map(function(item){
    var radios = [].slice.call(item.querySelectorAll('input[type=radio]'));
    for (var i = 0; i < radios.length; i++) if (radios[i].checked) return i;
    return -1;
  }).join(',');
}
function applyAnswers(text){
  var picks = (text || '').split(',');
  quizItems().forEach(function(item, n){
    var radios = [].slice.call(item.querySelectorAll('input[type=radio]'));
    var at = parseInt(picks[n], 10);
    if (!isNaN(at) && at >= 0 && at < radios.length) radios[at].checked = true;
  });
}
// ‏``silent`` = إعادة عرض نتيجةٍ محفوظة: لا كتابة إلى المنصّة (النتيجة عندها
// أصلًا)، وإلا صارت كل عودة محاولةً جديدة تُرسل الدرجة ثانيةً.
function grade(silent){
  silent = silent === true;
  var items = quizItems();
  if (!silent) {
    var unanswered = items.filter(function(item){
      return !item.querySelector('input[type=radio]:checked'); }).length;
    if (unanswered && !window.confirm('عندك ' + unanswered +
        ' سؤال بلا إجابة وستُحسب خطأ. ترسل النتيجة الآن؟')) return;
  }
  var right = 0;
  items.forEach(function(item){
    var expected = item.getAttribute('data-answer');
    var given = '';
    var picked = item.querySelector('input[type=radio]:checked');
    var typed = item.querySelector('input.short');
    if (picked) given = picked.value;
    else if (typed) given = typed.value;
    var ok = fold(given) === fold(expected);
    if (ok) right++;
    var box = item.querySelector('.verdict');
    box.className = 'verdict ' + (ok ? 'right' : 'wrong');
    // الصندوق مخفيّ بنمط سطريّ، والصنف وحده لا يكشفه — عطلٌ يجعل
    // التصحيح يبدو كأنه لم يقع أصلًا.
    box.style.display = 'block';
    box.textContent = (ok ? '\\u2713 صحيحة' : '\\u2717 الإجابة: ' + expected)
      + (item.getAttribute('data-why') ? ' — ' + item.getAttribute('data-why') : '');
  });
  var score = items.length ? Math.round(right * 100 / items.length) : 100;
  var out = document.getElementById('result');
  out.textContent = 'نتيجتك: ' + right + ' من ' + items.length
    + '  (' + score + '%)';
  var passed = score >= MASTERY;
  QUIZ_GRADED = true;
  if (!silent) {
    set('cmi.core.score.raw', score);
    set('cmi.core.score.min', 0);
    set('cmi.core.score.max', 100);
    set('cmi.core.lesson_status', passed ? 'passed' : 'failed');
    persist();                       // يحفظ الإجابات والنتيجة مع الموضع
  }
  document.getElementById('submit').disabled = true;
  items.forEach(function(item){
    [].forEach.call(item.querySelectorAll('input[type=radio]'),
      function(r){ r.disabled = true; }); });
  // من لم يبلغ درجة النجاح يُعاد إليه الاختبار؛ ومن نجح لا يُسمح له بإعادةٍ
  // تُنزل درجةً نالها.
  var retry = document.getElementById('retry');
  if (retry) retry.classList.toggle('hidden', passed);
}
function retryQuiz(){
  [].forEach.call(document.querySelectorAll('[data-answer]'), function(item){
    [].forEach.call(item.querySelectorAll('input'), function(i){
      if (i.type === 'radio') { i.checked = false; i.disabled = false; }
      else i.value = '';
    });
    var box = item.querySelector('.verdict');
    box.style.display = 'none'; box.textContent = '';
  });
  document.getElementById('result').textContent = '';
  document.getElementById('submit').disabled = false;
  document.getElementById('retry').classList.add('hidden');
  QUIZ_GRADED = false;
  set('cmi.core.lesson_status', 'incomplete');
  persist();
}
// نفس تطبيع ai/study_verify: همزة الألف والتاء المربوطة والتشكيل
// فروقٌ لا يراها الطالب، وحسمُ إجابته عليها ظلم.
function fold(s){
  return (s||'').normalize('NFC').trim().toLowerCase()
    .replace(/[\\u0610-\\u061A\\u064B-\\u065F\\u0670]/g,'')
    .replace(/[\\u0623\\u0625\\u0622\\u0671]/g,'\\u0627')
    .replace(/\\u0629/g,'\\u0647').replace(/\\u0649/g,'\\u064A')
    .replace(/[^\\w\\s\\u0600-\\u06FF]/g,' ').replace(/\\s+/g,' ').trim();
}
var MASTERY = __MASTERY__;
document.addEventListener('DOMContentLoaded', function(){
  var b = document.getElementById('submit');
  if (b) b.addEventListener('click', function(){ grade(false); });
  // كل إجابة تُحفظ فور اختيارها: الخروج في منتصف الاختبار لا يضيّعها
  document.addEventListener('change', function(e){
    if (!QUIZ_GRADED && e.target.closest && e.target.closest('[data-answer]')) persist();
  });
  var r = document.getElementById('retry');
  if (r) r.addEventListener('click', retryQuiz);
  // الإتمام بلا أسئلة تُصحَّح يقرّره المشغّل عند زيارة كل الأقسام
  // (انظر go في _PLAYER_JS) — لا عند الفتح.
  document.querySelectorAll('.reveal-model').forEach(function(btn){
    btn.addEventListener('click', function(){
      var box = document.getElementById(btn.getAttribute('data-for'));
      box.classList.toggle('hidden');
    });
  });
});
""".replace("__MASTERY__", str(mastery))


def _render_quiz(pack: Optional[StudyPack]) -> tuple:
    """يعيد ``(HTML، عدد الأسئلة المُصحَّحة)``.

    **السؤال القصير لا يُصحَّح آليًّا.** إجابته النموذجية جملةٌ كاملة
    («السماح بالآلة الحاسبة، ترتيب عشوائي…») والمطابقة الحرفية بينها وبين
    ما يكتبه الطالب لا تنجح إلا إن نسخها حرفيًّا — فتُحسب كل إجابة
    صحيحة خطأً. وقع هذا فعلًا في أول اختبار على Schoology: درجة 67٪ بحالة
    «راسب» بسبب سؤالٍ لا يمكن لأحد أن يجيبه «صحيحًا». فيُعرض للتأمّل مع
    إجابةٍ نموذجية يكشفها الطالب، ولا يدخل في الدرجة.
    """
    if pack is None or not pack.questions:
        return ('<div class="card note">لا أسئلة في هذه الوحدة — '
                'تُسجَّل «مكتملة» بمجرّد فتحها.</div>'), 0
    items: List[str] = []
    graded = 0
    for index, question in enumerate(pack.questions):
        why = _esc(question.explanation)
        if question.kind == "short" or (
                question.kind == "mcq" and not question.options):
            model_id = f"model{index}"
            items.append(
                '<li><div class="card selfcheck">'
                f'<p class="qtext">{_esc(question.question)}</p>'
                '<textarea class="short" rows="2" placeholder="فكّر في إجابتك ثم '
                'قارنها بالإجابة النموذجية…"></textarea>'
                f'<p><button type="button" class="btn reveal-model" '
                f'data-for="{model_id}">اعرض الإجابة النموذجية</button></p>'
                f'<div class="verdict right hidden" id="{model_id}">'
                f'{_esc(question.answer)}'
                + (f" — {why}" if why else "") + "</div>"
                '<p class="muted">سؤال للتأمّل — لا يدخل في الدرجة.</p>'
                "</div></li>")
            continue
        name = f"q{index}"
        if question.kind == "mcq":
            body = "".join(
                f'<label class="opt"><input type="radio" name="{name}" '
                f'value="{_esc(option)}">{_esc(option)}</label>'
                for option in question.options)
        else:                                            # true_false
            body = "".join(
                f'<label class="opt"><input type="radio" name="{name}" '
                f'value="{value}">{value}</label>' for value in ("صح", "خطأ"))
        answer = question.answer
        if question.kind == "true_false":
            folded = answer.strip().lower()
            if folded in ("صح", "صحيح", "true", "yes", "نعم"):
                answer = "صح"
            elif folded in ("خطأ", "خطا", "false", "no", "لا"):
                answer = "خطأ"
            else:
                continue
        elif answer not in question.options:
            continue
        graded += 1
        items.append(
            f'<li><div class="card" data-answer="{_esc(answer)}" '
            f'data-why="{why}">'
            f'<p class="qtext">{_esc(question.question)}</p>{body}'
            '<div class="verdict" style="display:none"></div></div></li>')
    html_out = f'<ol class="q">{"".join(items)}</ol>'
    if graded:
        html_out += (
            '<button class="submit" id="submit">صحّح وأرسل النتيجة</button> '
            '<button class="btn hidden" id="retry" type="button">'
            'أعد المحاولة</button><div id="result" role="status"></div>')
    return html_out, graded


_PLAYER_JS = """
var UNITS = [].slice.call(document.querySelectorAll('section.unit'));
var TOC = [].slice.call(document.querySelectorAll('aside.toc button'));
var QUIZ_UNIT = document.querySelector('section.unit[data-quiz]');
var visited = UNITS.map(function(){ return 0; });
var cur = 0;
// ‏suspend_data = «الوحدات المزارة|إجابات الاختبار|هل صُحّح»؛ والقديم (بتات
// فقط) يُقرأ كما هو. حدّ SCORM 1.2 أربعة آلاف حرف وما نكتبه بضع عشرات.
function suspendString(){
  return visited.join('') + '|' + answersString() + '|' + (QUIZ_GRADED ? 1 : 0);
}
function persist(){
  set('cmi.core.lesson_location', String(cur));
  set('cmi.suspend_data', suspendString());
  commit();
}
function restore(){
  var a = api(); if (!a) return;
  var rawLoc = a.LMSGetValue('cmi.core.lesson_location');
  var loc = parseInt(rawLoc, 10);
  var sus = a.LMSGetValue('cmi.suspend_data') || '';
  DIAG.push('قراءة الموضع: «' + rawLoc + '» · بيانات الإيقاف: ' + sus.length + ' حرفًا');
  var parts = sus.split('|');
  var bits = parts[0] || '';
  for (var i = 0; i < visited.length && i < bits.length; i++) visited[i] = bits.charAt(i) === '1' ? 1 : 0;
  if (!isNaN(loc) && loc >= 0 && loc < UNITS.length) cur = loc;
  if (parts.length > 1) {
    applyAnswers(parts[1]);
    if (parts[2] === '1' && document.getElementById('submit')) grade(true);
  }
}
function contentDone(){
  return UNITS.every(function(u, i){ return u === QUIZ_UNIT || visited[i]; });
}
function paint(){
  UNITS.forEach(function(u, i){ u.classList.toggle('on', i === cur); });
  TOC.forEach(function(b, i){
    b.classList.toggle('cur', i === cur);
    b.classList.toggle('done', !!visited[i]);
    // قارئ الشاشة يعلن «الخطوة الحالية»؛ اللون وحده لا يقوله لأحد.
    if (i === cur) b.setAttribute('aria-current', 'step');
    else b.removeAttribute('aria-current');
  });
  var seen = visited.reduce(function(a, b){ return a + b; }, 0);
  var pct = Math.round(seen * 100 / UNITS.length);
  document.getElementById('fill').style.width = pct + '%';
  document.getElementById('pct').textContent = seen + ' / ' + UNITS.length + '  (' + pct + '%)';
  document.getElementById('prev').disabled = cur === 0;
  // في آخر وحدة يصير «التالي» «إنهاء»: كان معطَّلًا فيضغطه الطالب ولا يحدث شيء.
  var next = document.getElementById('next');
  var last = cur === UNITS.length - 1;
  next.textContent = last ? 'إنهاء الدورة ✓' : 'التالي ←';
  next.disabled = false;
}
function finishCourse(){
  if (!contentDone() || (QUIZ_UNIT && !QUIZ_GRADED)) {
    window.alert('لسه ما أكملت كل الأقسام' +
      (QUIZ_UNIT && !QUIZ_GRADED ? ' والاختبار' : '') +
      '. أكملها أولًا حتى تُسجَّل نتيجتك صح.');
    return;
  }
  persist();
  var msg = document.getElementById('doneMsg');
  var result = document.getElementById('result');
  msg.textContent = (result && result.textContent ? result.textContent + ' — ' : '')
    + 'حُفظ تقدّمك. يمكنك مغادرة الصفحة أو الرجوع إلى المقرر من القائمة الجانبية.';
  var box = document.getElementById('done');
  box.classList.remove('hidden');
  document.getElementById('doneClose').focus();
}
function go(i, scroll){
  if (i < 0 || i >= UNITS.length) return;
  cur = i; visited[i] = 1; paint();
  if (!QUIZ_UNIT && contentDone()) set('cmi.core.lesson_status', 'completed');
  persist();
  if (scroll !== false) {
    window.scrollTo({top: 0, behavior: 'smooth'});
    // انتقال الوحدة يُحرّك التركيز إلى عنوانها: بلا هذا يبقى مستخدم لوحة
    // المفاتيح على زرّ «التالي» وقارئ الشاشة صامتًا عن المحتوى الجديد.
    var heading = UNITS[i].querySelector('h2');
    if (heading) { heading.setAttribute('tabindex', '-1'); heading.focus({preventScroll: true}); }
  }
  document.getElementById('toc').classList.remove('open');
}
function boot(){
  scormInit(); restore();
  TOC.forEach(function(b, i){ b.addEventListener('click', function(){ go(i); }); });
  document.getElementById('prev').addEventListener('click', function(){ go(cur - 1); });
  document.getElementById('next').addEventListener('click', function(){
    if (cur === UNITS.length - 1) finishCourse(); else go(cur + 1);
  });
  document.getElementById('doneClose').addEventListener('click', function(){
    document.getElementById('done').classList.add('hidden'); });
  document.getElementById('doneExit').addEventListener('click', function(){
    try { window.close(); } catch (x) {}   // تنجح في النوافذ المنبثقة فقط
    document.getElementById('doneMsg').textContent =
      'أغلق هذه الصفحة أو ارجع إلى المقرر من القائمة الجانبية.';
  });
  document.getElementById('dbgBtn').addEventListener('click', function(){
    var box = document.getElementById('dbg');
    box.textContent = diagText();
    box.classList.toggle('hidden');
  });
  document.getElementById('menu').addEventListener('click', function(){
    document.getElementById('toc').classList.toggle('open'); });
  document.addEventListener('keydown', function(e){
    if (/INPUT|TEXTAREA/.test((e.target.tagName || ''))) return;
    if (e.key === 'ArrowLeft') go(Math.min(cur + 1, UNITS.length - 1));       // RTL: اليسار = التالي
    else if (e.key === 'ArrowRight') go(cur - 1);
    else if (e.key === 'Escape') document.getElementById('zoom').classList.remove('on');
  });
  var zoom = document.getElementById('zoom');
  document.addEventListener('click', function(e){
    var img = e.target.closest('figure img');
    if (img){ zoom.querySelector('img').src = img.src; zoom.classList.add('on'); }
    else if (e.target.closest('#zoom')) zoom.classList.remove('on');
  });
  go(cur, false);
}
"""


def _quiz_unit_js() -> str:
    """نهاية السكربت: التشغيل. المنطق نفسه سواء وُجدت أسئلة أم لا."""
    return ("document.addEventListener('DOMContentLoaded', function(){\n"
            "  boot();\n"
            "});\n")


_PAGE_BLOCK_STAMP = re.compile(r'<button class="ts"[^>]*>(.*?)</button>', re.S)


def _prepare_media(ctx: ExportContext, staging: Path) -> Dict[Path, str]:
    """ينسخ لقطات الخطة إلى ``media/`` مجرّدة EXIF ويعيد خريطة المسارات.

    إعادة ترميز دائمًا: نسخ JPEG الصغير حرفيًّا كان يضمّن EXIF والأصل.
    """
    from document.privacy import check_cancel, safe_image_path, write_stripped_image

    media = staging / "media"
    mapping: Dict[Path, str] = {}
    for section in ctx.plan.sections:
        for block in section.blocks:
            check_cancel(ctx.cancel_token)
            if block.kind != "figure" or not block.image_filename:
                continue
            source = safe_image_path(ctx.images_dir, block.image_filename)
            if source is None or source in mapping:
                continue
            media.mkdir(exist_ok=True)
            name = f"img{len(mapping) + 1:03d}.jpg"
            try:
                ok = write_stripped_image(
                    source, media / name, max_width=MEDIA_MAX_WIDTH,
                    quality=80)
            except Exception as exc:
                if type(exc).__name__ == "PipelineCancelledError":
                    raise
                logger.warning(f"تعذّر نسخ الصورة {source.name} إلى الحزمة: {exc}")
                continue
            if not ok:
                continue
            mapping[source] = f"media/{name}"
    return mapping


def _render_chapters(ctx: ExportContext, mapping: Dict[Path, str]) -> List[tuple]:
    from document.exporters.html_export import _render_block

    def resolve(path: Path) -> Optional[str]:
        return mapping.get(path)

    chapters: List[tuple] = []
    total = len(ctx.plan.sections)
    for number, section in enumerate(ctx.plan.sections, start=1):
        step = 0
        rendered: List[str] = []
        for block in section.blocks:
            if block.kind == "step":
                step += 1
            rendered.append(_render_block(block, ctx.images_dir, resolve, step))
        body = _PAGE_BLOCK_STAMP.sub(r'<span class="tsl">\1</span>', "".join(rendered))
        summary = (section.summary or "").strip()
        html_part = (
            f'<h2><span class="num">{number}/{total}</span>{D.esc(section.title)}</h2>'
            + (f'<p class="summary">{D.esc(summary)}</p>' if summary else "")
            + (body or '<p class="muted">— لا محتوى في هذا القسم —</p>'))
        chapters.append((section.title or f"قسم {number}", html_part, "chapter"))
    return chapters


def render_player(ctx: ExportContext, pack: Optional[StudyPack],
                  chapters: List[tuple],
                  extra_pages: Optional[List[tuple]] = None) -> str:
    """صفحة المشغّل: وحدات تُعرض واحدةً واحدة، وتقدّم يُبلَّغ للمنصّة."""
    plan = ctx.plan
    mastery = mastery_score(ctx)
    title = D.esc(plan.title or "وحدة تعليمية")
    units: List[tuple] = list(chapters)

    if pack is not None and pack.objectives:
        goals = ("<h2>أهداف الوحدة</h2><ul class=\"bullets\">"
                 + "".join(f"<li>{D.esc(o.text)}</li>" for o in pack.objectives)
                 + "</ul>")
        units.insert(0, ("أهداف الوحدة", goals, "goals"))

    if pack is not None and pack.glossary:
        cards = "".join(
            f'<div class="term"><b>{D.esc(t.term)}</b>'
            + (f"<span>{D.esc(t.definition)}</span>" if (t.definition or "").strip() else "")
            + "</div>" for t in pack.glossary)
        units.append(("المصطلحات", f'<h2>المصطلحات</h2><div class="terms">{cards}</div>',
                      "terms"))

    quiz_html, graded = _render_quiz(pack)
    has_quiz = graded > 0
    if pack is not None and pack.questions:
        units.append(("أسئلة التقييم" if has_quiz else "أسئلة للتأمّل",
                      "<h2>أسئلة التقييم</h2>" + quiz_html,
                      "quiz" if has_quiz else "review"))
    if not has_quiz:
        links = "".join(
            f'<a class="btn" href="{_esc(href)}" target="_blank">{_esc(label)}</a> '
            for label, href in (extra_pages or []))
        units.append(("ختام الوحدة", (
            '<div class="card done-box"><div class="big">🎓</div>'
            "<h2 style=\"justify-content:center\">أتممت الوحدة</h2>"
            '<p class="muted">لا أسئلة في هذه الوحدة — تُسجَّل «مكتملة» '
            "بعد استعراض كل أقسامها.</p>"
            f"<p>{links}</p></div>"), "end"))

    sections = []
    toc = []
    for index, (label, body, kind) in enumerate(units):
        flag = " data-quiz" if kind == "quiz" else ""
        sections.append(f'<section class="unit"{flag} id="u{index}">{body}</section>')
        toc.append(f'<li><button type="button"><span class="dot">{index + 1}</span>'
                   f'<span>{D.esc(label)}</span></button></li>')

    extra = ""
    if has_quiz and extra_pages:
        extra = ('<p class="muted" style="margin-top:20px">مواد مساندة: '
                 + " ".join(f'<a href="{_esc(h)}" target="_blank">{_esc(label)}</a>'
                            for label, h in extra_pages) + "</p>")

    return (
        "<!doctype html>\n"
        '<html lang="ar" dir="rtl">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title}</title>\n<style>{_PLAYER_CSS}</style>\n</head>\n<body>\n"
        '<header class="top"><div class="row">'
        '<button class="menu" id="menu" type="button">☰ الفهرس</button>'
        f"<h1>{title}</h1><span class=\"pct\" id=\"pct\" dir=\"ltr\"></span></div>"
        '<div class="bar"><i id="fill"></i></div></header>\n'
        '<div class="shell">'
        f'<aside class="toc" id="toc" aria-label="فهرس الوحدة"><ol>{"".join(toc)}</ol></aside>\n'
        f'<main class="stage">{"".join(sections)}'
        '<div class="nav"><button class="btn" id="prev" type="button">'
        '→ السابق</button><button class="btn primary" id="next" type="button">'
        f'التالي ←</button></div>{extra}'
        '<p class="muted" style="margin-top:28px"><button class="btn" id="dbgBtn" '
        'type="button">معلومات تقنية</button></p>'
        '<pre class="hidden" id="dbg" dir="auto" style="white-space:pre-wrap;'
        'background:var(--soft);border-radius:10px;padding:12px;font-size:.8rem"></pre>'
        '</main></div>\n'
        '<div class="done hidden" id="done" role="dialog" aria-modal="true" '
        'aria-labelledby="doneT"><div class="card done-box"><div class="big">🎓</div>'
        '<h2 id="doneT" style="justify-content:center">أنهيت الدورة</h2>'
        '<p class="muted" id="doneMsg"></p><p>'
        '<button class="btn primary" id="doneClose" type="button">متابعة المراجعة</button> '
        '<button class="btn" id="doneExit" type="button">إغلاق النافذة</button></p></div></div>\n'
        '<div class="zoom" id="zoom"><img alt=""></div>\n'
        f"<script>{_SCORM_JS}{_PLAYER_JS}{_quiz_js(mastery)}"
        f"{_quiz_unit_js()}</script>\n"
        "</body>\n</html>\n")


# ---------------------------------------------------------------------
def build_manifest(title: str, files: List[str],
                   identifier: Optional[str] = None,
                   mastery: int = MASTERY_SCORE) -> str:
    """‏``imsmanifest.xml`` بصيغة SCORM 1.2.

    كل ملفّ في الحزمة يُذكر في ``<file>``: منصّات تتحقّق من ذلك وترفض
    الحزمة إن نقص ملفّ مذكور — أو تتجاهل الموجود غير المذكور فتخرج
    الصفحة بلا صور.
    """
    identifier = identifier or f"VTAD-{uuid.uuid4().hex[:12].upper()}"
    entries = "\n".join(f'      <file href="{_xml(name)}"/>'
                        for name in sorted(files))
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<manifest identifier="{_xml(identifier)}" version="1.2"
          xmlns="http://www.imsproject.org/xsd/imscp_rootv1p1p2"
          xmlns:adlcp="http://www.adlnet.org/xsd/adlcp_rootv1p2"
          xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
          xsi:schemaLocation="http://www.imsproject.org/xsd/imscp_rootv1p1p2 imscp_rootv1p1p2.xsd
                              http://www.adlnet.org/xsd/adlcp_rootv1p2 adlcp_rootv1p2.xsd">
  <metadata>
    <schema>ADL SCORM</schema>
    <schemaversion>1.2</schemaversion>
  </metadata>
  <organizations default="ORG-1">
    <organization identifier="ORG-1">
      <title>{_xml(title)}</title>
      <item identifier="ITEM-1" identifierref="RES-1" isvisible="true">
        <title>{_xml(title)}</title>
        <adlcp:masteryscore>{mastery}</adlcp:masteryscore>
      </item>
    </organization>
  </organizations>
  <resources>
    <resource identifier="RES-1" type="webcontent"
              adlcp:scormtype="sco" href="index.html">
{entries}
    </resource>
  </resources>
</manifest>
"""


def stable_identifier(title: str, source_stem: str, content: str = "") -> str:
    """معرّف الحزمة: ثابتٌ لنفس **المحتوى**، ويتغيّر بتغيّره.

    مرّ بمرحلتين. ‏``uuid4`` في كل توليد: إعادة الرفع تُنتج دورةً مكرّرة
    حتى لو لم يتغيّر حرف. ثم معرّفٌ من العنوان واسم المصدر وحدهما: فعلى
    Schoology تُعامَل الحزمة بالمعرّف نفسه على أنها **موجودة** فلا يُرفع
    شيء جديد، ويجرّب المعلّم إصلاحًا فيرى المحتوى القديم — وهذا ما رُصد.
    فالمعرّف الآن يضمّ بصمة المحتوى: تعديلٌ في الشرائح أو اللقطات أو
    الأسئلة ⇒ معرّف جديد ⇒ حزمة جديدة؛ وإعادة توليد المحتوى نفسه ⇒ المعرّف
    نفسه فلا تتكاثر الدورات بلا سبب.
    """
    digest = hashlib.sha1(
        f"{title}|{source_stem}|{content}".encode("utf-8")).hexdigest()
    return f"VTAD-{digest[:12].upper()}"


def _content_digest(staging: Path) -> str:
    """بصمة كل ملفات الحزمة (مساراتها ومحتواها) قبل كتابة البيان."""
    hasher = hashlib.sha1()
    for path in sorted(p for p in staging.rglob("*") if p.is_file()):
        hasher.update(path.relative_to(staging).as_posix().encode("utf-8"))
        hasher.update(path.read_bytes())
    return hasher.hexdigest()


def export(ctx: ExportContext) -> Optional[Path]:
    from document.exporters.study_export import _load_pack, render_study_html
    from document.privacy import atomic_write_with, check_cancel

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)

    if not ctx.plan.sections:
        logger.warning("خطة بلا أقسام — تُخطّى حزمة SCORM.")
        return None

    pack = _load_pack(ctx)
    target = ctx.sibling(".scorm.zip")
    target.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="vtad_scorm_") as workspace:
        staging = Path(workspace)
        pages: List[tuple] = []

        _graded = bool(pack and any(
            q.kind in ("mcq", "true_false") for q in pack.questions))
        if pack is not None and not pack.is_empty() and not _graded:
            (staging / "study.html").write_text(
                render_study_html(pack, ctx.plan.subtitle, ctx.plan),
                encoding="utf-8")
            pages.append(("دليل المذاكرة" if pack.has_learning_items()
                          else "مسرد المصطلحات", "study.html"))

        mapping = _prepare_media(ctx, staging)
        chapters = _render_chapters(ctx, mapping)
        (staging / "index.html").write_text(
            render_player(ctx, pack, chapters, pages), encoding="utf-8")

        names = sorted(path.relative_to(staging).as_posix()
                       for path in staging.rglob("*") if path.is_file())
        (staging / "imsmanifest.xml").write_text(
            build_manifest(
                ctx.plan.title or ctx.base_path.stem, names,
                identifier=stable_identifier(ctx.plan.title or "",
                                             ctx.base_path.stem,
                                             _content_digest(staging)),
                mastery=mastery_score(ctx)),
            encoding="utf-8")

        # الكتابة إلى ملفّ مؤقّت ثم النقل: حزمةٌ نصفُ مكتوبة في مجلد
        # المستخدم تُرفع إلى المنصّة فتُرفض بلا سبب مفهوم.
        def _zip(tmp: Path) -> None:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as archive:
                # ‏imsmanifest.xml **في جذر** الملفّ المضغوط لا في مجلد
                # داخله. أشهر سبب لرفض الحزمة هو ضغط المجلد نفسه.
                for path in sorted(staging.rglob("*")):
                    check_cancel(ctx.cancel_token)
                    if path.is_file():
                        archive.write(
                            path, path.relative_to(staging).as_posix())

        # مؤقّت بجوار الهدف ثم استبدال ذرّي: ENOSPC لا يترك نصف حزمة
        # فوق كاملة سابقة، ولا حزمة جزئية تبدو نهائية.
        atomic_write_with(target, _zip)

    logger.info(f"حزمة SCORM 1.2: {target.name}")
    return target


register("scorm", export)
