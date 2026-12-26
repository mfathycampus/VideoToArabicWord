"""إيقاف خيوط الواجهة بأمان قبل تدمير النافذة (D-243/D-254).

‏QThread ابنٌ للنافذة: قبول الإغلاق وهو ما زال يعمل يعني تدميره حيًّا،
وهو انهيار أصلي (``VideoToArabicWord.exe has stopped working``) لا
استثناء بايثون. هنا منطق نقي بلا Qt ليُختبر بلا مكتبات نظام: نطلب
الخروج وننتظر، ونُعيد الخيوط التي لم تقف فعلًا — فلا يقبل المتصل
الإغلاق إلا حين تقف كلها.
"""
from __future__ import annotations


def stop_threads(pairs) -> list:
    """يوقف ``(thread, timeout_ms)`` ويُعيد ما بقي يعمل بعد الانتظار.

    خيط محذوف أصلًا (``RuntimeError`` من غلاف Qt) يُعامل واقفًا؛ أي
    خطأ آخر أثناء ``quit``/``wait`` يُبقي الخيط في القائمة فلا يُغلق
    التطبيق فوقه.
    """
    still_running = []
    seen = set()
    for thread, timeout_ms in pairs:
        if thread is None or id(thread) in seen:
            continue
        seen.add(id(thread))
        try:
            if not thread.isRunning():
                continue
            thread.quit()
            stopped = thread.wait(timeout_ms)
            if not stopped and thread.isRunning():
                still_running.append(thread)
        except RuntimeError:
            continue
        except Exception:                              # noqa: BLE001
            still_running.append(thread)
    return still_running
