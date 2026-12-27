"""دليل المذاكرة وبطاقات المراجعة — تصيير ``StudyPack``.

صفحة واحدة مستقلّة كصفحة المستند تمامًا وبنفس القيود: بلا مرجع خارجي،
وتُطبع إلى PDF من المتصفّح، وكل توقيت فيها نقطة قفز في التسجيل.

**وما يميّزها عن أي ورقة أسئلة مولَّدة: المرجع بجوار كل سؤال.** المعلّم
يضغط التوقيت فيسمع الثانية التي بُني منها السؤال ويحكم بنفسه. وهذا ما
يجعل المراجعة ثوانيَ بدل إعادة سماع المحاضرة.

**والإجابات مخفيّة خلف زرّ لا محذوفة:** ورقةٌ بلا إجابات تحتاج ورقة
ثانية، وورقةٌ بإجابات ظاهرة لا تصلح للطالب. الكشف بضغطة يحلّ الاثنين
بملفّ واحد، وعند الطباعة تظهر الإجابات كلّها فتصير نسخة المعلّم.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import List, Optional

from config.schemas import DocumentPlan, Flashcard, StudyPack
from document.exporters import ExportContext, register, sanitized_context
from document.exporters import _design as D
from document.exporters._design import esc
from document.exporters._web import base_css
from utils.logger import logger
from utils.timestamps import seconds_to_display

_KIND_LABEL = {"mcq": "اختيار من متعدد", "true_false": "صح أو خطأ",
               "short": "سؤال قصير"}
_LEVEL_LABEL = {"easy": "سهل", "medium": "متوسط", "hard": "متقدّم"}
_ORIGIN_LABEL = {"ai": "من النصّ", "screen": "من الشاشة",
                 "frequency": "متكرّر"}
#: فوق هذا العدد تُطوى المصطلحات بلا تعريف تحت زرّ بدل أن تملأ الصفحة.
_CHIPS_VISIBLE = 18

_CSS = base_css() + """
.bar{position:sticky;top:0;z-index:20;background:var(--card);
  border-bottom:1px solid var(--line);box-shadow:0 2px 10px rgba(0,0,0,.04)}
.bar .in{display:flex;align-items:center;gap:6px;padding-top:8px;
  padding-bottom:8px;overflow-x:auto}
.bar a.nav{white-space:nowrap;text-decoration:none;color:var(--ink);
  padding:5px 13px;border-radius:999px;font-size:.88rem;font-weight:600}
.bar a.nav:hover,.bar a.nav.on{background:var(--soft);color:var(--brand)}
.bar .spacer{flex:1}
.wrap{max-width:1080px;margin:0 auto;padding:0 20px 90px}

/* أهداف التعلّم */
ul.obj{list-style:none;margin:0;padding:0;display:grid;gap:10px}
ul.obj li{display:flex;gap:12px;align-items:flex-start;background:var(--card);
  border:1px solid var(--line);border-radius:12px;padding:12px 16px}
ul.obj li::before{content:"✓";flex:none;width:26px;height:26px;border-radius:50%;
  background:var(--ok-soft);color:var(--ok);display:grid;place-items:center;
  font-weight:700;font-size:.85rem;margin-top:2px}

/* خريطة المراجعة */
.map{display:grid;gap:10px}
details.unit{background:var(--card);border:1px solid var(--line);
  border-radius:14px;overflow:hidden}
details.unit[open]{box-shadow:var(--shadow);border-color:var(--brand)}
details.unit summary{list-style:none;cursor:pointer;display:flex;
  align-items:center;gap:12px;padding:12px 16px}
details.unit summary::-webkit-details-marker{display:none}
details.unit .n{flex:none;width:34px;height:34px;border-radius:50%;
  background:var(--navy);color:#fff;display:grid;place-items:center;
  font-weight:700;font-size:.85rem}
details.unit .t{flex:1;font-weight:700}
details.unit summary::after{content:"﹀";color:var(--muted);transition:transform .2s}
details.unit[open] summary::after{transform:rotate(180deg)}
details.unit .body{padding:2px 20px 16px 20px;border-top:1px dashed var(--line)}
details.unit .lead{color:var(--muted);margin:12px 0 8px;font-size:.95rem}
details.unit ol,details.unit ul{margin:6px 0 0;padding-inline-start:22px}
details.unit li{margin-bottom:5px}

/* الأسئلة */
ol.q{list-style:none;margin:0;padding:0;display:grid;gap:16px;counter-reset:q}
ol.q>li{counter-increment:q}
.qcard{padding:20px 22px}
.qhead{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:12px}
.qnum{background:var(--navy);color:#fff;border-radius:50%;width:32px;height:32px;
  display:grid;place-items:center;font-size:.9rem;font-weight:700;flex:none}
.qnum::before{content:counter(q)}
.qtext{font-weight:700;font-size:1.05rem;margin:0 0 12px}
ul.opts{list-style:none;margin:0 0 12px;padding:0;display:grid;gap:8px}
ul.opts li.opt{display:flex;gap:10px;align-items:flex-start;cursor:pointer;
  border:1.5px solid var(--line);border-radius:12px;padding:10px 14px;
  transition:border-color .15s,background .15s}
ul.opts li.opt:hover{border-color:var(--brand);background:var(--soft)}
ul.opts li.opt .k{flex:none;width:26px;height:26px;border-radius:50%;
  background:var(--soft);color:var(--brand);display:grid;place-items:center;
  font-size:.8rem;font-weight:700}
ul.opts li.opt.right{border-color:var(--ok);background:var(--ok-soft)}
ul.opts li.opt.right .k{background:var(--ok);color:#fff}
ul.opts li.opt.wrong{border-color:var(--bad);background:var(--bad-soft)}
ul.opts li.opt.wrong .k{background:var(--bad);color:#fff}
.answer{background:var(--ok-soft);border:1px solid var(--ok);
  border-radius:12px;padding:12px 16px;font-size:.95rem}
.answer b{color:var(--ok)}
.why{color:var(--muted);font-size:.9rem;margin-top:6px}

/* المصطلحات */
.terms{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:12px}
.term{background:var(--card);border:1px solid var(--line);
  border-inline-start:5px solid var(--accent);border-radius:12px;padding:12px 16px}
.term h3{margin:0 0 4px;font-size:1rem;direction:auto;unicode-bidi:plaintext}
.term p{margin:0;color:var(--muted);font-size:.92rem}
.chips{display:flex;flex-wrap:wrap;gap:8px;margin-top:6px}
.chip{background:var(--card);border:1px solid var(--line);border-radius:999px;
  padding:3px 14px;font-size:.9rem;direction:auto;unicode-bidi:plaintext}
.chip.more{display:none}
.chips.open .chip.more{display:inline-block}
.note-sm{color:var(--muted);font-size:.88rem;margin:4px 0 0}

/* بطاقات المراجعة */
.deck{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px}
.flash{perspective:900px;height:170px;cursor:pointer;border:0;background:none;padding:0}
.flash .face{position:absolute;inset:0;display:grid;place-items:center;
  text-align:center;padding:16px 18px;border-radius:var(--radius);
  backface-visibility:hidden;transition:transform .45s;box-shadow:var(--shadow)}
.flash .front{background:var(--card);border:1px solid var(--line);font-weight:700}
.flash .back{background:var(--navy);color:#fff;transform:rotateY(180deg);
  font-size:.95rem}
.flash{position:relative;transform-style:preserve-3d}
.flash.flip .front{transform:rotateY(-180deg)}
.flash.flip .back{transform:rotateY(0)}
.flash .hint{position:absolute;bottom:8px;inset-inline:0;text-align:center;
  font-size:.72rem;color:var(--muted);z-index:2;pointer-events:none}

details.dropped{margin-top:40px;font-size:.88rem;color:var(--muted)}
.notice{margin:28px 0 8px;padding:14px 18px;border-radius:12px;border:1px solid var(--line);background:var(--soft);line-height:1.8}
.notice b{display:block;margin-bottom:4px}
details.dropped summary{cursor:pointer}
details.dropped ul{padding-inline-start:22px}

/* مشغّل التسجيل العائم */
.mini{position:fixed;left:16px;bottom:16px;width:min(360px,calc(100vw - 32px));
  z-index:40;background:#000;border-radius:14px;overflow:hidden;
  box-shadow:0 12px 40px rgba(0,0,0,.35)}
.mini video{width:100%;display:block}
.mini button{position:absolute;top:6px;right:6px;z-index:2;border:0;
  background:rgba(0,0,0,.6);color:#fff;border-radius:50%;width:28px;height:28px;
  cursor:pointer}

footer.end{margin-top:56px;text-align:center;color:var(--muted);font-size:.82rem}

@media (max-width:640px){
  .hero{padding:30px 0 26px}
  .card,.qcard{padding:16px}
  .terms{grid-template-columns:1fr}
}
@media print{
  .bar,.mini,.btn,.ts,.flash .hint{display:none!important}
  body{background:#fff;font-size:11.5pt}
  .hero{background:#fff!important;color:#000;padding:0 0 12px;
    border-bottom:3px solid #2d2e82}
  .hero::before,.hero::after{display:none}
  .stat{background:#fff;border-color:#ccc;color:#000}
  .answer{display:block!important}
  .card,.qcard,details.unit,.term{break-inside:avoid;box-shadow:none;border-color:#ccc}
  details.unit>.body{display:block}
  .flash{height:auto}
  .flash .face{position:static;transform:none!important;backface-visibility:visible;
    display:block;box-shadow:none;border:1px solid #ccc;color:#000;background:#fff}
  .flash .back{margin-top:-1px}
}
"""

_JS = """
(function(){
  var video=document.getElementById('vid'), mini=document.getElementById('mini');
  var pick=document.getElementById('pick'), pending=null;
  function seek(t){
    video.currentTime=t; video.play().catch(function(){});
  }
  if(pick) pick.addEventListener('change',function(){
    var f=pick.files&&pick.files[0]; if(!f) return;
    video.src=URL.createObjectURL(f);
    mini.classList.remove('hidden');
    if(pending!==null){ var t=pending; pending=null;
      video.addEventListener('loadedmetadata',function once(){
        video.removeEventListener('loadedmetadata',once); seek(t); }); }
  });
  function fold(s){
    return (s||'').normalize('NFC').trim().toLowerCase()
      .replace(/[\\u0610-\\u061A\\u064B-\\u065F\\u0670]/g,'')
      .replace(/[\\u0623\\u0625\\u0622\\u0671]/g,'\\u0627')
      .replace(/\\u0629/g,'\\u0647').replace(/\\u0649/g,'\\u064A')
      .replace(/[^\\w\\s\\u0600-\\u06FF]/g,' ').replace(/\\s+/g,' ').trim();
  }
  function setReveal(btn,show){
    var box=document.getElementById(btn.getAttribute('data-for'));
    box.classList.toggle('hidden',!show);
    btn.textContent=show?'إخفاء الإجابة':'إظهار الإجابة';
  }
  document.addEventListener('click',function(e){
    var t=e.target;
    var close=t.closest('#miniClose');
    if(close){ video.pause(); mini.classList.add('hidden'); return; }
    if(t.closest('#linkVideo')){ pick.click(); return; }
    if(t.closest('#printBtn')){ window.print(); return; }
    var r=t.closest('button.reveal');
    if(r){ setReveal(r, document.getElementById(r.getAttribute('data-for')).classList.contains('hidden')); return; }
    var opt=t.closest('li.opt');
    if(opt){
      var card=opt.closest('.qcard'), ans=card.getAttribute('data-answer');
      [].forEach.call(card.querySelectorAll('li.opt'),function(o){
        o.classList.remove('wrong','right');
        if(fold(o.getAttribute('data-v'))===fold(ans)) o.classList.add('right');
      });
      if(!opt.classList.contains('right')) opt.classList.add('wrong');
      var btn=card.querySelector('button.reveal'); if(btn) setReveal(btn,true);
      return;
    }
    var fl=t.closest('.flash');
    if(fl){ fl.classList.toggle('flip'); return; }
    var more=t.closest('#chipsMore');
    if(more){ var box=document.getElementById('chipsBox'); box.classList.add('open'); more.remove(); return; }
    var b=t.closest('.ts'); if(!b) return;
    var sec=parseFloat(b.getAttribute('data-t')||'0');
    if(mini.classList.contains('hidden')){ pending=sec; pick.click(); }
    else seek(sec);
  });
  // خيار السؤال عنصرٌ قابل للتركيز: بلا هذا لا يستطيع مستخدم لوحة المفاتيح
  // ولا قارئ الشاشة اختياره أبدًا (WCAG 2.1.1).
  document.addEventListener('keydown',function(e){
    if(e.key!=='Enter' && e.key!==' ') return;
    var opt=e.target.closest && e.target.closest('li.opt');
    if(!opt) return;
    e.preventDefault(); opt.click();
  });
  var all=document.getElementById('revealAll');
  if(all) all.addEventListener('click',function(){
    var btns=[].slice.call(document.querySelectorAll('button.reveal'));
    var show=btns.some(function(b){return document.getElementById(b.getAttribute('data-for')).classList.contains('hidden');});
    btns.forEach(function(b){ setReveal(b,show); });
    all.textContent=show?'إخفاء كل الإجابات':'إظهار كل الإجابات';
  });
  var links=[].slice.call(document.querySelectorAll('a.nav'));
  if('IntersectionObserver' in window){
    var obs=new IntersectionObserver(function(es){
      es.forEach(function(en){ if(en.isIntersecting){
        links.forEach(function(a){ a.classList.toggle('on',a.getAttribute('href')==='#'+en.target.id); });
      }});
    },{rootMargin:'-20% 0px -70% 0px'});
    [].forEach.call(document.querySelectorAll('h2.sec[id]'),function(h){ obs.observe(h); });
  }
})();
"""


def _esc(text: str) -> str:
    return esc(text)


def _csv_safe(text: str) -> str:
    # صيغة Excel تبدأ بـ = + - @ تُنفَّذ عند الفتح؛ الفاصلة العليا تمنعها
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def _stamp(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    return (f'<button class="ts" data-t="{float(seconds):.3f}" '
            f'title="اسمع المقطع الذي بُني منه هذا">'
            f'{_esc(seconds_to_display(seconds))}</button>')


def _heading(anchor: str, title: str, count: Optional[int] = None) -> str:
    badge = f'<span class="count">{count}</span>' if count else ""
    return f'<h2 class="sec" id="{anchor}">{_esc(title)}{badge}</h2>'


def _objectives(pack: StudyPack) -> str:
    if not pack.objectives:
        return ""
    items = "".join(
        f"<li><span>{_esc(o.text)} {_stamp(o.source_start)}</span></li>"
        for o in pack.objectives)
    return (_heading("goals", "أهداف التعلّم", len(pack.objectives))
            + f'<ul class="obj">{items}</ul>')


def _review_map(plan: Optional[DocumentPlan]) -> str:
    """خريطة المراجعة: كل قسم من الخطة بنقاطه — تعمل بلا نموذج لغوي."""
    if plan is None or not plan.sections:
        return ""
    from document.exporters.pptx_export import section_bullets

    units: List[str] = []
    for number, section in enumerate(plan.sections, start=1):
        # صفحة قراءة لا شريحة: الخطوة تُعرض كاملة دون اقتطاع
        bullets = section_bullets(section, max_chars=600, max_items=20,
                                condense=False)
        has_steps = any(b.kind == "step" for b in section.blocks)
        shots = sum(1 for b in section.blocks
                    if b.kind == "figure" and b.image_filename)
        lead = (f'<p class="lead">{_esc(section.summary)}</p>'
                if section.summary else "")
        if bullets:
            tag = "ol" if has_steps and all(D.split_step(b)[0] for b in bullets) else "ul"
            lines = "".join(f"<li>{_esc(D.split_step(b)[1] or b)}</li>"
                            for b in bullets)
            points = f"<{tag}>{lines}</{tag}>"
        else:
            points = ""
        if not (lead or points):
            continue
        meta = "".join([
            f'<span class="tag">{D.ar_count(shots, "figure")}</span>' if shots else "",
            _stamp(section.start_timestamp)])
        units.append(
            '<details class="unit"><summary>'
            f'<span class="n">{number}</span>'
            f'<span class="t">{_esc(section.title)}</span>{meta}</summary>'
            f'<div class="body">{lead}{points}</div></details>')
    if not units:
        return ""
    return (_heading("map", "خريطة المراجعة", len(units))
            + f'<div class="map">{"".join(units)}</div>')


def _glossary(pack: StudyPack) -> str:
    if not pack.glossary:
        return ""
    defined = [t for t in pack.glossary if (t.definition or "").strip()]
    bare = [t for t in pack.glossary if not (t.definition or "").strip()]
    out = [_heading("terms", "المصطلحات", len(pack.glossary))]
    if defined:
        cards = "".join(
            f'<div class="term"><h3>{_esc(t.term)}</h3>'
            f'<p>{_esc(t.definition)}</p>'
            f'<div style="margin-top:6px"><span class="tag">'
            f'{_ORIGIN_LABEL.get(t.origin, t.origin)}</span> '
            f'{_stamp(t.source_start)}</div></div>' for t in defined)
        out.append(f'<div class="terms">{cards}</div>')
    if bare:
        visible, rest = bare[:_CHIPS_VISIBLE], bare[_CHIPS_VISIBLE:]
        chips = "".join(f'<span class="chip">{_esc(t.term)}</span>' for t in visible)
        chips += "".join(f'<span class="chip more">{_esc(t.term)}</span>'
                         for t in rest)
        more = (f'<button class="btn" id="chipsMore">عرض {len(rest)} مصطلحًا آخر'
                '</button>' if rest else "")
        out.append(
            '<div class="card" style="margin-top:14px">'
            '<strong>مصطلحات وردت في المادة</strong>'
            '<p class="note-sm">قائمة بما ورد في المادة أو تكرّر في الشرح '
            '— للمراجعة والبحث، دون تعريفات.</p>'
            f'<div class="chips" id="chipsBox">{chips}</div>{more}</div>')
    return "".join(out)


def _questions(pack: StudyPack) -> str:
    if not pack.questions:
        return ""
    items: List[str] = []
    for index, question in enumerate(pack.questions, start=1):
        box_id = f"a{index}"
        options = ""
        if question.kind == "mcq" and question.options:
            letters = "أبجدهوزحطي"
            options = ('<ul class="opts">' + "".join(
                f'<li class="opt" role="button" tabindex="0" data-v="{_esc(o)}">'
                f'<span class="k">{letters[i] if i < len(letters) else i + 1}</span>'
                f'<span>{_esc(o)}</span></li>'
                for i, o in enumerate(question.options)) + "</ul>")
        why = (f'<div class="why">{_esc(question.explanation)}</div>'
               if question.explanation else "")
        level = _LEVEL_LABEL.get(question.difficulty, "")
        items.append(
            f'<li><div class="card qcard" data-answer="{_esc(question.answer)}">'
            '<div class="qhead"><span class="qnum"></span>'
            f'<span class="tag">{_KIND_LABEL.get(question.kind, question.kind)}</span>'
            + (f'<span class="tag">{level}</span>' if level else "")
            + f'{_stamp(question.source_start)}</div>'
            f'<p class="qtext">{_esc(question.question)}</p>{options}'
            f'<button class="btn reveal" data-for="{box_id}">إظهار الإجابة</button>'
            f'<div class="answer hidden" id="{box_id}" style="margin-top:10px">'
            f'<b>الإجابة:</b> {_esc(question.answer)}{why}</div>'
            "</div></li>")
    return (_heading("quiz", "اختبر نفسك", len(pack.questions))
            + f'<ol class="q">{"".join(items)}</ol>')


def _flashcards(pack: StudyPack) -> str:
    if not pack.flashcards:
        return ""
    cards = "".join(
        '<button class="flash" aria-label="اقلب البطاقة">'
        f'<span class="face front">{_esc(c.front)}</span>'
        f'<span class="face back">{_esc(c.back)}</span>'
        '<span class="hint">اضغط للقلب</span></button>'
        for c in pack.flashcards)
    return (_heading("cards", "بطاقات المراجعة", len(pack.flashcards))
            + f'<div class="deck">{cards}</div>')


def _kind_label(pack: StudyPack) -> str:
    """اسم الناتج بما فيه فعلًا.

    رُصد (1.15.1): صفحةٌ عنوانها «دليل المذاكرة» وفيها 25 مصطلحًا بلا
    تعريف، ولا هدف ولا سؤال ولا بطاقة. الاسم وعدٌ لم يُسلَّم.
    """
    return "دليل المذاكرة" if pack.has_learning_items() else "مسرد المصطلحات"


def _notice(pack: StudyPack) -> str:
    """لماذا لا أسئلة؟ — يُقال صراحةً بدل أن تبدو الأداة فقيرة بلا سبب."""
    if pack.has_learning_items():
        if not pack.failures:
            return ""
        return ('<div class="notice"><b>الحزمة ناقصة</b>'
                f'تعذّر توليد {len(pack.failures)} دفعة عند المزوّد، فالأسئلة '
                'والبطاقات من بقية التسجيل فقط. أعد المعالجة لإكمالها.</div>')
    if pack.failures:
        why = (f'تعذّر توليد الأهداف والأسئلة والبطاقات عند المزوّد '
               f'({_esc(pack.failures[0])}). أعد المعالجة لإكمالها.')
    elif pack.generated_by in ("screen", "none"):
        why = ('لم يُضبط مزوّد ذكاء اصطناعي للحزمة التعليمية، فهذه مصطلحات '
               'مستخرجة من التسجيل وحده، بلا تعريفات ولا أسئلة.')
    elif pack.dropped:
        why = (f'رفض التحقّق {len(pack.dropped)} عنصرًا لم يثبت مصدره في التفريغ، '
               'فبقيت المصطلحات وحدها.')
    else:
        why = ('لم يخرج من النموذج هدفٌ ولا سؤال، فبقيت المصطلحات وحدها. '
               'سبب ذلك في سجلّ البرنامج (app.log)؛ أعد المعالجة لإكمال الحزمة.')
    return f'<div class="notice"><b>هذا مسرد مصطلحات لا دليل مذاكرة</b>{why}</div>'


def _failures(pack: StudyPack) -> str:
    if not pack.failures:
        return ""
    items = "".join(f"<li>{_esc(reason)}</li>" for reason in pack.failures[:30])
    return ('<details class="dropped"><summary>'
            f'تعذّرت {len(pack.failures)} دفعة عند المزوّد — اضغط للتفاصيل'
            f'</summary><ul>{items}</ul></details>')


def _dropped(pack: StudyPack) -> str:
    if not pack.dropped:
        return ""
    # الشفافية هنا ليست زينة: المعلّم الذي يرى عشرة أسئلة ولا يعرف أن
    # ستّة رُفضت سيظنّ الأداة ضعيفة، والحقيقة أنها كانت دقيقة.
    items = "".join(f"<li>{_esc(reason)}</li>" for reason in pack.dropped[:60])
    return ('<details class="dropped"><summary>'
            f'أُسقط {len(pack.dropped)} عنصرًا في التحقّق — اضغط للتفاصيل'
            f'</summary><ul>{items}</ul></details>')


def _stats(pack: StudyPack, plan: Optional[DocumentPlan]) -> str:
    cells = []
    if plan is not None and plan.sections:
        cells.append((len(plan.sections), D.ar_noun(len(plan.sections), "section")))
    for count, kind in ((len(pack.objectives), "objective"),
                        (len(pack.questions), "question"),
                        (len(pack.glossary), "term"),
                        (len(pack.flashcards), "card")):
        if count:
            cells.append((count, D.ar_noun(count, kind)))
    return ('<div class="stats">' + "".join(
        f'<div class="stat"><b>{n}</b><span>{label}</span></div>'
        for n, label in cells) + "</div>") if cells else ""


def render_study_html(pack: StudyPack, subtitle: str = "",
                      plan: Optional[DocumentPlan] = None) -> str:
    kind = _kind_label(pack)
    title = _esc(pack.title or (plan.title if plan else "") or kind)
    sections = [
        ("goals", "الأهداف", _objectives(pack)),
        ("map", "خريطة المراجعة", _review_map(plan)),
        ("quiz", "اختبر نفسك", _questions(pack)),
        ("terms", "المصطلحات", _glossary(pack)),
        ("cards", "البطاقات", _flashcards(pack)),
    ]
    nav = "".join(f'<a class="nav" href="#{anchor}">{label}</a>'
                  for anchor, label, body in sections if body)
    reveal = ('<button class="btn" id="revealAll">إظهار كل الإجابات</button>'
              if pack.questions else "")
    body = "".join(part for _, _, part in sections)
    return (
        "<!doctype html>\n"
        '<html lang="ar" dir="rtl">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{kind} — {title}</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
        '<header class="hero"><div class="in">'
        f'<span class="kicker">{kind}</span>'
        f"<h1>{title}</h1>"
        + (f'<p class="sub">{_esc(subtitle)}</p>' if subtitle else "")
        + _stats(pack, plan) + "</div></header>\n"
        f'<nav class="bar" aria-label="أقسام الدليل"><div class="in">{nav}'
        '<span class="spacer"></span>' + reveal +
        '<button class="btn" id="linkVideo" title="يبقى الملف على جهازك — '
        'لا يُنسخ ولا يُرفع">ربط التسجيل</button>'
        '<button class="btn" id="printBtn">طباعة</button></div></nav>\n'
        f'<main class="wrap">{_notice(pack)}{body}{_failures(pack)}{_dropped(pack)}'
        '<footer class="end">أُعدّ هذا الدليل آليًّا من التسجيل؛ راجع المقطع '
        'المرتبط بكل عنصر للتحقّق منه.</footer></main>\n'
        '<aside class="mini hidden" id="mini"><button id="miniClose" '
        'aria-label="إغلاق المشغّل">✕</button>'
        '<video id="vid" controls preload="metadata"></video></aside>\n'
        '<input id="pick" type="file" accept="video/*,audio/*" class="hidden">\n'
        f"<script>{_JS}</script>\n</body>\n</html>\n")


# ---------------------------------------------------------------------
def _load_pack(ctx: ExportContext) -> Optional[StudyPack]:
    """الحزمة من السياق، أو من ``study.json`` بجوار المستند.

    القراءة من القرص هي ما يجعل ``--rebuild`` يُعيد تصيير الدليل بلا
    استدعاء واحد للنموذج — وهو المسار الوحيد في البرنامج الذي قد يكلّف
    مالًا أو دقائق انتظار.
    """
    from document.privacy import scrub_study_pack

    pack = ctx.options.get("study_pack")
    if isinstance(pack, StudyPack):
        return scrub_study_pack(pack, anonymize=ctx.anonymize)
    path = ctx.base_path.parent / "study.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        import json

        loaded = StudyPack(**json.loads(path.read_text(encoding="utf-8")))
        return scrub_study_pack(loaded, anonymize=ctx.anonymize)
    except Exception as exc:
        logger.warning(f"تعذّرت قراءة study.json: {exc}")
        return None


def export_study(ctx: ExportContext) -> Optional[Path]:
    from document.privacy import atomic_write_text, check_cancel

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    pack = _load_pack(ctx)
    if pack is None:
        # الحزمة معطّلة أصلًا — الصمت هو الصحيح. سطرُ سجلٍّ هنا يظهر
        # لكل مستخدم في كل مهمة عن ميزة لم يطلبها.
        return None
    if pack.is_empty():
        logger.info("الحزمة التعليمية فارغة — يُتخطّى دليل المذاكرة.")
        return None
    path = ctx.sibling(".study.html")
    atomic_write_text(path, render_study_html(pack, ctx.plan.subtitle,
                                              ctx.plan))
    return path


def _anki_lesson_name(ctx: ExportContext, pack: StudyPack) -> str:
    """اسم الدرس للمجموعة والوسم — من عنوان الحزمة أو الخطة أو الملف."""
    raw = (pack.title or getattr(ctx.plan, "title", "") or "").strip()
    if not raw:
        raw = ctx.base_path.stem
    # «::» فاصل مجموعات فرعية في Anki والفاصلة فاصل أعمدة هنا؛
    # عنوان يحملهما يفتح مجموعة غريبة أو يكسر التوجيهات.
    name = re.sub(r"[:#,\r\n]+", " ", raw)
    name = " ".join(name.split()).strip(" ._-")[:80].strip()
    return name or "درس بلا عنوان"


def export_flashcards(ctx: ExportContext) -> Optional[Path]:
    """بطاقات بصيغة يستوردها Anki مباشرةً (D-308/D-313).

    حيًّا على v1.30.30: عمود ``SourceTime`` ثالثًا سقط عند استيراد
    Basic (حقلان فقط) ودخلت البطاقات مجموعة Default بلا وسم.
    الآن وقت المصدر داخل ظهر البطاقة نفسه ووسمًا، والمجموعة والوسم
    باسم الدرس عبر ``#deck column``/``#tags column`` (عمود المجموعة
    ينشئها في Anki إن لم توجد، بخلاف ``#deck`` الذي يضبط الموجودة
    فقط). الوجه سؤال كامل والتكرار القريب يُحذف هنا أيضًا فتصلح
    الحزم المحفوظة القديمة عند إعادة البناء بلا نداء نموذج.
    فاصلة و``utf-8-sig`` ليفتح Excel العربية سليمًا، وتوجيهات ``#``
    يقرأها Anki ولا تدخل بطاقة زائدة.
    """
    from ai.study_verify import fold, is_near_duplicate_card, question_front
    from document.privacy import atomic_write_with, check_cancel

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    pack = _load_pack(ctx)
    if pack is None or not pack.flashcards:
        return None
    lesson = _anki_lesson_name(ctx, pack)
    deck = f"معين::{lesson}"
    lesson_tag = "معين::" + re.sub(r"\s+", "_", lesson)
    path = ctx.sibling(".flashcards.csv")

    def _write(tmp: Path) -> None:
        with open(tmp, "w", encoding="utf-8-sig", newline="") as handle:
            handle.write("#separator:comma\n")
            handle.write("#html:false\n")
            handle.write("#notetype:Basic\n")
            handle.write(f"#deck:{deck}\n")
            handle.write("#columns:Front,Back,Tags,Deck\n")
            handle.write("#tags column:3\n")
            handle.write("#deck column:4\n")
            writer = csv.writer(handle)
            seen: set = set()
            kept: list = []
            for card in pack.flashcards:
                check_cancel(ctx.cancel_token)
                front = question_front(card.front or "")
                back = " ".join((card.back or "").split())
                if not front or not back or fold(front) in seen:
                    continue
                if is_near_duplicate_card(front, back, kept):
                    continue
                seen.add(fold(front))
                kept.append(Flashcard(front=front, back=back))
                tags = [lesson_tag]
                if card.source_start is not None:
                    stamp = seconds_to_display(card.source_start)
                    back = f"{back}\n\nوقت المصدر في التسجيل: {stamp}"
                    tags.append("معين::وقت-المصدر-"
                                + stamp.replace(":", "-"))
                writer.writerow([
                    _csv_safe(front), _csv_safe(back),
                    " ".join(tags), deck])

    atomic_write_with(path, _write)
    return path


register("study", export_study)
register("flashcards", export_flashcards)
