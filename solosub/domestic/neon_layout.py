from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

EXPAND = QSizePolicy.Policy.Expanding
FIXED = QSizePolicy.Policy.Fixed
PREF = QSizePolicy.Policy.Preferred
IGN = QSizePolicy.Policy.Ignored
MAX_DIM = 16777215


def _card(role: str, pad=(10, 8, 10, 8), spacing=6, vertical=True):
    box = QFrame()
    box.setFrameShape(QFrame.Shape.NoFrame)
    box.setProperty("role", role)
    lay = QVBoxLayout(box) if vertical else QHBoxLayout(box)
    lay.setContentsMargins(*pad)
    lay.setSpacing(spacing)
    return box, lay


def _lbl(text: str, role: str = "fieldLabel") -> QLabel:
    lb = QLabel(text)
    lb.setProperty("role", role)
    return lb


def _step_hdr(num: str, title: str, lay: QVBoxLayout) -> None:
    row = QHBoxLayout()
    row.setSpacing(6)
    badge = _lbl(num, "stepBadge")
    badge.setFixedSize(20, 20)
    badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
    row.addWidget(badge)
    row.addWidget(_lbl(title, "sectionTitle"))
    row.addStretch(1)
    lay.addLayout(row)


def _hline() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setProperty("role", "divider")
    line.setFixedHeight(1)
    return line


def _top_bar(ui, subtitle: str) -> QWidget:
    bar, row = _card("topBar", pad=(2, 0, 2, 0), spacing=8, vertical=False)
    row.addWidget(ui.brand)
    row.addWidget(_lbl("solosub", "brandTitle"))
    row.addWidget(_lbl(subtitle, "brandSub"))
    row.addWidget(ui.health)
    row.addStretch(1)
    for action in (ui.model_btn, ui.align_btn, ui.export_btn):
        action.setProperty("role", "ghost")
        action.setFixedHeight(34)
        row.addWidget(action)
    row.addWidget(_lbl("布局", "topHint"))
    row.addWidget(ui.layout_choice)
    ui.guide_btn.setProperty("role", "ghost")
    row.addWidget(ui.guide_btn)
    row.addWidget(ui.sound_btn)
    row.addWidget(ui.settings_btn)
    return bar


def _action_grid(ui, btn_h: int) -> QGridLayout:
    grid = QGridLayout()
    grid.setContentsMargins(0, 0, 0, 0)
    grid.setHorizontalSpacing(6)
    grid.setVerticalSpacing(5)
    for idx, btn in enumerate((ui.open_btn, ui.time_btn, ui.report_btn, ui.stop_btn)):
        btn.setFixedHeight(btn_h)
        btn.setSizePolicy(EXPAND, FIXED)
        grid.addWidget(btn, idx // 2, idx % 2)
    return grid


def _prep_common(ui) -> None:
    all_names = (
        "layout_choice", "sound_btn", "settings_btn", "health",
        "add_btn", "record_btn", "remove_btn", "folder_btn","manuscript_btn","align_btn","export_btn",
        "queue_choice", "preview_btn", "title_input", "kind", "project",
        "prompt", "audio", "online", "terms_btn", "meter", "status",
        "start_btn", "stop_btn", "open_btn", "time_btn", "report_btn",
    )
    for name in all_names:
        w = getattr(ui, name)
        w.setProperty("role", "")
        w.setMinimumSize(0, 0)
        w.setMaximumSize(MAX_DIM, MAX_DIM)
    ui.brand.setFixedSize(36, 36)
    ui.layout_choice.setProperty("role", "switcher")
    ui.layout_choice.setMinimumSize(130, 34)
    ui.layout_choice.setFixedHeight(34)
    ui.sound_btn.setFixedSize(37, 36)
    ui.sound_btn.setProperty("role", "icon")
    ui.settings_btn.setProperty("role", "ghost")
    ui.settings_btn.setFixedHeight(34)
    ui.health.setProperty("role", "health")
    ui.add_btn.setProperty("role", "accent")
    ui.record_btn.setProperty("role", "record")
    ui.remove_btn.setProperty("role", "subtle")
    ui.folder_btn.setProperty("role", "subtle")
    ui.queue_choice.setProperty("role", "field")
    ui.queue_choice.setMinimumWidth(110)
    ui.queue_choice.setFixedHeight(32)
    ui.queue_choice.setSizePolicy(EXPAND, FIXED)
    for w in (ui.title_input, ui.project):
        w.setProperty("role", "field")
        w.setFixedHeight(32)
        w.setMinimumWidth(92)
        w.setSizePolicy(EXPAND, FIXED)
    for w in (ui.kind, ui.audio):
        w.setProperty("role", "field")
        w.setFixedHeight(32)
        w.setMinimumWidth(96)
        w.setSizePolicy(PREF, FIXED)
    ui.prompt.setProperty("role", "field")
    ui.prompt.setSizePolicy(EXPAND, PREF)
    ui.online.setMinimumWidth(114)
    ui.online.setSizePolicy(FIXED, FIXED)
    ui.terms_btn.setProperty("role", "action")
    ui.terms_btn.setFixedHeight(30)
    ui.meter.setMinimumSize(420, 206)
    ui.meter.setMaximumHeight(220)
    ui.meter.setSizePolicy(EXPAND, PREF)
    ui.status.setProperty("role", "status")
    ui.status.setWordWrap(True)
    ui.status.setSizePolicy(IGN, PREF)
    ui.start_btn.setProperty("role", "primary")
    ui.start_btn.setMinimumSize(146, 46)
    ui.start_btn.setSizePolicy(EXPAND, FIXED)
    ui.stop_btn.setProperty("role", "danger")
    for w in (ui.open_btn, ui.time_btn, ui.report_btn):
        w.setProperty("role", "action")
    ui.project.setPlaceholderText("具体项目（游戏名 / 作品名 / 主题）")
    ui.title_input.setPlaceholderText("视频标题（选填）")
    ui.prompt.setPlaceholderText("提示词：主播名、专有名词或一句话背景（选填）")


def _build_minimal(ui, root: QFrame) -> None:
    lay = QVBoxLayout(root)
    lay.setContentsMargins(14, 10, 14, 10)
    lay.setSpacing(8)
    lay.addWidget(_top_bar(ui, "极简导入"))
    lay.addWidget(ui.project_bar)

    strip, s_lay = _card("card", pad=(10, 8, 10, 8), spacing=6, vertical=False)
    ui.preview_btn.setProperty("role", "accent")
    ui.preview_btn.setMinimumSize(0, 0)
    ui.preview_btn.setMaximumSize(MAX_DIM, MAX_DIM)
    ui.preview_btn.setSizePolicy(PREF, FIXED)
    for btn in (ui.add_btn, ui.record_btn, ui.preview_btn, ui.remove_btn, ui.folder_btn):
        btn.setFixedHeight(34)
    ui.queue_choice.setFixedHeight(34)
    ui.audio.setFixedHeight(34)
    s_lay.addWidget(ui.add_btn)
    s_lay.addWidget(ui.record_btn)
    s_lay.addWidget(ui.queue_choice, 1)
    s_lay.addWidget(ui.audio)
    s_lay.addWidget(ui.listen_btn)
    s_lay.addWidget(ui.preview_btn)
    s_lay.addWidget(ui.remove_btn)
    s_lay.addWidget(ui.folder_btn)
    lay.addWidget(strip)

    caps, c_lay = _card("capsule", pad=(12, 10, 12, 10), spacing=8)
    r1 = QHBoxLayout()
    r1.setSpacing(6)
    ui.kind.setMaximumWidth(136)
    r1.addWidget(_lbl("视频类型"))
    r1.addWidget(ui.kind)
    r1.addWidget(_lbl("具体项目"))
    r1.addWidget(ui.project, 1)
    r1.addWidget(_lbl("视频标题"))
    r1.addWidget(ui.title_input, 1)
    r1.addWidget(ui.online)
    r1.addWidget(ui.terms_btn)
    c_lay.addLayout(r1)
    r2 = QHBoxLayout()
    r2.setSpacing(8)
    ui.prompt.setMinimumHeight(48)
    ui.prompt.setMaximumHeight(72)
    prompt_label = QVBoxLayout()
    prompt_label.setSpacing(3)
    prompt_label.addWidget(_lbl("提示词"))
    prompt_label.addWidget(ui.prompt_count)
    r2.addLayout(prompt_label)
    r2.addWidget(ui.prompt, 1)
    r2.addWidget(ui.manuscript_btn)
    c_lay.addLayout(r2, 1)
    lay.addWidget(caps)

    dock, d_lay = _card("dock", pad=(12, 10, 12, 10), spacing=14, vertical=False)
    d_lay.addWidget(ui.meter, 3)
    side = QVBoxLayout()
    side.setContentsMargins(0, 0, 0, 0)
    side.setSpacing(6)
    ui.status.setMaximumHeight(56)
    side.addWidget(ui.status)
    side.addStretch(1)
    side.addLayout(_action_grid(ui, 30))
    side.addWidget(ui.start_btn)
    side_wrap = QWidget()
    side_wrap.setMinimumWidth(276)
    side_wrap.setMaximumWidth(380)
    side_wrap.setLayout(side)
    d_lay.addWidget(side_wrap, 2)
    lay.addWidget(dock, 1)


def _build_guided(ui, root: QFrame) -> None:
    lay = QVBoxLayout(root)
    lay.setContentsMargins(12, 10, 12, 10)
    lay.setSpacing(8)
    lay.addWidget(_top_bar(ui, "三步引导"))
    lay.addWidget(ui.project_bar)

    top_steps = QHBoxLayout()
    top_steps.setSpacing(10)

    c1, l1 = _card("card", pad=(12, 10, 12, 10), spacing=7)
    c1.setMinimumWidth(290)
    c1.setMaximumWidth(390)
    _step_hdr("1", "导入素材或录音", l1)
    r1a = QHBoxLayout()
    r1a.setSpacing(6)
    for btn in (ui.add_btn, ui.record_btn):
        btn.setFixedHeight(36)
        btn.setSizePolicy(EXPAND, FIXED)
        r1a.addWidget(btn, 1)
    l1.addLayout(r1a)
    l1.addWidget(_hline())
    l1.addWidget(_lbl("当前素材"))
    r1b = QHBoxLayout()
    r1b.setSpacing(6)
    ui.queue_choice.setFixedHeight(34)
    ui.audio.setFixedHeight(34)
    r1b.addWidget(ui.queue_choice, 1)
    r1b.addWidget(ui.audio)
    r1b.addWidget(ui.listen_btn)
    l1.addLayout(r1b)
    l1.addStretch(1)
    r1c = QHBoxLayout()
    r1c.setSpacing(6)
    for btn in (ui.remove_btn, ui.folder_btn):
        btn.setFixedHeight(32)
        btn.setSizePolicy(EXPAND, FIXED)
        r1c.addWidget(btn, 1)
    l1.addLayout(r1c)
    top_steps.addWidget(c1, 4)

    c2, l2 = _card("card", pad=(12, 10, 12, 10), spacing=7)
    _step_hdr("2", "填写项目与提示词", l2)
    form = QGridLayout()
    form.setHorizontalSpacing(6)
    form.setVerticalSpacing(6)
    ui.kind.setSizePolicy(EXPAND, FIXED)
    form.addWidget(_lbl("视频类型"), 0, 0)
    form.addWidget(ui.kind, 0, 1)
    form.addWidget(_lbl("具体项目"), 0, 2)
    form.addWidget(ui.project, 0, 3)
    form.addWidget(_lbl("视频标题"), 1, 0)
    form.addWidget(ui.title_input, 1, 1, 1, 3)
    form.setColumnStretch(1, 2)
    form.setColumnStretch(3, 3)
    l2.addLayout(form)
    p_hdr = QHBoxLayout()
    p_hdr.setSpacing(6)
    p_hdr.addWidget(_lbl("提示词"))
    p_hdr.addWidget(ui.prompt_count)
    p_hdr.addStretch(1)
    p_hdr.addWidget(ui.online)
    p_hdr.addWidget(ui.terms_btn)
    p_hdr.addWidget(ui.manuscript_btn)
    l2.addLayout(p_hdr)
    ui.prompt.setMinimumHeight(54)
    ui.prompt.setMaximumHeight(75)
    l2.addWidget(ui.prompt, 1)
    top_steps.addWidget(c2, 6)
    lay.addLayout(top_steps, 1)

    bottom = QHBoxLayout()
    bottom.setSpacing(10)
    m_box, m_lay = _card("meterFrame", pad=(6, 6, 6, 6), spacing=0)
    m_lay.addWidget(ui.meter)
    bottom.addWidget(m_box, 3)

    c3, l3 = _card("card", pad=(12, 10, 12, 10), spacing=6)
    c3.setMinimumWidth(280)
    c3.setMaximumWidth(380)
    _step_hdr("3", "一键生成字幕", l3)
    ui.status.setMaximumHeight(46)
    l3.addWidget(ui.status)
    l3.addStretch(1)
    l3.addLayout(_action_grid(ui, 28))
    cta = QHBoxLayout()
    cta.setSpacing(6)
    ui.preview_btn.setProperty("role", "accent")
    ui.preview_btn.setMinimumSize(0, 0)
    ui.preview_btn.setMaximumSize(MAX_DIM, MAX_DIM)
    ui.preview_btn.setFixedHeight(46)
    ui.preview_btn.setSizePolicy(EXPAND, FIXED)
    cta.addWidget(ui.start_btn, 2)
    cta.addWidget(ui.preview_btn, 1)
    l3.addLayout(cta)
    bottom.addWidget(c3, 2)
    lay.addLayout(bottom)


def _build_studio(ui, root: QFrame) -> None:
    lay = QVBoxLayout(root)
    lay.setContentsMargins(10, 8, 10, 8)
    lay.setSpacing(8)
    lay.addWidget(_top_bar(ui, "剪辑 · 口播台"))
    lay.addWidget(ui.project_bar)

    split = QHBoxLayout()
    split.setSpacing(10)

    left = QVBoxLayout()
    left.setSpacing(8)
    deck, d_lay = _card("studioDeck", pad=(10, 10, 10, 10), spacing=7)
    d_lay.addWidget(_lbl("剪辑导入与口播直录", "topHint"))
    r_act = QHBoxLayout()
    r_act.setSpacing(6)
    for btn in (ui.add_btn, ui.record_btn, ui.folder_btn):
        btn.setFixedHeight(36)
        btn.setSizePolicy(EXPAND, FIXED)
        r_act.addWidget(btn, 1)
    d_lay.addLayout(r_act)
    r_clip = QHBoxLayout()
    r_clip.setSpacing(6)
    ui.queue_choice.setFixedHeight(34)
    ui.audio.setFixedHeight(34)
    ui.remove_btn.setFixedHeight(34)
    r_clip.addWidget(ui.queue_choice, 1)
    r_clip.addWidget(ui.audio)
    r_clip.addWidget(ui.listen_btn)
    r_clip.addWidget(ui.remove_btn)
    d_lay.addLayout(r_clip)
    left.addWidget(deck)

    insp, i_lay = _card("inspector", pad=(12, 10, 12, 10), spacing=7)
    ih = QHBoxLayout()
    ih.setSpacing(6)
    ih.addWidget(_lbl("参数与口播提词", "sectionTitle"))
    ih.addStretch(1)
    ih.addWidget(ui.online)
    ih.addWidget(ui.terms_btn)
    i_lay.addLayout(ih)
    form = QGridLayout()
    form.setHorizontalSpacing(6)
    form.setVerticalSpacing(7)
    ui.kind.setSizePolicy(EXPAND, FIXED)
    form.addWidget(_lbl("视频类型"), 0, 0)
    form.addWidget(ui.kind, 0, 1)
    form.addWidget(_lbl("具体项目"), 1, 0)
    form.addWidget(ui.project, 1, 1)
    form.addWidget(_lbl("视频标题"), 2, 0)
    form.addWidget(ui.title_input, 2, 1)
    form.setColumnStretch(1, 1)
    i_lay.addLayout(form)
    prompt_header = QHBoxLayout()
    prompt_header.addWidget(_lbl("提示词"))
    prompt_header.addStretch(1)
    prompt_header.addWidget(ui.prompt_count)
    i_lay.addLayout(prompt_header)
    ui.prompt.setMinimumHeight(60)
    ui.prompt.setMaximumHeight(96)
    i_lay.addWidget(ui.manuscript_btn,0,Qt.AlignRight)
    i_lay.addWidget(ui.prompt, 1)
    left.addWidget(insp, 1)
    split.addLayout(left, 5)

    eng, e_lay = _card("dock", pad=(10, 10, 10, 10), spacing=8)
    e_lay.addWidget(_lbl("实时处理引擎与导出", "topHint"))
    e_lay.addWidget(ui.meter)
    ui.status.setMaximumHeight(48)
    e_lay.addWidget(ui.status)
    e_lay.addStretch(1)
    tr1 = QHBoxLayout()
    tr1.setSpacing(8)
    ui.preview_btn.setProperty("role", "accent")
    ui.preview_btn.setMinimumSize(0, 0)
    ui.preview_btn.setMaximumSize(MAX_DIM, MAX_DIM)
    ui.preview_btn.setFixedHeight(46)
    ui.preview_btn.setSizePolicy(EXPAND, FIXED)
    ui.stop_btn.setFixedHeight(46)
    ui.stop_btn.setSizePolicy(EXPAND, FIXED)
    tr1.addWidget(ui.start_btn, 2)
    tr1.addWidget(ui.preview_btn, 1)
    tr1.addWidget(ui.stop_btn, 1)
    e_lay.addLayout(tr1)
    tr2 = QHBoxLayout()
    tr2.setSpacing(6)
    for btn in (ui.open_btn, ui.time_btn, ui.report_btn):
        btn.setFixedHeight(34)
        btn.setSizePolicy(EXPAND, FIXED)
        tr2.addWidget(btn, 1)
    e_lay.addLayout(tr2)
    split.addWidget(eng, 5)

    lay.addLayout(split, 1)


_BASE_QSS = """
#solo_root { font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif; }
#solo_root QLabel[role="brandTitle"] { font-size: 16px; font-weight: 700; }
#solo_root QLabel[role="brandSub"] { font-size: 11px; font-weight: 600; border-radius: 9px; padding: 2px 8px; }
#solo_root QLabel[role="health"] { font-size: 11px; font-weight: 600; border-radius: 9px; padding: 2px 8px; }
#solo_root QLabel[role="topHint"], #solo_root QLabel[role="fieldLabel"] { font-size: 12px; font-weight: 600; }
#solo_root QLabel[role="sectionTitle"] { font-size: 13px; font-weight: 700; }
#solo_root QLabel[role="status"] { font-size: 12px; }
#solo_root QCheckBox { color: #1e293b; background: transparent; font-size: 12px; font-weight: 600; }
#solo_root QLineEdit[role="field"], #solo_root QPlainTextEdit[role="field"] {
    background: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 8px; padding: 4px 8px; font-size: 12px;
}
#solo_root QComboBox[role="field"], #solo_root QComboBox[role="switcher"] {
    background: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 8px; padding: 3px 26px 3px 10px; font-size: 12px;
}
#solo_root QComboBox QAbstractItemView {
    background: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; selection-background-color: #dbeafe; selection-color: #0f172a; outline: 0;
}
#solo_root QPushButton { border-radius: 8px; padding: 4px 10px; font-size: 12px; font-weight: 600; }
#solo_root QPushButton[role="icon"] { padding: 0px; border-radius: 9px; }
#solo_root QPushButton[role="primary"] { font-size: 14px; font-weight: 700; border-radius: 10px; border: none; padding: 0 14px; }
#solo_root QPushButton[role="record"] { background: #fff1f2; color: #be123c; border: 1px solid #fda4af; }
#solo_root QPushButton[role="record"]:hover { background: #ffe4e6; }
#solo_root QPushButton[role="danger"] { background: #fee2e2; color: #b91c1c; border: 1px solid #fca5a5; }
#solo_root QPushButton[role="danger"]:hover { background: #fecaca; }
#solo_root QFrame[role="divider"] { background: #e2e8f0; border: none; }
"""

_THEMES = (
    """
    #solo_root { background: #f2f6f8; }
    #solo_root QFrame[role="card"], #solo_root QFrame[role="capsule"] { background: #ffffff; border: 1px solid #dde6ec; border-radius: 12px; }
    #solo_root QFrame[role="dock"] { background: #0c232b; border: 1px solid #163b47; border-radius: 14px; }
    #solo_root QLabel[role="brandTitle"] { color: #0f2933; }
    #solo_root QLabel[role="brandSub"] { background: #e1f4ef; color: #0f766e; }
    #solo_root QLabel[role="health"] { background: #e8f1f5; color: #2b5260; }
    #solo_root QLabel[role="topHint"], #solo_root QLabel[role="fieldLabel"] { color: #475569; }
    #solo_root QLabel[role="status"] { color: #cde2e8; }
    #solo_root QComboBox[role="switcher"] { background: #e8f6f3; color: #0f5249; border: 1.5px solid #2dd4bf; font-weight: 700; }
    #solo_root QLineEdit[role="field"]:focus, #solo_root QPlainTextEdit[role="field"]:focus { border-color: #0d9488; }
    #solo_root QPushButton[role="icon"], #solo_root QPushButton[role="ghost"], #solo_root QPushButton[role="subtle"] { background: #ffffff; color: #1e293b; border: 1px solid #d5e0e7; }
    #solo_root QPushButton[role="icon"]:hover, #solo_root QPushButton[role="ghost"]:hover, #solo_root QPushButton[role="subtle"]:hover { background: #eef5f8; }
    #solo_root QPushButton[role="accent"] { background: #e6f7f3; color: #0f6b5c; border: 1px solid #99e2d4; }
    #solo_root QPushButton[role="accent"]:hover { background: #d0f2ea; }
    #solo_root QPushButton[role="action"] { background: #e6f2f5; color: #0f2d38; border: 1px solid #b6d6df; }
    #solo_root QPushButton[role="action"]:hover { background: #d5eaf0; }
    #solo_root QPushButton[role="primary"] { background: #0d9488; color: #ffffff; }
    #solo_root QPushButton[role="primary"]:hover { background: #0f766e; }
    """,
    """
    #solo_root { background: #f5f2ea; }
    #solo_root QFrame[role="card"] { background: #fffdf9; border: 1px solid #e5decb; border-radius: 12px; }
    #solo_root QFrame[role="meterFrame"] { background: #0c232b; border: 1px solid #1c424f; border-radius: 12px; }
    #solo_root QLabel[role="brandTitle"] { color: #1f2937; }
    #solo_root QLabel[role="brandSub"] { background: #dbeafe; color: #1d4ed8; }
    #solo_root QLabel[role="health"] { background: #ede8dc; color: #57534e; }
    #solo_root QLabel[role="stepBadge"] { background: #2563eb; color: #ffffff; border-radius: 10px; font-size: 11px; font-weight: 700; }
    #solo_root QLabel[role="sectionTitle"] { color: #1e293b; }
    #solo_root QLabel[role="topHint"], #solo_root QLabel[role="fieldLabel"] { color: #57534e; }
    #solo_root QLabel[role="status"] { color: #334155; }
    #solo_root QComboBox[role="switcher"] { background: #eff6ff; color: #1e40af; border: 1.5px solid #60a5fa; font-weight: 700; }
    #solo_root QLineEdit[role="field"]:focus, #solo_root QPlainTextEdit[role="field"]:focus { border-color: #2563eb; }
    #solo_root QPushButton[role="icon"], #solo_root QPushButton[role="ghost"], #solo_root QPushButton[role="subtle"] { background: #fffdf9; color: #292524; border: 1px solid #ddd5c3; }
    #solo_root QPushButton[role="icon"]:hover, #solo_root QPushButton[role="ghost"]:hover, #solo_root QPushButton[role="subtle"]:hover { background: #f3eee3; }
    #solo_root QPushButton[role="accent"] { background: #eff6ff; color: #1d4ed8; border: 1px solid #93c5fd; }
    #solo_root QPushButton[role="accent"]:hover { background: #dbeafe; }
    #solo_root QPushButton[role="action"] { background: #f1f5f9; color: #1e3a8a; border: 1px solid #cbd5e1; }
    #solo_root QPushButton[role="action"]:hover { background: #e2e8f0; }
    #solo_root QPushButton[role="primary"] { background: #2563eb; color: #ffffff; }
    #solo_root QPushButton[role="primary"]:hover { background: #1d4ed8; }
    """,
    """
    #solo_root { background: #121a22; }
    #solo_root QFrame[role="studioDeck"] { background: #1a2430; border: 1px solid #293848; border-radius: 12px; }
    #solo_root QFrame[role="inspector"] { background: #edf2f6; border: 1px solid #cbd6e0; border-radius: 12px; }
    #solo_root QFrame[role="dock"] { background: #0c222a; border: 1px solid #1d414e; border-radius: 12px; }
    #solo_root QLabel[role="brandTitle"] { color: #f1f5f9; }
    #solo_root QLabel[role="brandSub"] { background: #1f3344; color: #5eead4; }
    #solo_root QLabel[role="health"] { background: #dff5ef; color: #0f6b5c; }
    #solo_root QLabel[role="topHint"] { color: #94a3b8; }
    #solo_root QLabel[role="sectionTitle"] { color: #0f172a; }
    #solo_root QLabel[role="fieldLabel"] { color: #334155; }
    #solo_root QLabel[role="status"] { color: #cbd5e1; }
    #solo_root QComboBox[role="switcher"] { background: #e6f6f3; color: #0f3d38; border: 1.5px solid #2dd4bf; font-weight: 700; }
    #solo_root QLineEdit[role="field"]:focus, #solo_root QPlainTextEdit[role="field"]:focus { border-color: #14b8a6; }
    #solo_root QPushButton[role="icon"], #solo_root QPushButton[role="ghost"], #solo_root QPushButton[role="subtle"] { background: #e6eef4; color: #0f172a; border: 1px solid #b8c7d4; }
    #solo_root QPushButton[role="icon"]:hover, #solo_root QPushButton[role="ghost"]:hover, #solo_root QPushButton[role="subtle"]:hover { background: #d6e3ec; }
    #solo_root QPushButton[role="accent"] { background: #d9f3ee; color: #0f5c52; border: 1px solid #5eead4; }
    #solo_root QPushButton[role="accent"]:hover { background: #c1ece4; }
    #solo_root QPushButton[role="action"] { background: #e2eff4; color: #0f2933; border: 1px solid #9cc2cf; }
    #solo_root QPushButton[role="action"]:hover { background: #cde4ec; }
    #solo_root QPushButton[role="primary"] { background: #14b8a6; color: #ffffff; }
    #solo_root QPushButton[role="primary"]:hover { background: #0d9488; }
    """,
)


def build(ui, variant: int) -> QWidget:
    idx = variant if variant in (0, 1, 2) else 0
    root = QFrame()
    root.setObjectName("solo_root")
    root.setFrameShape(QFrame.Shape.NoFrame)
    _prep_common(ui)
    (_build_minimal, _build_guided, _build_studio)[idx](ui, root)
    root.setStyleSheet(_BASE_QSS + _THEMES[idx])
    return root
