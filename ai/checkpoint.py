"""نقاط حفظ محلية لكل نداء ذكاء اصطناعي — لا خصم مضاعف عند الانقطاع.

المشكلة التي تحلّها هذه الوحدة: نداءٌ مُدار يُخصم على الخادم ثم تنقطع
الكهرباء/الشبكة قبل أن يصل الردّ أو قبل أن تُحفظ الخطة. عند إعادة
التشغيل كان النداء نفسه يُرسَل بمفتاح منع تكرار **جديد** (UUID لكل
نداء منطقي في الذاكرة فقط)، فلا يعرفه الخادم ويخصم ثانية.

التصميم — ثلاث طبقات، كلٌّ منها تُغلق نافذة خسارة مختلفة:

1. **مفتاح حتمي ثابت عبر إعادة التشغيل**: يُشتقّ من هوية المهمة
   (``scope``: بصمة المصدر + معرّف المهمة + مجلدها) ومن بصمة الطلب
   المنقّى نفسه (المزوّد/النموذج + النظام + المستخدم + سقف الرموز)
   ومن ترتيب تكرار الطلب المتماثل داخل المهمة. نفس الدفعة بعد قتل
   العملية تحمل المفتاح نفسه حرفيًا، فيتعرف الخادم على التكرار
   ويرفضه بلا خصم ثانٍ (``x-maeen-idempotency-key``).
2. **سجلّ نيّة قبل الإرسال** (``pending``) يُكتب ذرّيًا ويُزامَن
   (``fsync``) قبل مغادرة أي بايت: انقطاعٌ بعدها يترك شاهدًا محليًا
   بأن هذا المفتاح قد يكون خُصم، فلا يُستبدل بمفتاح جديد أبدًا.
3. **حفظ النتيجة فور عودة HTTP** (``done``) قبل أي فحص إلغاء أو
   معالجة: الاستئناف يقرأ النتيجة من القرص ولا يُرسل شيئًا، فلا خصم
   ولا فقدان لما دُفع ثمنه. الردّ المقطوع عند سقف الرموز يُحفظ
   كذلك (``truncated`` + النص الجزئي) ليعيد المستدعي المحاولة
   بسقف أعلى كما لو لم ينقطع شيء.

ما لا تستطيع هذه الوحدة إصلاحه وحدها: انقطاعٌ أثناء HTTP بعد خصم
الخادم وقبل وصول الردّ — النتيجة لا تُحفظ على الخادم (وعد الخصوصية)،
فالاستئناف بنفس المفتاح يعود بـ409 «اكتمل وخُصم» بلا خصم ثانٍ،
وتُوسم الدفعة ``lost`` فيسقط المستدعي إلى بديله المحلي لتلك الدفعة
وحدها بدل إعادة دفعها. صفر خصم مضاعف مضمون؛ استرجاع نصّ تلك
الدفعة وحدها غير ممكن دون حفظ الخادم للمحتوى.

الخصوصية: لا يُحفظ نصّ الطلب إطلاقًا — بصمته فقط. النتيجة المحفوظة
هي ما سيظهر في ``plan.json``/المستند أصلًا، وتبقى على الجهاز في
مجلد المهمة بجوار بقية نواتجها.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Optional

from utils.logger import logger

_SCHEMA = 1


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def request_fingerprint(provider_name: str, model: str, system_prompt: str,
                        user_prompt, max_tokens: int) -> str:
    """بصمة الطلب المنقّى كما سيغادر الجهاز — لا النص نفسه.

    الصور تدخل ببصمة بياناتها لا ببياناتها، فتغيّر لقطة واحدة يغيّر
    المفتاح (طلب مختلف فعلًا) دون حفظ أي صورة في سجلّ الحفظ.
    """
    digest = hashlib.sha256()
    digest.update(str(provider_name or "").encode("utf-8"))
    digest.update(b"\0")
    digest.update(str(model or "").encode("utf-8"))
    digest.update(b"\0")
    digest.update(str(int(max_tokens or 0)).encode("ascii"))
    digest.update(b"\0")
    digest.update((system_prompt or "").encode("utf-8"))
    digest.update(b"\0")
    if isinstance(user_prompt, list):
        for part in user_prompt:
            if not isinstance(part, dict):
                continue
            digest.update(str(part.get("type", "")).encode("utf-8"))
            digest.update(b"\0")
            if isinstance(part.get("text"), str):
                digest.update(part["text"].encode("utf-8"))
            elif isinstance(part.get("data"), str):
                digest.update(hashlib.sha256(
                    part["data"].encode("ascii", "ignore")).digest())
            digest.update(b"\0")
    else:
        digest.update(str(user_prompt or "").encode("utf-8"))
    return digest.hexdigest()


def _atomic_write_json(path: Path, payload: dict) -> None:
    """كتابة ذرّية مع ``fsync``: انقطاع كهرباء لا يترك JSON مقطوعًا."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    # مزامنة المجلد نفسه كي يصمد إنشاء الملف/استبداله لانقطاع الكهرباء
    # (على Windows قد لا تُفتح المجلدات هكذا — الأفضل جهدًا فقط).
    try:
        dir_fd = os.open(str(path.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


class AICheckpointStore:
    """سجلّ حفظ نداءات مهمة واحدة داخل ``<مجلد المهمة>/ai_checkpoints``.

    ``scope`` هوية المهمة الثابتة عبر الاستئناف. نسخة جديدة من
    المخزن (عملية جديدة بعد قتل/انقطاع) بنفس ``scope`` والمجلد
    تُعيد اشتقاق المفاتيح نفسها وتقرأ ما حُفظ.
    """

    def __init__(self, directory: Path, scope: str) -> None:
        self.directory = Path(directory)
        self.scope = str(scope or "")
        self._lock = threading.Lock()
        # ترتيب تكرار البصمة المتماثلة داخل هذا التشغيل: دفعتان
        # متماثلتان حرفيًا في مهمة واحدة نداءان منطقيان مختلفان
        # (يُخصم كلٌّ منهما)، والاستئناف يعيد ترتيب النداءات نفسه
        # فيعيد اشتقاق المفتاحين نفسهما بالترتيب نفسه.
        self._seen: dict[str, int] = {}

    # ------------------------------------------------------------------
    def key_for(self, fingerprint: str) -> str:
        """مفتاح منع التكرار الحتمي لهذا النداء — ثابت عبر إعادة التشغيل."""
        with self._lock:
            occurrence = self._seen.get(fingerprint, 0)
            self._seen[fingerprint] = occurrence + 1
        material = "\0".join((self.scope, fingerprint, str(occurrence)))
        return hashlib.sha256(material.encode("utf-8")).hexdigest()

    def _path(self, key: str) -> Path:
        return self.directory / f"{key}.json"

    def load(self, key: str) -> Optional[dict]:
        """سجلّ الحفظ إن وُجد وقُرئ؛ التالف يُعامل كـ``pending`` مجهول.

        ملفٌّ تالف لا يعني «لم يُخصم»: اسمه نفسه هو المفتاح، فيُعاد
        الإرسال بالمفتاح نفسه ويحسم الخادم (تكرار = رفض بلا خصم).
        """
        path = self._path(key)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            logger.warning(
                f"سجلّ حفظ ذكاء اصطناعي غير مقروء ({path.name}): {exc} — "
                "سيُعاد النداء بالمفتاح نفسه لا بمفتاح جديد.")
            return {"status": "pending", "corrupt": True,
                    "at": _mtime(path)}
        if not isinstance(data, dict) or data.get("key") != key:
            return {"status": "pending", "corrupt": True,
                    "at": _mtime(path)}
        return data

    # ------------------------------------------------------------------
    def mark_pending(self, key: str, fingerprint: str) -> None:
        """سجلّ النيّة قبل الإرسال — يُزامَن قبل مغادرة أي بايت.

        فشل الكتابة يصعد للمستدعي ليوقف النداء قبل الخصم: إرسالٌ
        بلا شاهد محلي هو بالضبط نافذة الخصم المضاعف عند الانقطاع.
        سجلٌّ ``pending`` قائم من تشغيل سابق يبقى كما هو (نفس المفتاح).
        """
        existing = self.load(key)
        if existing is not None and not existing.get("corrupt"):
            return
        _atomic_write_json(self._path(key), {
            "schema": _SCHEMA, "key": key, "fingerprint": fingerprint,
            "status": "pending", "at": time.time(),
        })

    def mark_done(self, key: str, fingerprint: str, result: str,
                  truncated: bool = False) -> None:
        """حفظ النتيجة فور عودة HTTP — قبل فحص الإلغاء وأي معالجة."""
        _atomic_write_json(self._path(key), {
            "schema": _SCHEMA, "key": key, "fingerprint": fingerprint,
            "status": "truncated" if truncated else "done",
            "result": result, "at": time.time(),
        })

    def mark_lost(self, key: str, fingerprint: str, reason: str) -> None:
        """الخادم قال: خُصم من قبل والنتيجة غير محفوظة عنده.

        تُوسم الدفعة حتى لا يُعاد إرسالها في كل استئناف (ولو بلا
        خصم) وحتى يسقط المستدعي لبديله المحلي فورًا وبصدق.
        """
        try:
            _atomic_write_json(self._path(key), {
                "schema": _SCHEMA, "key": key, "fingerprint": fingerprint,
                "status": "lost", "reason": str(reason)[:300],
                "at": time.time(),
            })
        except OSError as exc:  # الوسم تحسين؛ غيابه لا يخصم ثانية
            logger.warning(f"تعذّر وسم دفعة مفقودة النتيجة: {exc}")
