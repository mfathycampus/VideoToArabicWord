"""ألوان الواجهة، مشتقّة من شعار البرنامج.

سبب وجود هذا الملف: كانت الألوان مبعثرة في ``ui/main_window.py`` سطورًا
مثل ``setStyleSheet("color: #555;")`` في سبعة مواضع، وثلاثة رماديّات
مختلفة لمعنى واحد. ولمّا صار للبرنامج شعارٌ خاصّ به لزم مصدر واحد
يشتقّ منه الاثنان — الواجهة والمستند.

**والألوان من الشعار لا اختيارًا حرًّا:** الحبر ``#0B2E2A`` هو لون حرف
الواو، و``#0F766E`` لون مثلّث التشغيل داخله. فما يراه المعلّم في
شريط المهام هو نفسه ما يراه في النافذة وفي ترويسة المستند.

**ولماذا أخضر داكن لا أسود:** النافذة تبقى مفتوحة ساعةً أو أكثر أثناء
المعالجة. الأسود الخالص على أبيض خالص أعلى تباينًا مما تحتاجه العين،
وأتعب لها في جلسة طويلة.

التباين مفحوص على الخلفية ``#F7FAF9``:
    الحبر     14.2:1  — يتجاوز AAA
    المميّز    4.8:1  — يتجاوز AA
    الثانوي    4.6:1  — يتجاوز AA
"""
from __future__ import annotations

#: حبر النصّ والعناوين — لون حرف الواو في الشعار.
INK = "#0B2E2A"

#: اللون المميّز — لون مثلّث التشغيل. الأزرار والروابط والتقدّم.
ACCENT = "#0F766E"
ACCENT_DARK = "#115E59"

#: نصّ ثانوي: التلميحات وأسطر الشرح تحت الحقول.
MUTED = "#5A706C"

#: الحدود والفواصل، ثم الخلفية.
BORDER = "#C9DAD6"
BORDER_SOFT = "#DCE8E5"
SURFACE = "#FFFFFF"
BACKGROUND = "#F4F8F6"
ACCENT_TINT = "#E3F2EF"
ACCENT_TINT_SOFT = "#F0F7F5"
SIDEBAR = "#082420"
SIDEBAR_HOVER = "#0E3831"
SIDEBAR_BORDER = "#1D4A42"
SIDEBAR_PRESSED = "#123F37"

#: ألوان فوق الأرضيّة الداكنة — شريط الترويسة أرضيّته ``INK`` نفسه.
#: وجودها هنا سببه عطلٌ رآه المستخدم: الشعار كان يُرسم بـ``INK`` فوق
#: ``INK``، فاختفى تمامًا. والنِّسَب مقيسة على ``INK`` لا مُقدَّرة:
#:     ‏ON_INK        14.0:1
#:     ‏ACCENT_LIGHT   9.9:1
#:     ‏ON_INK_MUTED   7.0:1
#:     ‏ON_INK_FAINT   5.4:1
#: و``ACCENT`` نفسه يعطي 1.9:1 فوق ``INK`` — لذلك لا يصلح هناك.
ON_INK = "#F7FAF9"
ON_INK_MUTED = "#9DBAB4"
ON_INK_FAINT = "#7FA49D"
ACCENT_LIGHT = "#5EEAD4"

#: حالات. الثلاثة مفحوصة على أرضيّاتها الفاتحة بنفس الطريقة.
WARNING = "#B45309"
WARNING_BG = "#FEF6EC"
WARNING_BORDER = "#F5D9B0"
DANGER = "#9F1239"
SUCCESS = "#15803D"

#: نظام التصميم — رموز واحدة مرجعها ui/DESIGN_SYSTEM.md (خطة 2026-12-23).
#: مقياس خطوط بوحدة px وحدها؛ الشرح لا ينزل عن 12.
FONT_CAPTION = 12
FONT_BODY = 13
FONT_SECTION = 15
FONT_TITLE = 22
FONT_DISPLAY = 24
#: شبكة مسافات مضاعفات 4.
SPACE_XS, SPACE_SM, SPACE_MD, SPACE_LG, SPACE_XL = 4, 8, 12, 16, 24
#: حركة انتقال قصيرة ثابتة، وهدف نقر أدنى للأزرار.
MOTION_MS = 200
MIN_TARGET_HEIGHT = 32
#: شارة ما خارج الباقة — نصّ يشرح، لا قفل وحده.
PLAN_BADGE = "غير متاحة في البيتا"


def shadow(widget, blur=28, dy=6, alpha=36) -> None:
    """ظلّ ناعم للبطاقات — QSS لا يعرف الظلال، فهي من Qt نفسه."""
    from PyQt6.QtGui import QColor
    from PyQt6.QtWidgets import QGraphicsDropShadowEffect

    effect = QGraphicsDropShadowEffect(widget)
    effect.setBlurRadius(blur)
    effect.setOffset(0, dy)
    effect.setColor(QColor(8, 36, 32, alpha))
    widget.setGraphicsEffect(effect)


def stylesheet() -> str:
    """ورقة أنماط التطبيق كاملة — إعادة التصميم الاحترافية 2026-12-23.

    تُطبَّق على ``QApplication`` لا على النافذة: الحوارات نوافذ مستقلّة،
    وتطبيقها على النافذة وحدها يترك حوارًا بلون النظام وسط واجهة ملوّنة.
    الهوية: شريط جانبي بحبر الشعار، محتوى فاتح، بطاقات بيضاء بظلّ ناعم،
    ولون مميّز واحد للفعل الأساسي — لا ألوان متنافسة.
    """
    return f"""
    QWidget {{
        background: {BACKGROUND};
        color: {INK};
        font-family: "Segoe UI", "Noto Kufi Arabic", "Noto Sans Arabic", sans-serif;
        font-size: 13px;
    }}
    QLabel {{ background: transparent; }}
    /* ── الشريط الجانبي ── */
    #sidebar {{ background: {SIDEBAR}; }}
    #sidebar QLabel {{ background: transparent; color: {ON_INK}; }}
    #sidebarTagline {{ color: {ON_INK_MUTED}; font-size: 12px; }}
    #sidebarFoot {{ color: {ON_INK_FAINT}; font-size: 12px; }}
    #sidebarStatusCard {{
        background: {SIDEBAR_HOVER}; border: 1px solid {SIDEBAR_BORDER};
        border-radius: 14px;
    }}
    #sidebarStatusTitle {{ color: {ON_INK}; font-size: 13px; font-weight: 800; }}
    #sidebarDivider {{ background: {SIDEBAR_BORDER}; border: 0; max-height: 1px; }}
    QPushButton[sidebarAction="true"] {{
        background: transparent; border: 0; border-radius: 12px;
        color: {ON_INK}; font-size: 14px; font-weight: 700;
        text-align: right; padding: 8px 14px; min-height: 20px;
    }}
    QPushButton[sidebarAction="true"]:hover {{
        background: {SIDEBAR_HOVER}; color: {ON_INK};
    }}
    QPushButton[sidebarAction="true"]:focus {{
        border: 2px solid {ACCENT_LIGHT}; padding: 6px 12px;
    }}
    QPushButton[sidebarAction="true"]:pressed {{ background: {SIDEBAR_PRESSED}; }}
    QPushButton[nav="true"] {{
        background: transparent; border: 0; border-radius: 12px;
        color: {ON_INK_MUTED}; font-size: 14px; font-weight: 600;
        text-align: right; padding: 12px 16px; min-height: 24px;
    }}
    QPushButton[nav="true"]:hover {{ background: {SIDEBAR_HOVER}; color: {ON_INK}; }}
    QPushButton[nav="true"]:checked {{
        background: {ACCENT}; color: #FFFFFF;
    }}
    /* ── ترويسة المحتوى ── */
    #pageTitle {{ font-size: 28px; font-weight: 800; color: {INK}; }}
    #pageSubtitle {{ font-size: 13px; color: {MUTED}; }}
    #heroTitle {{ font-size: 24px; font-weight: 800; color: {INK}; }}
    #heroSubtitle {{ font-size: 13px; color: {MUTED}; }}
    #sectionTitle {{ font-size: 16px; font-weight: 800; color: {INK}; }}
    #sectionHint {{ font-size: 12px; color: {MUTED}; }}
    /* ── البطاقات ── */
    #card, QGroupBox {{
        background: {SURFACE};
        border: 1px solid {BORDER_SOFT};
        border-radius: 16px;
    }}
    QGroupBox {{
        margin-top: 0;
        padding: 54px 24px 20px 24px;
        font-weight: 800; font-size: 16px;
    }}
    QGroupBox::title {{
        subcontrol-origin: padding;
        subcontrol-position: top right;
        top: 18px;
        right: 24px;
        padding: 0;
        color: {INK};
    }}
    #card QLabel, QGroupBox QLabel {{ background: transparent; }}
    /* منطقة الإسقاط/الاختيار */
    #dropZone {{
        background: {ACCENT_TINT_SOFT};
        border: 2px dashed {BORDER};
        border-radius: 14px;
    }}
    #dropZone QLabel {{ background: transparent; }}
    #fileName {{ font-size: 14px; font-weight: 700; color: {INK}; }}
    #fileHint {{ font-size: 12px; color: {MUTED}; }}
    /* بطاقات مصادر بديلة */
    QPushButton[sourceCard="true"] {{
        background: {SURFACE}; border: 1px solid {BORDER_SOFT};
        border-radius: 12px; padding: 16px 18px; text-align: right;
        font-size: 13px; font-weight: 700; color: {INK}; min-height: 42px;
    }}
    QPushButton[sourceCard="true"]:hover {{
        border-color: {ACCENT}; background: {ACCENT_TINT_SOFT};
    }}
    QPushButton[sourceCard="true"]:disabled {{ color: {MUTED}; }}
    QPushButton[featured="true"] {{
        background: {ACCENT_TINT}; border: 1px solid {BORDER};
        border-radius: 12px; padding: 16px 18px; text-align: right;
        font-size: 13px; font-weight: 800; color: {ACCENT_DARK};
        min-height: 34px;
    }}
    QPushButton[featured="true"]:hover {{ border-color: {ACCENT}; }}
    QPushButton[featured="true"]:disabled {{ color: {MUTED}; }}
    /* D-474: شريط بدء ثابت أسفل الرئيسية خارج منطقة التمرير */
    #stickyActionBar {{
        background: {SURFACE}; border-top: 1px solid {BORDER_SOFT};
    }}
    QPushButton[startAction="true"] {{
        font-size: 18px; border-radius: 14px; padding: 14px 36px;
    }}
    /* ── الحقول ── */
    QLineEdit, QTextEdit, QComboBox, QSpinBox {{
        background: {SURFACE};
        border: 1px solid {BORDER};
        border-radius: 10px;
        padding: 9px 12px;
        min-height: 22px;
        selection-background-color: {ACCENT};
        selection-color: #FFFFFF;
    }}
    QLineEdit:focus, QTextEdit:focus, QComboBox:focus, QSpinBox:focus {{
        border: 2px solid {ACCENT}; padding: 8px 11px;
    }}
    QLineEdit:disabled, QTextEdit:disabled, QComboBox:disabled {{
        background: {BACKGROUND}; color: {MUTED};
    }}
    QComboBox::drop-down {{ border: 0; width: 26px; }}
    QSpinBox::up-button, QSpinBox::down-button {{
        width: 22px; border: 0; background: {ACCENT_TINT_SOFT};
    }}
    /* ── الأزرار ── */
    QPushButton {{
        background: {SURFACE};
        border: 1px solid {BORDER};
        border-radius: 10px;
        padding: 8px 16px;
        min-height: 22px;
        font-weight: 600;
    }}
    QPushButton:hover {{ border-color: {ACCENT}; color: {ACCENT_DARK}; }}
    /* D-321: تركيز لوحة المفاتيح كان غير مرئي على الأزرار ومنطقة
       التمرير ومربعات الاختيار، فبدت محطات Tab مجهولة. */
    QPushButton:focus, QCheckBox:focus {{
        border: 2px solid {ACCENT}; padding: 7px 15px;
    }}
    QScrollArea:focus {{ border: 2px solid {ACCENT}; }}
    QPushButton:pressed {{ background: {ACCENT_TINT}; }}
    QPushButton:disabled {{ color: {MUTED}; border-color: {BORDER_SOFT}; background: {BACKGROUND}; }}
    QPushButton[primary="true"] {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {ACCENT}, stop:1 {ACCENT_DARK});
        border: 0; color: #FFFFFF; font-size: 15px; font-weight: 800;
        padding: 11px 30px; border-radius: 11px; min-height: 26px;
    }}
    QPushButton[primary="true"]:hover {{ background: {ACCENT_DARK}; color: #FFFFFF; }}
    QPushButton[primary="true"]:disabled {{
        background: {BORDER_SOFT}; color: {MUTED}; border: 0;
    }}
    QPushButton[ghost="true"] {{
        background: transparent; border: 0; color: {ACCENT_DARK};
    }}
    QPushButton[ghost="true"]:hover {{ background: {ACCENT_TINT}; }}
    QPushButton[ghost="true"]:disabled {{ color: {MUTED}; background: transparent; }}
    /* ── التقدّم والحالة ── */
    QProgressBar {{
        background: {BORDER_SOFT}; border: 0; border-radius: 5px;
        height: 8px; text-align: center; color: transparent;
    }}
    QProgressBar::chunk {{
        background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {ACCENT}, stop:1 {ACCENT_LIGHT});
        border-radius: 5px;
    }}
    #statusLabel {{ font-size: 13px; font-weight: 700; color: {INK}; }}
    QCheckBox {{ spacing: 8px; padding: 3px 0; background: transparent; }}
    QCheckBox::indicator {{
        width: 20px; height: 20px; border-radius: 6px;
        border: 1.5px solid {BORDER}; background: {SURFACE};
    }}
    QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
    QCheckBox::indicator:disabled {{ background: {BACKGROUND}; }}
    QScrollArea, QScrollArea > QWidget > QWidget {{ background: {BACKGROUND}; }}
    QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
    QScrollBar::handle:vertical {{
        background: {BORDER}; border-radius: 5px; min-height: 36px;
    }}
    QScrollBar::handle:vertical:hover {{ background: {MUTED}; }}
    QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
    QToolTip {{
        background: {INK}; color: {ON_INK}; border: 0; border-radius: 8px;
        padding: 7px 11px; font-size: 12px;
    }}
    """
