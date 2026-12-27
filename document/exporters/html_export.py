"""صفحة ويب واحدة مستقلّة — أقوى مخرج تعليمي فعليًّا.

**لماذا تسبق PDF في الأولوية.** مستند Word ممتاز للطباعة والتحرير،
وعاجز عن ثلاثة أشياء يحتاجها المتعلّم: البحث الفوري داخل ساعتين من
الكلام، والقفز من فقرة إلى لحظتها في الفيديو، والفتح على الهاتف بلا
تثبيت شيء. هذه الصفحة تفعل الثلاثة، وتُطبع إلى PDF بضغطة من المتصفّح.

**ملف واحد بلا أي اعتماد خارجي.** لا CDN ولا خطوط شبكية ولا JavaScript
مستورد: الصور تُضمَّن كـ ``data:`` والأنماط والسكربت داخل الملف. السبب
عمليّ لا جماليّ — المعلّم يرسلها بالبريد أو يضعها على USB، ولو حملت
مرجعًا خارجيًّا واحدًا لانكسرت عند أول جهاز بلا إنترنت، وهو الجهاز الذي
بُني هذا البرنامج كلّه من أجله.

**ربط الفيديو بلا نسخه.** التسجيل قد يكون جيجابايتات؛ تضمينه عبث ونسخ
مساره يكسر عند أول نقل للملف. الحل: زرّ يختار الملف من الجهاز ويربطه
بمشغّل الصفحة عبر ``URL.createObjectURL`` — بلا رفع ولا نسخ، وكل توقيت
في الصفحة يصير نقطة قفزٍ داخله.
"""
from __future__ import annotations

import base64
import html
from pathlib import Path
from typing import List, Optional

from config.schemas import DocumentBlock, DocumentPlan
from document.alt_text import describe
from document.exporters import ExportContext, register, sanitized_context
from utils.logger import logger
from utils.timestamps import seconds_to_display

#: سقف تضمين الصور. فوقه تُربط الصفحة بمجلد ``keyframes`` نسبيًّا بدل
#: نفخ الملف. الرقم مقيس على الحالة السيّئة: محاضرة ساعتين بسقف 150
#: لقطة × ~180KB ≈ 27MB خامًا، و‏base64 يضيف الثلث — ملف 36MB لا يفتحه
#: متصفّح هاتف. دون السقف تبقى الصفحة ملفًّا واحدًا قابلًا للإرسال.
MAX_EMBEDDED_IMAGE_BYTES = 12 * 1024 ** 2
#: بين السقف وثلاثة أضعافه تُضمَّن الصور **مصغّرة** بدل ربطها: على تشغيل
#: حقيقي (128 لقطة، 16.3MB) خرجت صفحة HTML لا تعمل إن أُرسلت وحدها.
#: التصغير إلى 1280px بجودة 70 يقارب ثلث الحجم ويبقي نصّ الواجهات مقروءًا.
COMPACT_EMBED_FACTOR = 3
COMPACT_MAX_WIDTH = 1280
COMPACT_QUALITY = 70

_CSS = """
:root{
  --bg:#f6f7fb; --card:#ffffff; --ink:#15161c; --muted:#5b6070;
  --line:#e3e5ee; --brand:#0F766E; --brand-soft:#e6f2f0; --mark:#ffe9a8;
  --masthead:#0B2E2A;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#14151c; --card:#1c1e28; --ink:#eceef6; --muted:#9aa0b4;
    --line:#2b2e3c; --brand:#5FC4B8; --brand-soft:#16302d; --mark:#5a4a12;
    --masthead:#0B2E2A;
  }
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
@media (prefers-reduced-motion:reduce){html{scroll-behavior:auto}}
:focus-visible{outline:3px solid var(--brand); outline-offset:2px}
body{overflow-wrap:break-word}
body{
  margin:0; background:var(--bg); color:var(--ink); direction:rtl;
  font-family:"Segoe UI","Tahoma","Noto Naskh Arabic","Arial",sans-serif;
  font-size:16px; line-height:1.9;
}
a{color:var(--brand)}
.wrap{display:grid; grid-template-columns:300px minmax(0,1fr); gap:24px;
  max-width:1280px; margin:0 auto; padding:0 20px 80px}
aside{position:sticky; top:0; align-self:start; max-height:100vh;
  overflow:auto; padding:20px 0}
main{min-width:0; padding:20px 0}

header.masthead{background:var(--masthead); color:#fff; padding:28px 20px; margin-bottom:8px}
header.masthead .brand{float:left; height:52px; max-width:180px; object-fit:contain;
  background:#fff; border-radius:10px; padding:6px 10px; margin-inline-start:16px}
header.masthead .inner{max-width:1280px; margin:0 auto}
header.masthead h1{margin:0 0 6px; font-size:1.7rem; line-height:1.5}
header.masthead .sub{opacity:.85; font-size:.95rem}
.facts{display:flex; flex-wrap:wrap; gap:8px 18px; margin-top:14px; font-size:.85rem; opacity:.9}

.card{background:var(--card); border:1px solid var(--line); border-radius:14px;
  padding:18px 20px; margin-bottom:18px}
.card h2{margin:0 0 10px; font-size:1.2rem; color:var(--brand)}
.card h3{margin:18px 0 6px; font-size:1rem; color:var(--muted); font-weight:600}

#search{width:100%; padding:11px 14px; border:1px solid var(--line);
  border-radius:10px; background:var(--card); color:var(--ink); font:inherit; font-size:.95rem}
#searchNote{font-size:.8rem; color:var(--muted); margin:8px 2px 14px; min-height:1.2em}

nav ol{list-style:none; margin:0; padding:0; counter-reset:sec}
nav li{margin:2px 0}
nav a{display:block; padding:7px 10px; border-radius:8px; text-decoration:none;
  color:var(--ink); font-size:.9rem; border-inline-start:3px solid transparent}
nav a:hover{background:var(--brand-soft)}
nav a.active{background:var(--brand-soft); border-inline-start-color:var(--brand); font-weight:600}
nav .t{color:var(--muted); font-size:.78rem; margin-inline-start:6px;
  direction:ltr; display:inline-block; unicode-bidi:isolate}

section.chapter{scroll-margin-top:16px}
section.chapter > h2{
  font-size:1.25rem; color:var(--brand); margin:0 0 4px;
  border-bottom:2px solid var(--brand-soft); padding-bottom:8px}
.summary{color:var(--muted); font-size:.93rem; margin:0 0 14px}
p.para{margin:0 0 14px; text-align:justify}
ul.bullets{margin:0 0 14px; padding-inline-start:22px}
.step{display:flex; gap:12px; align-items:flex-start; margin:0 0 12px}
.step .n{flex:none; width:28px; height:28px; border-radius:50%;
  background:var(--brand); color:#fff; font-weight:700; font-size:.9rem;
  display:flex; align-items:center; justify-content:center}
.step p{margin:3px 0 0}
.review{display:inline-block; margin-inline-start:6px; padding:0 6px; border-radius:6px;
  border:1px dashed var(--muted); color:var(--muted); font-size:.78rem; font-weight:400}
.note{margin:0 0 14px; padding:10px 14px; border-inline-start:4px solid var(--brand);
  background:var(--brand-soft); border-radius:0 8px 8px 0; font-size:.95rem}
blockquote{margin:0 0 14px; padding:10px 16px; border-inline-start:3px solid var(--brand);
  background:var(--brand-soft); border-radius:0 8px 8px 0}

figure{margin:0 0 20px; background:var(--card); border:1px solid var(--line);
  border-radius:12px; overflow:hidden}
figure img{display:block; width:100%; height:auto; background:#000}
figcaption{padding:10px 14px; font-size:.88rem; color:var(--muted);
  border-top:1px solid var(--line)}
details.ocr{padding:0 14px 10px; font-size:.85rem}
details.ocr summary{cursor:pointer; color:var(--brand)}
details.ocr pre{white-space:pre-wrap; background:var(--bg); padding:10px;
  border-radius:8px; margin:8px 0 0; font-size:.82rem; direction:rtl}

.ts{display:inline-block; direction:ltr; unicode-bidi:isolate;
  font-variant-numeric:tabular-nums; font-size:.8rem; padding:2px 8px;
  border-radius:999px; background:var(--brand-soft); color:var(--brand);
  border:1px solid transparent; cursor:pointer; font-family:inherit}
.ts:hover{border-color:var(--brand)}

#player{position:sticky; top:0; z-index:5; background:var(--card);
  border:1px solid var(--line); border-radius:12px; padding:12px; margin-bottom:18px}
#player video{width:100%; border-radius:8px; display:block; background:#000}
#player .hint{font-size:.84rem; color:var(--muted); margin:0 0 8px}
#pickWrap input{font:inherit; font-size:.85rem}

mark{background:var(--mark); color:inherit; border-radius:3px; padding:0 2px}
.hidden{display:none !important}
.empty{color:var(--muted); font-style:italic}

@media (max-width:900px){
  .wrap{grid-template-columns:1fr; padding:0 14px 60px}
  aside{position:static; max-height:none; padding-top:8px}
}
@media print{
  :root{--bg:#fff; --card:#fff; --ink:#000; --muted:#333; --line:#ccc;
    --brand:#0B4F47; --brand-soft:#eee; --mark:#ffe9a8; --masthead:#fff}
  aside,#player,#searchWrap,.ts{display:none !important}
  header.masthead{background:#fff; color:#000}
  .step .n{background:#fff; color:#000; border:1px solid #000}
  .hidden{display:block !important}
  body{background:#fff; color:#000; font-size:12pt}
  .wrap{display:block; max-width:none; padding:0}
  .card,figure{border-color:#ccc; break-inside:avoid}
  /* D-306: كسر صفحة قبل كل قسم عند الطباعة ترك صفحات نصف فارغة
     لقسم قصير؛ الأقسام تتدفق وعنوانها لا ينفصل عن محتواه. */
  section.chapter{break-before:auto}
  section.chapter > h2{break-after:avoid}
  figure{break-inside:avoid}
  a{text-decoration:none; color:#000}
}
"""

_JS = """
(function(){
  var video=null, pending=null;
  var pick=document.getElementById('pick');
  if(pick){
    pick.addEventListener('change',function(){
      var f=pick.files && pick.files[0];
      if(!f) return;
      var el=document.getElementById('vid');
      el.src=URL.createObjectURL(f);
      el.classList.remove('hidden');
      document.getElementById('pickWrap').classList.add('hidden');
      video=el;
      if(pending!==null){ seek(pending); pending=null; }
    });
  }
  function seek(t){
    if(!video){ pending=t; alert('اختر ملف التسجيل أولًا من أعلى الصفحة.'); return; }
    video.currentTime=t; video.play().catch(function(){});
    video.scrollIntoView({block:'nearest'});
  }
  document.addEventListener('click',function(e){
    var b=e.target.closest('.ts'); if(!b) return;
    seek(parseFloat(b.getAttribute('data-t')||'0'));
  });

  // ---- البحث: يُخفي الأقسام التي لا تطابق ويُبرز المطابقات ----------
  var box=document.getElementById('search');
  var note=document.getElementById('searchNote');
  var chapters=[].slice.call(document.querySelectorAll('section.chapter'));
  var links={}; [].forEach.call(document.querySelectorAll('nav a'),function(a){
    links[a.getAttribute('href').slice(1)]=a; });

  // النصّ الأصلي محفوظ مرّة واحدة: الإبراز يعيد كتابة innerHTML، وبلا
  // نسخة أصلية يصير البحث الثاني إبرازًا فوق إبراز حتى تتلف العُقدة.
  var marks=[].slice.call(document.querySelectorAll('[data-searchable]'));
  marks.forEach(function(n){ n.setAttribute('data-orig', n.textContent); n._origHtml=n.innerHTML; });

  function esc(s){ return s.replace(/[.*+?^${}()|[\\]\\\\]/g,'\\\\$&'); }
  function clear(){
    marks.forEach(function(n){ n.innerHTML = n._origHtml; });
    chapters.forEach(function(c){ c.classList.remove('hidden'); });
    for(var k in links) links[k].classList.remove('hidden');
    note.textContent='';
  }
  // صياغة العدد عربيًّا: مفرد/مثنى/جمع قلّة (3–10 «فقرات») ثم مفرد
  // منصوب فوق العشرة — «3 فقرة» التي ظهرت حيًّا على v1.30.29 خطأ (D-272).
  function hitsNote(hits){
    if(!hits) return 'لا نتائج.';
    if(hits===1) return 'مطابقات في فقرة واحدة';
    if(hits===2) return 'مطابقات في فقرتين';
    var rest=hits%100;
    if(rest>=3 && rest<=10) return 'مطابقات في '+hits+' فقرات';
    return 'مطابقات في '+hits+' فقرة';
  }
  var timer=null;
  if(box) box.addEventListener('input',function(){
    clearTimeout(timer); timer=setTimeout(run,140);
  });
  function run(){
    var q=box.value.trim();
    if(q.length<2){ clear(); return; }
    var re=new RegExp(esc(q),'gi'), hits=0;
    chapters.forEach(function(ch){
      var found=0;
      [].forEach.call(ch.querySelectorAll('[data-searchable]'),function(n){
        var orig=n.getAttribute('data-orig');
        if(orig.toLowerCase().indexOf(q.toLowerCase())===-1){
          n.innerHTML=n._origHtml; return;
        }
        found++;
        var out='', last=0, m;
        re.lastIndex=0;
        while((m=re.exec(orig))!==null){
          out+=escapeHtml(orig.slice(last,m.index))+'<mark>'+escapeHtml(m[0])+'</mark>';
          last=m.index+m[0].length;
          if(m.index===re.lastIndex) re.lastIndex++;
        }
        out+=escapeHtml(orig.slice(last));
        n.innerHTML=out;
      });
      hits+=found;
      ch.classList.toggle('hidden',found===0);
      var a=links[ch.id]; if(a) a.classList.toggle('hidden',found===0);
    });
    var introHits=0;
    marks.forEach(function(n){
      if(n.closest('section.chapter')) return;
      var orig=n.getAttribute('data-orig');
      if(orig.toLowerCase().indexOf(q.toLowerCase())===-1){ n.innerHTML=n._origHtml; return; }
      introHits++;
      var out='', last=0, m; re.lastIndex=0;
      while((m=re.exec(orig))!==null){
        out+=escapeHtml(orig.slice(last,m.index))+'<mark>'+escapeHtml(m[0])+'</mark>';
        last=m.index+m[0].length; if(m.index===re.lastIndex) re.lastIndex++;
      }
      n.innerHTML=out+escapeHtml(orig.slice(last));
    });
    hits+=introHits;
    if(introHits && hits===introHits){
      chapters.forEach(function(c){ c.classList.remove('hidden'); });
      for(var k2 in links) links[k2].classList.remove('hidden');
    }
    note.textContent = hitsNote(hits);
  }
  function escapeHtml(s){
    return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
  }

  // ---- إبراز القسم الحالي في الفهرس -------------------------------
  if('IntersectionObserver' in window){
    var obs=new IntersectionObserver(function(entries){
      entries.forEach(function(en){
        var a=links[en.target.id]; if(!a) return;
        if(en.isIntersecting){
          for(var k in links) links[k].classList.remove('active');
          a.classList.add('active');
        }
      });
    },{rootMargin:'-10% 0px -75% 0px'});
    chapters.forEach(function(c){ obs.observe(c); });
  }
})();
"""


def _esc(text: str) -> str:
    return html.escape(text or "", quote=True)


def _compact_bytes(path: Path) -> bytes:
    from document.privacy import stripped_image_bytes

    data = stripped_image_bytes(path, max_width=COMPACT_MAX_WIDTH,
                                quality=COMPACT_QUALITY)
    if data is None:
        raise ValueError(f"صورة لا تُقرأ: {path.name}")
    return data


def _data_uri(path: Path, compact: bool = False) -> Optional[str]:
    mime = "image/jpeg"
    data: Optional[bytes]
    try:
        if compact:
            data = _compact_bytes(path)
            mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        else:
            # إعادة ترميز دائمًا: البايتات الخام تحمل EXIF حرفيًّا.
            from document.privacy import stripped_image_bytes

            data = stripped_image_bytes(path)
            if data is None:
                return None
            mime = "image/png" if data.startswith(b"\x89PNG") else "image/jpeg"
        payload = base64.b64encode(data).decode("ascii")
    except Exception as exc:
        logger.warning(f"تعذّر تضمين الصورة {path.name}: {exc}")
        return None
    return f"data:{mime};base64,{payload}"


def _total_image_bytes(plan: DocumentPlan, images_dir: Path) -> int:
    total = 0
    for section in plan.sections:
        for block in section.blocks:
            if block.kind == "figure" and block.image_filename:
                from document.privacy import safe_image_path

                candidate = safe_image_path(images_dir, block.image_filename)
                if candidate is not None:
                    total += candidate.stat().st_size
    return total


def _stamp_button(timestamp: Optional[float], context: str = "") -> str:
    """زرّ توقيت. خارج الطباعة يقفز بالمشغّل؛ داخلها يختفي كليًّا.

    ‏D-323: ``aria-label`` وصفي باللحظة وسياق الكتلة — بلا ذلك كانت
    أزرار الطوابع أزواجًا مكررة الاسم بلا وصف (مثبت حيًا على
    v1.30.30)، فلا يميّز قارئ الشاشة فقرةً من لقطة عند اللحظة نفسها.
    """
    if timestamp is None:
        return ""
    import math
    if not math.isfinite(float(timestamp)) or float(timestamp) < 0:
        return ""
    display = seconds_to_display(timestamp)
    label = f"اقفز إلى لحظة {display} في التسجيل"
    ctx = " ".join((context or "").split())[:80].strip()
    if ctx:
        label = f"{label}: {ctx}"
    return (f'<button class="ts" data-t="{float(timestamp):.3f}" '
            f'aria-label="{_esc(label)}" '
            f'title="اقفز إلى هذه اللحظة في التسجيل">'
            f'{_esc(display)}</button>')


def _review_mark(block: DocumentBlock) -> str:
    """وسم الكتلة التي لا يسندها كلامٌ ولا لقطة — انظر ``DocumentBlock.source``."""
    if getattr(block, "source", "") != "inferred":
        return ""
    return ('<span class="review" title="لم تُقل في التسجيل ولم تظهر في لقطة — '
            'استنتاجٌ يحتاج مراجعة">مقترحة — راجعها</span>')


def _render_block(block: DocumentBlock, images_dir: Path,
                  embed: object, step_number: int = 0,
                  link_prefix: str = "keyframes",
                  show_screen_text: bool = False) -> str:
    if block.kind == "paragraph":
        text = (block.text or "").strip()
        if not text:
            return ""
        return (f'<p class="para" data-searchable>{_esc(text)} '
                f'{_stamp_button(block.timestamp, text)}</p>')

    if block.kind == "bullets":
        items = [b for b in (block.bullets or []) if (b or "").strip()]
        if not items:
            return ""
        lines = "".join(f"<li data-searchable>{_esc(i)}</li>" for i in items)
        return f'<ul class="bullets">{lines}</ul>'

    if block.kind == "quote":
        text = (block.text or "").strip()
        if not text:
            return ""
        return f'<blockquote data-searchable>{_esc(text)}</blockquote>'

    if block.kind == "figure":
        return _render_figure(block, images_dir, embed, link_prefix,
                              show_screen_text)

    if block.kind == "step":
        text = (block.text or "").strip()
        if not text:
            return ""
        return (f'<div class="step"><span class="n">{step_number}</span>'
                f'<p data-searchable>{_esc(text)}{_review_mark(block)} '
                f'{_stamp_button(block.timestamp, text)}</p></div>')

    if block.kind == "note":
        text = (block.text or "").strip()
        if not text:
            return ""
        return (f'<div class="note" data-searchable><strong>ملاحظة: </strong>'
                f'{_esc(text)}{_review_mark(block)}</div>')

    # نوعٌ لا يعرفه المُصيِّر يُعرض فقرةً: لا يضيع نصّ.
    text = (block.text or "").strip()
    return f'<p class="para" data-searchable>{_esc(text)}</p>' if text else ""


def _render_figure(block: DocumentBlock, images_dir: Path,
                   embed: object, link_prefix: str = "keyframes",
                   show_screen_text: bool = False) -> str:
    if not block.image_filename:
        return ""
    from document.privacy import safe_image_path, scrub_value

    path = safe_image_path(images_dir, block.image_filename)
    if path is None:
        # رابط رمزي محجوب أمنيًا: الشكل كله يسقط. المفقودة فعلًا وحدها
        # تبقي تسميتها ونص شاشتها حتى لا يضيع محتوى المستند.
        candidate = Path(images_dir) / Path(str(block.image_filename)).name
        if candidate.is_symlink() or Path(images_dir).is_symlink():
            return ""
        logger.warning(f"صورة مفقودة في HTML: {block.image_filename}")
        caption = scrub_value(block.caption or "").strip()
        ocr = (scrub_value(block.ocr_text or "").strip()
               if show_screen_text else "")
        if not caption and not ocr:
            return ""
        return ('<figure><figcaption><span data-searchable>'
                f'{_esc(caption)}</span> {_stamp_button(block.timestamp, caption)}'
                '</figcaption>'
                + (f'<details class="ocr"><summary>نصّ الشاشة</summary>'
                   f'<pre data-searchable>{_esc(ocr)}</pre></details>' if ocr else '')
                + '</figure>')

    if callable(embed):
        # مُصيِّر آخر (مشغّل SCORM) يقرّر مسار الصورة في حزمته
        src = embed(path)
    else:
        if embed:
            src = _data_uri(path, compact=embed == "compact")
        else:
            from urllib.parse import quote

            # basename مرمّز فقط: «../images/original.jpg» كان عبورًا حرفيًّا.
            src = f"{quote(link_prefix)}/{quote(path.name)}"
    if src is None:
        return ""

    caption = scrub_value(block.caption or "").strip()
    # النصّ البديل ليس التسمية: التسمية قد تكون فارغة، والبديل لا يكون
    # فارغًا أبدًا (WCAG 1.1.1) — انظر ``document/alt_text``.
    # إطفاء إظهار نص الشاشة يسري على النص البديل أيضًا (D-234):
    # لا يخرج نص الشاشة من باب alt وهو مطفأ من باب details.
    alt_block = block if show_screen_text else block.model_copy(
        update={"ocr_text": ""})
    alt = describe(alt_block, block.image_id)
    parts = [f'<figure><img loading="lazy" src="{_esc(src)}" alt="{_esc(alt)}">']
    if caption or block.timestamp is not None:
        parts.append('<figcaption><span data-searchable>'
                     f'{_esc(caption)}</span> {_stamp_button(block.timestamp, caption)}'
                     '</figcaption>')
    ocr = (scrub_value(block.ocr_text or "").strip()
           if show_screen_text else "")
    if ocr:
        # نصّ الشاشة قابل للبحث لكنه مطويّ: هو مادة بحثٍ لا مادة قراءة،
        # وبسطُه يُغرق الصفحة بنصٍّ آليٍّ متقطّع.
        parts.append('<details class="ocr"><summary>نصّ الشاشة</summary>'
                     f'<pre data-searchable>{_esc(ocr)}</pre></details>')
    parts.append("</figure>")
    return "".join(parts)


def _render_nav(plan: DocumentPlan) -> str:
    items: List[str] = []
    for index, section in enumerate(plan.sections, start=1):
        stamp = ("" if section.start_timestamp is None
                 else f'<span class="t">{_esc(seconds_to_display(section.start_timestamp))}</span>')
        items.append(f'<li><a href="#sec{index}">{_esc(section.title)}{stamp}</a></li>')
    return "<nav><ol>" + "".join(items) + "</ol></nav>"


def _render_facts(ctx: ExportContext) -> str:
    meta = ctx.metadata
    if ctx.plan.generated_by == "recording":
        # دليل «سجّلني»: الإجراءات والخطوات، لا مدة فيديو.
        steps = sum(1 for s in ctx.plan.sections for b in s.blocks if b.kind == "step")
        facts = [f"الإجراءات: {len(ctx.plan.sections)}", f"الخطوات: {steps}"]
        return "".join(f'<span>{_esc(f)}</span>' for f in facts)
    # ما يحتاجه القارئ لا ما يحتاجه المطوّر: الأبعاد والترميز وعدد
    # الأقسام بيانات تشخيص، لا تعريفٌ بالمستند.
    processed = float(getattr(ctx.plan, "processed_duration_seconds", 0.0)
                      or 0.0)
    if processed and meta.duration_seconds and \
            processed < meta.duration_seconds - 1:
        facts = [f"مدة المقطع المعالج: {seconds_to_display(processed)}",
                 f"مدة الملف الأصلي: {seconds_to_display(meta.duration_seconds)}"]
    else:
        facts = [f"المدة: {seconds_to_display(meta.duration_seconds)}"]
    # مدة الوسائط تشمل ذيل صمت بعد آخر كلام، وملفات الترجمة تنتهي عند
    # آخر كلام بحقّ. فارق صامت بين الرقمين يبدو للعميل خطأً في أحد
    # المخرجين (D-274: مدة 34ث وآخر بطاقة 27.5ث)؛ يُفسَّر هنا حيث
    # يُرى، ولا تُمدّ بطاقة ترجمة فوق صمت لتطابق الرقم.
    segments = getattr(ctx.transcript, "segments", None) or []
    speech_end = max(
        (float(segment.end) for segment in segments
         if segment.end is not None),
        default=None)
    if (speech_end is not None
            and meta.duration_seconds - speech_end >= 2.0):
        facts.append(
            f"الكلام حتى {seconds_to_display(speech_end)}")
    return "".join(f'<span>{_esc(f)}</span>' for f in facts)


def _render_logo(ctx: ExportContext) -> str:
    """الشعار نفسه الذي في مستند Word (‏``document/branding.py``)، مضمَّنًا.

    كانت صفحة الويب بلا شعار وبلون مدرسةٍ قديم (‏#2D2E82) بينما المستند
    بجانبها بشعار معين أو شعار الجهة — مخرجان لمهمّةٍ واحدة بهويّتين.
    """
    from document.branding import logo_data_uri

    uri = logo_data_uri(ctx.document_config) if ctx.document_config is not None else ""
    return f'<img class="brand" src="{uri}" alt="الشعار">' if uri else ""


def render_html(ctx: ExportContext) -> str:
    """يبني الصفحة كاملةً كنصّ — منفصلة عن الكتابة ليسهُل اختبارها."""
    from document.privacy import check_cancel

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    plan = ctx.plan
    size = _total_image_bytes(plan, ctx.images_dir)
    embed: bool | str = size <= MAX_EMBEDDED_IMAGE_BYTES
    if not embed and size <= MAX_EMBEDDED_IMAGE_BYTES * COMPACT_EMBED_FACTOR:
        embed = "compact"
        logger.info(
            "صور المهمة %.1f ميغابايت — تُضمَّن مصغّرةً لتبقى الصفحة ملفًّا واحدًا.",
            size / 1024 ** 2)
    elif not embed:
        logger.info(
            "صور المهمة %.1f ميغابايت — تتجاوز سقف التضمين، "
            "فتُربط الصفحة بمجلد keyframes نسبيًّا.", size / 1024 ** 2)

    # مجلد التوزيع منفصل عن مجلد أصول المهمة متى تطابقا، فلا يُرفق
    # الأصل غير المرجعي ولا EXIF مع الصفحة عند إرسالها.
    sibling_keyframes = ctx.base_path.parent / "keyframes"
    try:
        same_dir = sibling_keyframes.resolve() == Path(ctx.images_dir).resolve()
    except OSError:
        same_dir = False
    link_prefix = f"{ctx.base_path.stem}_files" if same_dir else "keyframes"
    body: List[str] = []
    for index, section in enumerate(plan.sections, start=1):
        rendered: List[str] = []
        step = 0
        for block in section.blocks:
            if block.kind == "step":
                step += 1
            rendered.append(_render_block(block, ctx.images_dir, embed, step,
                                      link_prefix, ctx.show_screen_text))
        blocks = "".join(rendered)
        summary = (section.summary or "").strip()
        body.append(
            f'<section class="chapter" id="sec{index}">'
            f'<h2 data-searchable>{_esc(section.title)}</h2>'
            + (f'<p class="summary" data-searchable>{_esc(summary)}</p>'
               if summary else "")
            + (blocks or '<p class="empty">— لا محتوى في هذا القسم —</p>')
            + "</section>")

    intro: List[str] = []
    # D-306: صفر لقطات بعد حجب الوحيدة بلا تفسير داخل الصفحة.
    from document.figure_notice import no_figures_notice

    notice = no_figures_notice(
        plan, has_video=bool(getattr(ctx.metadata, "has_video", True)))
    if notice:
        intro.append(
            f'<div class="note" data-searchable><strong>ملاحظة: </strong>'
            f'{_esc(notice)}</div>')
    abstract = (plan.abstract or "").strip()
    points = [p for p in (plan.key_points or []) if (p or "").strip()]
    if abstract or points:
        intro.append('<div class="card"><h2>الملخّص</h2>')
        if abstract:
            intro.append(f'<p class="para" data-searchable>{_esc(abstract)}</p>')
        if points:
            intro.append("<h3>النقاط المفتاحية</h3><ul class=\"bullets\">"
                         + "".join(f'<li data-searchable>{_esc(p)}</li>'
                                   for p in points) + "</ul>")
        intro.append("</div>")

    from document.privacy import scrub_value as _scrub
    title = _esc(plan.title or _scrub(ctx.base_path.stem) or "دليل معين")
    subtitle = (plan.subtitle or "").strip()

    return (
        "<!doctype html>\n"
        '<html lang="ar" dir="rtl">\n<head>\n'
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{title}</title>\n"
        f"<style>{_CSS}</style>\n</head>\n<body>\n"
        '<header class="masthead"><div class="inner">'
        + _render_logo(ctx) +
        f"<h1>{title}</h1>"
        + (f'<div class="sub">{_esc(subtitle)}</div>' if subtitle else "")
        + f'<div class="facts">{_render_facts(ctx)}</div>'
        "</div></header>\n"
        '<div class="wrap">\n'
        '<aside>'
        '<div id="searchWrap">'
        '<input id="search" type="search" placeholder="ابحث في المحتوى…" '
        'autocomplete="off" aria-label="بحث">'
        '<div id="searchNote" role="status"></div></div>'
        + _render_nav(plan) +
        "</aside>\n<main>\n"
        + ("" if plan.generated_by == "recording" else
           '<div id="player"><p class="hint">اربط التسجيل بالصفحة ليصير كل '
           'توقيت نقطة قفز — الملف لا يُنسخ ولا يُرفع، ويبقى على جهازك.</p>'
           '<div id="pickWrap"><input id="pick" type="file" accept="video/*,audio/*"></div>'
           '<video id="vid" class="hidden" controls preload="metadata"></video></div>\n')
        + "".join(intro) + "".join(body) +
        "\n</main>\n</div>\n"
        f"<script>{_JS}</script>\n</body>\n</html>\n")


def export(ctx: ExportContext) -> Optional[Path]:
    from document.privacy import (
        atomic_write_text,
        check_cancel,
        safe_image_path,
        write_stripped_image,
    )

    check_cancel(ctx.cancel_token)
    ctx = sanitized_context(ctx)
    if not ctx.plan.sections:
        logger.warning("خطة بلا أقسام — تُخطّى صفحة HTML.")
        return None
    path = ctx.sibling(".html")
    size = _total_image_bytes(ctx.plan, ctx.images_dir)
    if size > MAX_EMBEDDED_IMAGE_BYTES * COMPACT_EMBED_FACTOR:
        # بلا تضمين: تُنسخ المرجعية الآمنة وحدها مجرّدة إلى مجلد أخٍ
        # للتوزيع — لا يُرفق مجلد keyframes بأصوله غير المرجعية.
        sibling_keyframes = path.parent / "keyframes"
        try:
            same_dir = (sibling_keyframes.resolve()
                        == Path(ctx.images_dir).resolve())
        except OSError:
            same_dir = False
        linked_dir = (path.parent / f"{path.stem}_files" if same_dir
                      else sibling_keyframes)
        for section in ctx.plan.sections:
            for block in section.blocks:
                check_cancel(ctx.cancel_token)
                if block.kind != "figure" or not block.image_filename:
                    continue
                source = safe_image_path(ctx.images_dir,
                                         block.image_filename)
                if source is not None:
                    write_stripped_image(source, linked_dir / source.name)
    atomic_write_text(path, render_html(ctx))
    return path


register("html", export)
